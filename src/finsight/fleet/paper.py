"""Paper mode: follow the recommendations on a copy of the fleet, and score them on real days.

Nothing here can change AWS. Orders only change the sizes in the paper_positions table.
"""
import json
from datetime import date, timedelta
from typing import Optional

from finsight.fleet.catalog import Catalog
from finsight.fleet.db import Store
from finsight.fleet.engine import decide, simulate_day

TABLES = ("paper_positions", "paper_orders", "paper_marks")


class PaperError(Exception):
    pass


class Paper:
    def __init__(self, store: Store, catalog: Catalog):
        self.store, self.catalog = store, catalog

    @property
    def state(self) -> Optional[dict]:
        return self.store.get_setting("paper")

    def open(self, day: date, auto_approve: bool = False) -> None:
        """Start again with the real fleet as it was on `day`."""
        with self.store.lock:
            self.store.clear(TABLES)
            self.store.set_setting("paper", {
                "opened": day.isoformat(), "current": day.isoformat(), "auto_approve": auto_approve,
            })
            with self.store.connect() as conn:
                conn.executemany("INSERT INTO paper_positions (resource_id, instance_type) VALUES (?, ?)", [
                    (r.resource_id, history[-1].instance_type)
                    for r, history in self.store.fleet(day, day)
                    if self.catalog.get(history[-1].instance_type)
                ])
            self._review(day)

    def set_auto_approve(self, on: bool) -> None:
        with self.store.lock:
            self.store.set_setting("paper", {**self.state, "auto_approve": on})

    def advance(self, until: date) -> int:
        """Score each new day in turn. Return how many days were scored."""
        with self.store.lock:
            state = self.state
            if not state:
                return 0
            opened, day, scored = date.fromisoformat(state["opened"]), date.fromisoformat(state["current"]), 0
            while day < until:
                day += timedelta(days=1)
                self._score(day)
                self.store.set_setting("paper", {**state, "current": day.isoformat()})
                if (day - opened).days % self.store.policy().cadence_days == 0:
                    self._review(day)
                scored += 1
            return scored

    def _score(self, day: date) -> None:
        policy = self.store.policy()
        fleet = self.store.fleet(day, day)
        with self.store.connect() as conn:
            for order in conn.execute(
                "SELECT * FROM paper_orders WHERE status = 'approved' AND effective_day <= ?", (day.isoformat(),)
            ).fetchall():
                conn.execute("UPDATE paper_positions SET instance_type = ?, changed_day = ?, order_id = ? WHERE resource_id = ?",
                             (order["to_type"], day.isoformat(), order["id"], order["resource_id"]))
                conn.execute("UPDATE paper_orders SET status = 'active', effective_day = ? WHERE id = ?",
                             (day.isoformat(), order["id"]))
            positions = {r["resource_id"]: r for r in conn.execute("SELECT * FROM paper_positions")}
            for resource, (obs, *_) in fleet:
                actual = self.catalog.get(obs.instance_type)
                if actual is None or obs.cost_usd is None:
                    continue
                position = positions.get(resource.resource_id)
                if position is None:
                    conn.execute("INSERT INTO paper_positions (resource_id, instance_type) VALUES (?, ?)",
                                 (resource.resource_id, obs.instance_type))
                held = self.catalog.get(position["instance_type"]) if position else actual
                real = simulate_day(resource, obs, actual, policy, self.catalog)
                paper = simulate_day(resource, obs, held, policy, self.catalog)
                conn.execute("INSERT OR REPLACE INTO paper_marks VALUES (?,?,?,?,?,?,?,?)", (
                    day.isoformat(), resource.resource_id, held.name, position["order_id"] if position else None,
                    real.cost_usd, paper.cost_usd, real.short, paper.short,
                ))

    def _review(self, day: date) -> None:
        """Propose changes, and withdraw proposals that no longer apply."""
        policy, auto = self.store.policy(), self.state["auto_approve"]
        fleet = self.store.fleet(day - timedelta(days=policy.lookback_days), day)
        with self.store.connect() as conn:
            positions = {r["resource_id"]: r for r in conn.execute("SELECT * FROM paper_positions")}
            open_orders = {r["resource_id"]: r for r in conn.execute(
                "SELECT * FROM paper_orders WHERE status IN ('proposed', 'approved')")}
            for resource, history in fleet:
                position, existing = positions.get(resource.resource_id), open_orders.get(resource.resource_id)
                if position is None or (existing and existing["status"] == "approved"):
                    continue
                held = self.catalog.get(position["instance_type"])
                changed = date.fromisoformat(position["changed_day"]) if position["changed_day"] else None
                decision = decide(resource, history, held, day, policy, self.catalog, changed)
                if existing:
                    if existing["to_type"] == decision.to_type:
                        continue
                    conn.execute("UPDATE paper_orders SET status = 'withdrawn' WHERE id = ?", (existing["id"],))
                if decision.action == "keep":
                    continue
                recent = [o for o in history if o.cost_usd is not None and self.catalog.get(o.instance_type)][-7:]
                daily = sum(
                    o.cost_usd / self.catalog.get(o.instance_type).hourly_usd for o in recent
                ) / len(recent) if recent else 0
                target = self.catalog.get(decision.to_type)
                conn.execute(
                    """INSERT INTO paper_orders (resource_id, created_day, action, from_type, to_type, reason, evidence,
                    expected_daily_usd, status, effective_day) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (resource.resource_id, day.isoformat(), decision.action, held.name, target.name, decision.reason,
                     json.dumps(decision.evidence), daily * (held.hourly_usd - target.hourly_usd),
                     "approved" if auto else "proposed",
                     (day + timedelta(days=policy.lead_days)).isoformat() if auto else None),
                )

    def resolve(self, order_ids, approve: bool) -> int:
        with self.store.lock:
            current = date.fromisoformat(self.state["current"])
            effective = (current + timedelta(days=self.store.policy().lead_days)).isoformat()
            with self.store.connect() as conn:
                changed = sum(conn.execute(
                    "UPDATE paper_orders SET status = ?, effective_day = ? WHERE id = ? AND status = 'proposed'",
                    ("approved" if approve else "rejected", effective if approve else None, order_id),
                ).rowcount for order_id in order_ids)
            if not changed:
                raise PaperError("That proposal is no longer open")
            return changed

    def summary(self) -> Optional[dict]:
        state = self.state
        if not state:
            return None
        floor = self.store.policy().commitment_daily_usd
        with self.store.connect() as conn:
            daily = [{
                "day": r["day"], "actual_usd": round(max(r["a"], floor), 2), "paper_usd": round(max(r["p"], floor), 2),
                "actual_short": r["s"], "paper_short": r["ps"],
            } for r in conn.execute(
                """SELECT day, SUM(actual_usd) a, SUM(paper_usd) p, SUM(actual_short) s, SUM(paper_short) ps
                FROM paper_marks GROUP BY day ORDER BY day""")]
            caused, avoided = conn.execute(
                """SELECT COALESCE(SUM(paper_short AND NOT actual_short), 0),
                COALESCE(SUM(actual_short AND NOT paper_short), 0) FROM paper_marks""").fetchone()
            orders = [dict(r) for r in conn.execute(
                """SELECT o.*, r.name, r.service, r.team, COUNT(m.day) AS days_active,
                    COALESCE(SUM(m.paper_usd), 0) AS paper_usd,
                    COALESCE(SUM(m.paper_short), 0) AS short_days
                FROM paper_orders o JOIN resources r USING (resource_id)
                LEFT JOIN paper_marks m ON m.order_id = o.id
                GROUP BY o.id ORDER BY o.created_day DESC, r.name""")]
        for order in orders:
            order["evidence"] = json.loads(order["evidence"])
            # Compared with the size it replaced, so a second change is not credited with the first one's saving.
            ratio = self.catalog.get(order["from_type"]).hourly_usd / self.catalog.get(order["to_type"]).hourly_usd
            order["realised_usd"] = round(order.pop("paper_usd") * (ratio - 1), 2)
        actual, paper = sum(d["actual_usd"] for d in daily), sum(d["paper_usd"] for d in daily)
        return {
            **state, "days": len(daily), "actual_usd": round(actual, 2), "paper_usd": round(paper, 2),
            "saving_usd": round(actual - paper, 2),
            "saving_pct": round((actual - paper) / actual * 100, 1) if actual else 0,
            "actual_short_days": sum(d["actual_short"] for d in daily),
            "paper_short_days": sum(d["paper_short"] for d in daily),
            "short_days_caused": caused, "short_days_avoided": avoided,
            "daily": daily, "orders": orders,
        }
