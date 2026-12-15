"""Ties storage, sources, the engine and paper mode together."""
import csv
import io
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from finsight.fleet import demo
from finsight.fleet.backtest import run_backtest
from finsight.fleet.catalog import Catalog
from finsight.fleet.config import Config
from finsight.fleet.connectors import CapacityClient, CostClient, SourceError
from finsight.fleet.db import Store
from finsight.fleet.engine import decide
from finsight.fleet.intelligence import BASELINE_DAYS, SPIKE_DAYS, FleetAssistant, analyse, build_facts
from finsight.fleet.models import Observation, Policy, Resource
from finsight.fleet.paper import TABLES as PAPER_TABLES, Paper, PaperError

logger = logging.getLogger(__name__)

DAYS_PER_MONTH = 365 / 12
# AWS keeps revising recent costs, so live paper days are scored once they settle.
LIVE_SETTLE_DAYS = 2
CSV_REQUIRED = ("resource_id", "day", "instance_type")
CSV_NUMBERS = ("cost_usd", "cpu_avg", "cpu_peak", "mem_peak", "ple_min", "active_users")


class UserError(Exception):
    """A request that cannot be done, with a message for the user."""


class Service:
    def __init__(self, config: Config):
        self.config = config
        self.catalog = Catalog.load(config.catalog_path)
        self.store = Store(config.database_path)
        self.paper = Paper(self.store, self.catalog)
        self.feed = demo.DemoFeed(self.catalog) if self.is_demo else None
        stored = self.store.get_setting("mode")
        if stored and stored != config.app_mode:
            raise RuntimeError(
                f"{config.database_path} holds {stored} data. Set DATABASE_PATH to another file for {config.app_mode} mode"
            )
        self.store.set_setting("mode", config.app_mode)
        if self.is_demo:
            if self.store.day_range()[0] is None:
                self.reset_demo()
            self.feed.today = self.store.day_range()[1]

    @property
    def is_demo(self) -> bool:
        return self.config.app_mode == "demo"

    # Sources
    def _cost_client(self) -> Optional[CostClient]:
        c = self.config
        if self.is_demo:
            return CostClient("http://cost.demo", demo.TOKEN, c.cost_service_id, transport=self.feed.cost_transport())
        if not c.cost_api_url:
            return None
        return CostClient(c.cost_api_url, c.cost_api_token, c.cost_service_id, c.http_timeout_seconds)

    def _capacity_client(self) -> Optional[CapacityClient]:
        c = self.config
        if self.is_demo:
            return CapacityClient("http://capacity.demo", demo.COOKIE, transport=self.feed.capacity_transport())
        if not c.capacity_api_url:
            return None
        return CapacityClient(c.capacity_api_url, c.capacity_session_cookie, c.http_timeout_seconds)

    def sync(self, day: Optional[date] = None) -> dict:
        """Read both apps at the same time and store one day. One failing does not stop the other."""
        with self.store.lock:
            if self.is_demo:
                day = day or self.feed.today
            else:
                # The capacity app reports the last 24 hours, which is recorded as yesterday.
                day = datetime.now(timezone.utc).date() - timedelta(days=1)
            cost, capacity = self._cost_client(), self._capacity_client()
            if not cost and not capacity:
                raise UserError("No source is linked. Set COST_API_URL and CAPACITY_API_URL, or import a CSV file")
            known = self.store.resources()
            accounts = {r.account_id for r in known.values() if r.account_id}
            days = [day] if self.is_demo else [day - timedelta(days=n) for n in range(self.config.cost_sync_days)]
            results: Dict[str, dict] = {}
            with ThreadPoolExecutor(2) as pool:
                snapshot_job = pool.submit(capacity.snapshot) if capacity else None
                # A first sync learns the accounts from the capacity app, so cost has to wait for it.
                if not accounts and snapshot_job:
                    try:
                        accounts = {r.account_id for r in snapshot_job.result().resources if r.account_id}
                    except SourceError:
                        pass  # Reported below.
                cost_job = pool.submit(
                    lambda: {d: cost.daily_costs(d, accounts) for d in days}) if cost and accounts else None
                if snapshot_job:
                    results["capacity"] = self._record("capacity", day, snapshot_job, self._save_snapshot)
                if cost_job:
                    results["cost"] = self._record("cost", day, cost_job, self._save_costs)
                elif cost:
                    self._log_run("cost", day, False, 0, "Waiting for the capacity app to list the AWS accounts")
                    results["cost"] = {"ok": False, "servers": 0, "message": "Waiting for the capacity app"}
            if cost:
                self._add_tags(cost, set(self.store.resources()) - set(known), day)
            scored = self._advance_paper()
            return {"day": day.isoformat(), "sources": results, "paper_days_scored": scored}

    def _record(self, source, day, job, save) -> dict:
        try:
            servers, ok, message = save(day, job.result()), True, ""
        except SourceError as error:
            servers, ok, message = 0, False, str(error)
        except (KeyError, TypeError, AttributeError) as error:
            logger.exception("Unexpected %s response", source)
            servers, ok, message = 0, False, f"The {source} app sent data in an unexpected format ({type(error).__name__})"
        self._log_run(source, day, ok, servers, message)
        return {"ok": ok, "servers": servers, "message": message}

    def _log_run(self, source, day, ok, servers, message) -> None:
        with self.store.connect() as conn:
            conn.execute("INSERT INTO sync_runs (source, day, ok, servers, message) VALUES (?,?,?,?,?)",
                         (source, day.isoformat(), ok, servers, message))

    def _save_snapshot(self, day, snap) -> int:
        self.store.save_resources(snap.resources)
        self.store.save_observations(
            (r.resource_id, Observation(
                day=day, instance_type=snap.instance_types[r.resource_id],
                cpu_avg=u.cpu_avg, cpu_peak=u.cpu_peak, mem_peak=u.mem_peak,
                ple_min=snap.ple_min.get(r.resource_id), active_users=snap.active_users.get(r.service),
            ))
            for r in snap.resources for u in [snap.usage[r.resource_id]]
        )
        return len(snap.resources)

    def _save_costs(self, day, costs) -> int:
        known = self.store.resources()
        new = {rid for rows in costs.values() for rid in rows} - set(known)
        self.store.save_resources(Resource(rid, rid) for rid in new)
        self.store.save_observations(
            (rid, Observation(day=d, instance_type=row.instance_type, cost_usd=row.cost_usd))
            for d, rows in costs.items() for rid, row in rows.items() if row.instance_type
        )
        return len(costs[day])

    def _add_tags(self, cost: CostClient, new_ids, day: date) -> None:
        resources = self.store.resources()
        updated = []
        for rid in new_ids:
            tags = cost.tags(rid, day)
            if tags:
                updated.append(replace(resources[rid], team=tags.get("team", ""),
                                       environment=tags.get("environment", tags.get("env", ""))))
        self.store.save_resources(updated)

    def sources(self) -> dict:
        with self.store.connect() as conn:
            latest = {r["source"]: dict(r) for r in conn.execute(
                "SELECT * FROM sync_runs WHERE id IN (SELECT MAX(id) FROM sync_runs GROUP BY source)")}
            runs = [dict(r) for r in conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 20")]
        day = self.store.day_range()[1]
        fleet = self.store.fleet(day, day) if day else []
        match = {"both": 0, "cost_only": 0, "capacity_only": 0, "memory_unknown": 0}
        for resource, (obs, *_) in fleet:
            has_cost, has_usage = obs.cost_usd is not None, obs.cpu_peak is not None
            if has_cost or has_usage:
                match["both" if has_cost and has_usage else "cost_only" if has_cost else "capacity_only"] += 1
            if has_usage and (obs.mem_peak if resource.role == "app" else obs.ple_min) is None:
                match["memory_unknown"] += 1
        return {
            "mode": self.config.app_mode, "day": day.isoformat() if day else None, "match": match, "runs": runs,
            "linked": {"cost": self.is_demo or bool(self.config.cost_api_url),
                       "capacity": self.is_demo or bool(self.config.capacity_api_url)},
            "latest": latest, "claude": bool(self.config.anthropic_api_key),
        }

    def import_csv(self, text: str) -> dict:
        if self.is_demo:
            raise UserError("Demo mode uses simulated data. Start in live mode to import your own")
        reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
        missing = [c for c in CSV_REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise UserError(f"The file needs these columns: {', '.join(missing)}")
        resources, rows, unknown_types = {}, [], set()
        for row in reader:
            line = reader.line_num
            try:
                day = date.fromisoformat((row["day"] or "").strip())
                values = {n: float(row[n]) if (row.get(n) or "").strip() else None for n in CSV_NUMBERS}
            except ValueError as error:
                raise UserError(f"Line {line}: {error}") from error
            if any(v is not None and not 0 <= v < 1e12 for v in values.values()):
                raise UserError(f"Line {line}: numbers must be zero or more")
            if any(values[n] is not None and values[n] > 100 for n in ("cpu_avg", "cpu_peak", "mem_peak")):
                raise UserError(f"Line {line}: CPU and memory are percentages, so they cannot be above 100")
            rid, size = (row["resource_id"] or "").strip(), (row["instance_type"] or "").strip()
            if not rid or not size:
                raise UserError(f"Line {line}: resource_id and instance_type are required")
            if not self.catalog.get(size):
                unknown_types.add(size)
            text_value = lambda n: (row.get(n) or "").strip()  # noqa: E731
            resources[rid] = Resource(
                rid, text_value("name") or rid, text_value("service") or "untagged", text_value("team"),
                text_value("environment"), text_value("account_id"), text_value("region"),
                "db" if text_value("role").lower() == "db" else "app",
            )
            rows.append((rid, Observation(day=day, instance_type=size, **values)))
        if not rows:
            raise UserError("The file has no rows")
        with self.store.lock:
            self.store.save_resources(resources.values())
            self.store.save_observations(rows)
            self._advance_paper()
        return {"rows": len(rows), "servers": len(resources), "unknown_types": sorted(unknown_types)}

    # Demo
    def reset_demo(self) -> None:
        if not self.is_demo:
            raise UserError("Only the demo can be reset")
        with self.store.lock:
            self.store.clear(("resources", "observations", "sync_runs", "backtests", *PAPER_TABLES))
            resources, rows = self.feed.history()
            self.store.save_resources(resources)
            self.store.save_observations(rows)
            self.feed.today = demo.OPENING_DAY
            self.store.set_setting("policy", {})
            self.sync()
            self.paper.open(demo.OPENING_DAY)

    def advance_demo(self, days: int) -> int:
        """Let simulated days pass. Each one is read through both connectors."""
        if not self.is_demo:
            raise UserError("Live mode moves forward when new data is synced")
        with self.store.lock:
            done = 0
            while done < days and self.feed.today < demo.LAST_DAY:
                self.feed.today += timedelta(days=1)
                self.sync()
                done += 1
            if not done:
                raise UserError("The demo has reached its last day. Reset it to start again")
            return done

    # Paper mode
    def _paper_ready_day(self) -> Optional[date]:
        day = self.store.last_day_with_both()
        return day if self.is_demo or day is None else day - timedelta(days=LIVE_SETTLE_DAYS)

    def _advance_paper(self) -> int:
        day = self._paper_ready_day()
        return self.paper.advance(day) if day else 0

    def open_paper(self, auto_approve: bool) -> None:
        day = self._paper_ready_day()
        if not day:
            raise UserError("Paper mode needs at least one day with both cost and usage")
        self.paper.open(day, auto_approve)

    def paper_summary(self) -> dict:
        return {"paper": self.paper.summary(),
                "days_left": (demo.LAST_DAY - self.feed.today).days if self.is_demo else None}

    def resolve_orders(self, ids: List[int], approve: bool) -> int:
        if not self.paper.state:
            raise UserError("Paper mode has not been started")
        try:
            return self.paper.resolve(ids, approve)
        except PaperError as error:
            raise UserError(str(error)) from error

    # Analysis
    def overview(self) -> dict:
        day = self.store.last_day_with_both() or self.store.day_range()[1]
        policy = self.store.policy()
        limits = {"cpu_pct": policy.cpu_limit_pct, "mem_pct": policy.mem_limit_pct}
        if not day:
            return {"day": None, "limits": limits, "servers": [], "services": [], "totals": None}
        servers = []
        for resource, history in self.store.fleet(day - timedelta(days=policy.lookback_days), day):
            latest = history[-1]
            if (day - latest.day).days > 3:
                continue  # No longer running
            costs = [o.cost_usd for o in history if o.cost_usd is not None and (day - o.day).days < 7]
            monthly = sum(costs) / len(costs) * DAYS_PER_MONTH if costs else None
            row = {
                "resource_id": resource.resource_id, "name": resource.name, "service": resource.service,
                "team": resource.team, "role": resource.role, "instance_type": latest.instance_type,
                "monthly_usd": monthly, "active_users": latest.active_users, "saving_usd": 0.0,
            }
            held = self.catalog.get(latest.instance_type)
            if held is None:
                servers.append({**row, "status": "unknown", "action": "keep", "to_type": latest.instance_type,
                                "reason": f"{latest.instance_type} is not in the catalog", "evidence": {}})
                continue
            decision = decide(resource, history, held, day, policy, self.catalog)
            runway = decision.evidence.get("days_to_limit")
            if not decision.evidence:
                status = "unknown"
            elif runway == 0:
                status = "short"
            elif decision.action == "add" or (runway is not None and runway <= policy.horizon_days):
                status = "at_risk"
            else:
                status = "oversized" if decision.action == "reduce" else "right_sized"
            if monthly is not None:
                row["saving_usd"] = monthly * (1 - self.catalog.get(decision.to_type).hourly_usd / held.hourly_usd)
            servers.append({**row, "status": status, "action": decision.action, "to_type": decision.to_type,
                            "reason": decision.reason, "evidence": decision.evidence})
        return {"day": day.isoformat(), "limits": limits, "servers": servers, "services": self._by_service(servers),
                "totals": self._totals(servers)}

    @staticmethod
    def _totals(servers: List[dict]) -> dict:
        return {
            "monthly_usd": sum(s["monthly_usd"] or 0 for s in servers), "servers": len(servers),
            "reducible_usd": sum(s["saving_usd"] for s in servers if s["action"] == "reduce"),
            "reduce_count": sum(s["action"] == "reduce" for s in servers),
            "needed_usd": -sum(s["saving_usd"] for s in servers if s["action"] == "add"),
            "add_count": sum(s["action"] == "add" for s in servers),
            "at_risk": sum(s["status"] in ("short", "at_risk") for s in servers),
        }

    @staticmethod
    def _by_service(servers: List[dict]) -> List[dict]:
        order = ["short", "at_risk", "oversized", "right_sized", "unknown"]
        out = []
        for name in sorted({s["service"] for s in servers}):
            group = [s for s in servers if s["service"] == name]
            cost = sum(s["monthly_usd"] or 0 for s in group)
            users = max((s["active_users"] or 0 for s in group), default=0)
            cpu = [s["evidence"]["now"]["cpu_peak_pct"] for s in group if s["evidence"]]
            mem = [m for s in group if s["evidence"] and (m := s["evidence"]["now"]["mem_peak_pct"]) is not None]
            runway = [r for s in group if (r := s["evidence"].get("days_to_limit")) is not None]
            out.append({
                "service": name, "team": next((s["team"] for s in group if s["team"]), ""), "servers": len(group),
                "monthly_usd": cost, "usd_per_1k_users": cost / users * 1000 if users else None,
                "cpu_peak_pct": max(cpu) if cpu else None, "mem_peak_pct": max(mem) if mem else None,
                "days_to_limit": min(runway) if runway else None,
                "status": min((s["status"] for s in group), key=order.index),
                "saving_usd": sum(s["saving_usd"] for s in group),
            })
        return sorted(out, key=lambda s: -s["monthly_usd"])

    def history(self, resource_id: str) -> dict:
        entry = next(((r, h) for r, h in self.store.fleet() if r.resource_id == resource_id), None)
        if not entry:
            raise UserError("That server was not found")
        return {"resource": entry[0].__dict__, "days": [{**o.__dict__, "day": o.day.isoformat()} for o in entry[1][-120:]]}

    def insights(self) -> Optional[dict]:
        """Spending, up to the last day whose cost has settled."""
        day = self._paper_ready_day()
        if not day:
            return None
        return analyse(self.store.fleet(day - timedelta(days=SPIKE_DAYS + BASELINE_DAYS), day), day)

    def ask(self, question: str) -> dict:
        facts = build_facts(self.overview(), self.insights(), self.last_backtest(), self.paper.summary())
        if not facts:
            raise UserError("There is no data to answer from yet. Link your apps or import a file on the Sources page")
        answer = FleetAssistant(facts, self.config.anthropic_api_key, self.config.finsight_model).ask(question)
        return answer.to_dict()

    def backtest_range(self) -> dict:
        first, last = self.store.day_range()
        if not first:
            return {"first": None, "last": None, "suggested_start": None}
        warmup = first + timedelta(days=self.store.policy().lookback_days)
        return {"first": first.isoformat(), "last": last.isoformat(), "suggested_start": min(warmup, last).isoformat()}

    def backtest(self, start: date, end: date) -> dict:
        try:
            result = run_backtest(self.store.fleet(end=end), start, end, self.store.policy(), self.catalog)
        except ValueError as error:
            raise UserError(str(error)) from error
        with self.store.connect() as conn:
            result["id"] = conn.execute("INSERT INTO backtests (result) VALUES (?)", (json.dumps(result),)).lastrowid
            conn.execute("DELETE FROM backtests WHERE id <= ?", (result["id"] - 50,))
        return result

    def last_backtest(self) -> Optional[dict]:
        with self.store.connect() as conn:
            row = conn.execute("SELECT id, result FROM backtests ORDER BY id DESC LIMIT 1").fetchone()
        return {**json.loads(row["result"]), "id": row["id"]} if row else None

    def save_policy(self, policy: Policy) -> None:
        self.store.set_setting("policy", policy.model_dump())
