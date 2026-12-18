"""The overview's numbers: per-server status and cost, rolled up by service and in total."""
from datetime import date
from typing import List, Optional, TypedDict

from finsight.fleet.models import Decision, Observation, Policy

DAYS_PER_MONTH = 365 / 12
COST_WINDOW_DAYS = 7  # monthly cost is the last week's daily average, scaled up
# Worst first: a service takes the status of its worst server.
STATUS_ORDER = ["short", "at_risk", "oversized", "right_sized", "unknown"]


# The shapes below are what the API returns as JSON (see frontend/src/types.ts).
class ServerRow(TypedDict):
    resource_id: str
    name: str
    service: str
    team: str
    role: str
    instance_type: str
    monthly_usd: Optional[float]
    active_users: Optional[float]
    saving_usd: float
    status: str  # one of STATUS_ORDER
    action: str  # keep, add or reduce
    to_type: str
    reason: str
    evidence: dict


class ServiceRow(TypedDict):
    service: str
    team: str
    servers: int
    monthly_usd: float
    usd_per_1k_users: Optional[float]
    cpu_peak_pct: Optional[float]
    mem_peak_pct: Optional[float]
    days_to_limit: Optional[int]
    status: str
    saving_usd: float


class Totals(TypedDict):
    monthly_usd: float
    servers: int
    reducible_usd: float
    reduce_count: int
    needed_usd: float
    add_count: int
    at_risk: int



def monthly_cost(history: List[Observation], day: date) -> Optional[float]:
    """Average daily cost over the last week, scaled to a month."""
    costs = [o.cost_usd for o in history if o.cost_usd is not None and (day - o.day).days < COST_WINDOW_DAYS]
    return sum(costs) / len(costs) * DAYS_PER_MONTH if costs else None


def server_status(decision: Decision, policy: Policy) -> str:
    runway = decision.evidence.get("days_to_limit")
    if not decision.evidence:
        return "unknown"
    if runway == 0:
        return "short"
    if decision.action == "add" or (runway is not None and runway <= policy.horizon_days):
        return "at_risk"
    return "oversized" if decision.action == "reduce" else "right_sized"


def totals(servers: List[ServerRow]) -> Totals:
    adds = [s for s in servers if s["action"] == "add"]
    reduces = [s for s in servers if s["action"] == "reduce"]
    return {
        "monthly_usd": sum(s["monthly_usd"] or 0 for s in servers),
        "servers": len(servers),
        "reducible_usd": sum(s["saving_usd"] for s in reduces),
        "reduce_count": len(reduces),
        "needed_usd": -sum(s["saving_usd"] for s in adds),
        "add_count": len(adds),
        "at_risk": sum(s["status"] in ("short", "at_risk") for s in servers),
    }


def by_service(servers: List[ServerRow]) -> List[ServiceRow]:
    names = sorted({s["service"] for s in servers})
    rows = [service_row(name, [s for s in servers if s["service"] == name]) for name in names]
    return sorted(rows, key=lambda row: -row["monthly_usd"])


def service_row(name: str, group: List[ServerRow]) -> ServiceRow:
    measured = [s["evidence"] for s in group if s["evidence"]]
    cpu = [e["now"]["cpu_peak_pct"] for e in measured]
    mem = [e["now"]["mem_peak_pct"] for e in measured if e["now"]["mem_peak_pct"] is not None]
    runway = [s["evidence"].get("days_to_limit") for s in group]
    runway = [days for days in runway if days is not None]
    cost = sum(s["monthly_usd"] or 0 for s in group)
    users = max((s["active_users"] or 0 for s in group), default=0)
    return {
        "service": name,
        "team": next((s["team"] for s in group if s["team"]), ""),
        "servers": len(group),
        "monthly_usd": cost,
        "usd_per_1k_users": cost / users * 1000 if users else None,
        "cpu_peak_pct": max(cpu) if cpu else None,
        "mem_peak_pct": max(mem) if mem else None,
        "days_to_limit": min(runway) if runway else None,
        "status": min((s["status"] for s in group), key=STATUS_ORDER.index),
        "saving_usd": sum(s["saving_usd"] for s in group),
    }
