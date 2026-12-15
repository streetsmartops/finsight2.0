"""Replay history day by day and compare sizing rules.

On each review day a rule sees only observations up to that day, and its change starts
`lead_days` later. Costs and shortages are then scored on the days that followed.
"""
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from finsight.fleet.catalog import Catalog
from finsight.fleet.engine import Rule, decide, decide_capacity_only, decide_cost_only, simulate_day
from finsight.fleet.models import Observation, Policy, Resource

STRATEGIES: List[Tuple[str, str, str, Optional[Rule]]] = [
    ("actual", "What you ran", "The sizes that were really in place.", None),
    ("cost_only", "Cost only", "Halves a server when average CPU is under 25%. Ignores peaks and memory.", decide_cost_only),
    ("capacity_only", "Capacity only", "Adds a size when peaks pass 70% CPU or 80% memory. Ignores price and never shrinks.", decide_capacity_only),
    ("fused", "FinSight", "Picks the cheapest size that fits forecast peak CPU and memory.", decide),
]

Fleet = Sequence[Tuple[Resource, List[Observation]]]


def _run_resource(resource, history, rule, start, end, policy, catalog):
    """Return ([(day, DayResult)], trades) for one server under one rule."""
    results, trades = [], []
    held = last_change = None
    pending: Optional[tuple] = None
    by_day = {o.day: o for o in history}
    day = start
    while day <= end:
        obs = by_day.get(day)
        if obs:
            actual = catalog.get(obs.instance_type)
            if held is None or rule is None:
                held = actual
            if pending and day >= pending[0]:
                held, last_change, pending = pending[1], day, None
            if held is not None and obs.cost_usd is not None:
                results.append((day, simulate_day(resource, obs, held, policy, catalog)))
        if rule and held and obs and not pending and (day - start).days % policy.cadence_days == 0:
            decision = rule(resource, history, held, day, policy, catalog, last_change)
            if decision.to_type != held.name:
                effective = day + timedelta(days=policy.lead_days)
                if effective <= end:
                    pending = (effective, catalog.get(decision.to_type))
                    trades.append({
                        "decided": day.isoformat(), "effective": effective.isoformat(),
                        "resource_id": resource.resource_id, "name": resource.name, "service": resource.service,
                        "action": decision.action, "from": held.name, "to": decision.to_type, "reason": decision.reason,
                    })
        day += timedelta(days=1)
    return results, trades


def _hindsight(resource, history, start, end, policy, catalog) -> Optional[float]:
    """Cheapest single size that would never have been short. Needs the future, so only a reference."""
    days = [o for o in history if start <= o.day <= end and o.cost_usd is not None]
    current = next((catalog.get(o.instance_type) for o in days if catalog.get(o.instance_type)), None)
    if current is None:
        return sum(o.cost_usd for o in days) if days else None
    for size in catalog.candidates(current, same_family=resource.role == "db"):
        results = [simulate_day(resource, o, size, policy, catalog) for o in days]
        if not any(r.short for r in results):
            return sum(r.cost_usd for r in results)
    return sum(o.cost_usd for o in days)


def run_backtest(fleet: Fleet, start: date, end: date, policy: Policy, catalog: Catalog) -> dict:
    if end <= start:
        raise ValueError("The end date must be after the start date")
    days = (end - start).days + 1
    output, baseline_short, baseline_cost = [], set(), 0.0
    for key, label, description, rule in STRATEGIES:
        daily: Dict[date, float] = defaultdict(float)
        service_cost: Dict[str, float] = defaultdict(float)
        short, measured, trades = set(), 0, []
        for resource, history in fleet:
            results, resource_trades = _run_resource(resource, history, rule, start, end, policy, catalog)
            trades += resource_trades
            for day, result in results:
                daily[day] += result.cost_usd
                service_cost[resource.service] += result.cost_usd
                measured += result.measured
                if result.short:
                    short.add((resource.resource_id, day))
        # A spending commitment is owed whether or not it is used.
        series = {d: max(c, policy.commitment_daily_usd) for d, c in daily.items()}
        total = sum(series.values())
        if key == "actual":
            baseline_short, baseline_cost = short, total
        output.append({
            "key": key, "label": label, "description": description,
            "cost_usd": round(total, 2),
            "saving_usd": round(baseline_cost - total, 2),
            "saving_pct": round((baseline_cost - total) / baseline_cost * 100, 1) if baseline_cost else 0,
            "short_days": len(short),
            "short_days_caused": len(short - baseline_short),
            "short_days_avoided": len(baseline_short - short),
            "measured_days": measured,
            "changes": len(trades),
            "daily": [{"day": d.isoformat(), "cost_usd": round(c, 2)} for d, c in sorted(series.items())],
            "by_service": {s: round(c, 2) for s, c in sorted(service_cost.items())},
            "trades": sorted(trades, key=lambda t: (t["decided"], t["name"])),
        })
    if not baseline_cost:
        raise ValueError("There is no cost data between these dates")
    best = [_hindsight(r, h, start, end, policy, catalog) for r, h in fleet]
    best_total = max(sum(b for b in best if b is not None), policy.commitment_daily_usd * days)
    return {
        "start": start.isoformat(), "end": end.isoformat(), "days": days, "servers": len(fleet),
        "policy": policy.model_dump(), "strategies": output,
        "hindsight": {"cost_usd": round(best_total, 2),
                      "saving_pct": round((baseline_cost - best_total) / baseline_cost * 100, 1)},
    }
