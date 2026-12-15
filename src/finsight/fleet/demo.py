"""Simulated company for demo mode, and a stand-in for the two source apps.

Demand is generated from fixed rules and a fixed seed, so every demo shows the same numbers.
`DemoFeed` answers the same requests as the real apps. Demo mode therefore runs the real
connectors, and only the network is replaced.
"""
import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Dict, List, Tuple
from urllib.parse import unquote

import httpx

from finsight.fleet.catalog import Catalog
from finsight.fleet.models import Observation, Resource

START = date(2026, 4, 1)
DAYS = 240
# The demo opens here. The remaining days arrive one at a time.
HISTORY_DAYS = 180
OPENING_DAY = START + timedelta(days=HISTORY_DAYS - 1)
LAST_DAY = START + timedelta(days=DAYS - 1)

# Discounts and markup together, relative to list price.
EFFECTIVE_RATE = 0.82
TOKEN, COOKIE = "demo-token", "capacitor_session=demo"

Curve = Callable[[int, date], float]


@dataclass(frozen=True)
class Profile:
    service: str
    team: str
    count: int
    instance_type: str
    cpu_peak: Curve             # vCPUs at the daily peak
    avg_ratio: float            # average CPU as a share of peak
    memory_gb: Curve
    users: float
    ple: float = 0              # databases only


def _weekly(level: float, dip: float = 0.35) -> Curve:
    return lambda i, d: level * (1 - dip if d.weekday() >= 5 else 1)


def _flat(level: float) -> Curve:
    return lambda i, d: level


def _growing(level: float, per_day: float) -> Curve:
    return lambda i, d: level * (1 + per_day * i) * (0.8 if d.weekday() >= 5 else 1)


def _month_end(quiet: float, busy: float) -> Curve:
    return lambda i, d: busy if (d + timedelta(days=2)).month != d.month else quiet


def _jump(before: Curve, factor: float, day: int) -> Curve:
    return lambda i, d: before(i, d) * (factor if i >= day else 1)


PROFILES: List[Profile] = [
    Profile("checkout-web", "Storefront", 4, "m6a.2xlarge", _growing(3.6, 0.0046), 0.5, _growing(13, 0.001), 5200),
    Profile("catalog-api", "Storefront", 4, "m6a.4xlarge", _weekly(3.4), 0.45, _flat(12), 5200),
    Profile("search", "Storefront", 3, "r6a.2xlarge", _weekly(2.0), 0.4, _flat(47), 5200),
    Profile("billing-batch", "Finance", 2, "c6a.4xlarge", _month_end(1.8, 12.6), 0.35, _month_end(8, 20), 300),
    # Demand jumps after the demo opens. Nothing in the history warns of it.
    Profile("reporting", "Finance", 3, "m6a.2xlarge", _jump(_weekly(2.3), 1.75, 208), 0.35, _flat(10), 700),
    Profile("orders-db", "Platform", 2, "r6i.4xlarge", _weekly(4.2), 0.5, _flat(110), 5200, ple=2600),
    Profile("ledger-db", "Finance", 2, "r6i.2xlarge", _weekly(2.2), 0.5, _flat(56), 300, ple=780),
    Profile("notifications", "Platform", 4, "t3a.large", _weekly(0.5), 0.3, _flat(2.2), 5200),
    # A partner launch doubles demand during the history, with no warning.
    Profile("partner-gateway", "Platform", 3, "m6a.xlarge", _jump(_weekly(1.75), 2.15, 140), 0.45, _flat(7), 900),
    Profile("staff-portal", "Corporate IT", 3, "m6a.xlarge",
            lambda i, d: max(0.5, 2.4 - 0.009 * i) * (0.5 if d.weekday() >= 5 else 1), 0.35, _flat(5), 400),
]
# Days when a service cost more because a discount stopped applying: first day, last day, price factor.
PRICE_SPIKES = {"search": (118, 121, 1.38), "catalog-api": (168, 170, 1.32), "staff-portal": (195, 197, 1.5)}
DATABASES = {p.service for p in PROFILES if p.ple}


def build(catalog: Catalog) -> Dict[str, Tuple[Resource, Dict[date, Observation]]]:
    rng = random.Random(20260401)
    out = {}
    for p_index, p in enumerate(PROFILES):
        size = catalog.get(p.instance_type)
        for n in range(1, p.count + 1):
            rid = f"i-0demo{p_index:02d}{n:02d}{rng.randrange(16**6):06x}"
            is_db = p.service in DATABASES
            name = f"{p.service}-sql{n:02d}" if is_db else f"{p.service}-{n:02d}"
            resource = Resource(
                rid, name, p.service, p.team, "production", "111111111111", "us-east-1", "db" if is_db else "app"
            )
            bias = rng.uniform(0.96, 1.04)
            days = {}
            first, last, factor = PRICE_SPIKES.get(p.service, (0, -1, 1))
            for i in range(DAYS):
                day = START + timedelta(days=i)
                noise = bias * (1 + max(-0.08, min(0.08, rng.gauss(0, 0.03))))
                # A busy server cannot report more than 100%.
                cpu_peak = min(100.0, p.cpu_peak(i, day) * noise / size.vcpu * 100)
                weekend = 0.6 if day.weekday() >= 5 else 1
                days[day] = Observation(
                    day=day, instance_type=p.instance_type,
                    cost_usd=round(size.hourly_usd * 24 * EFFECTIVE_RATE * rng.uniform(0.99, 1.01)
                                   * (factor if first <= i <= last else 1), 4),
                    cpu_avg=round(cpu_peak * p.avg_ratio, 2), cpu_peak=round(cpu_peak, 2),
                    mem_peak=round(min(99.0, p.memory_gb(i, day) * (1 + rng.gauss(0, 0.01)) / size.memory_gb * 100), 2),
                    ple_min=round(p.ple * rng.uniform(0.85, 1.15)) if is_db else None,
                    active_users=round(p.users * weekend * (1 + 0.0015 * i) * (1 + 0.04 * math.sin(i / 9))),
                )
            out[rid] = (resource, days)
    return out


class DemoFeed:
    """Answers like the cost and capacity apps, up to `today`."""

    def __init__(self, catalog: Catalog):
        self.data = build(catalog)
        self.today = OPENING_DAY

    def history(self):
        resources = [r for r, _ in self.data.values()]
        rows = [(rid, o) for rid, (_, days) in self.data.items() for d, o in days.items() if d <= OPENING_DAY]
        return resources, rows

    def cost_transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._cost)

    def capacity_transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._capacity)

    def _cost(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"detail": "Could not validate credentials"})
        path, query = request.url.path, request.url.params
        if path.startswith("/api/v1/analytics/resource/"):
            entry = self.data.get(path.rsplit("/", 1)[1])
            if not entry:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json={"tags": {"team": entry[0].team, "environment": entry[0].environment}})
        if path != "/api/v1/analytics/drilldown":
            return httpx.Response(404, json={"detail": "Not found"})
        day = date.fromisoformat(query["start_date"])
        page, size = int(query["page"]), int(query["page_size"])
        items = [
            {"entity_id": rid, "entity_name": r.name, "total_cost": days[day].cost_usd,
             "instance_type": days[day].instance_type}
            for rid, (r, days) in self.data.items()
            if day <= self.today and day in days and r.account_id == query["account_id"]
        ]
        return httpx.Response(200, json={
            "items": items[(page - 1) * size:page * size], "total_count": len(items),
            "page": page, "page_size": size, "total_pages": -(-len(items) // size),
        })

    def _capacity(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("cookie") != COOKIE:
            return httpx.Response(401, json={"error": "Authentication required"})
        parts = [unquote(p) for p in request.url.raw_path.decode().split("?")[0].strip("/").split("/")]
        now = {rid: (r, days[self.today]) for rid, (r, days) in self.data.items()}
        if parts == ["api", "clusters"]:
            return httpx.Response(200, json=[{"cluster": p.service, "instance_count": p.count} for p in PROFILES])
        if parts == ["api", "database-sizing"]:
            return httpx.Response(200, json={"instances": [
                {"instanceId": rid, "metrics": {"ple": {"min": o.ple_min}}} for rid, (r, o) in now.items() if r.role == "db"
            ]})
        if parts == ["api", "active-users-prefetch"]:
            return httpx.Response(200, json={"clusters": {r.service: {"activeUsers": o.active_users} for r, o in now.values()}})
        if parts[:2] == ["api", "clusters"] and parts[3:] == ["instances"]:
            return httpx.Response(200, json=[
                {"id": rid, "name": r.name, "cluster": r.service, "instance_type": o.instance_type, "state": "running",
                 "region": r.region, "account_id": r.account_id}
                for rid, (r, o) in now.items() if r.service == parts[2]
            ])
        if len(parts) == 6 and parts[5] == "metrics" and parts[4] in now:
            o = now[parts[4]][1]
            return httpx.Response(200, json={
                "cpu_usage": {"avg": o.cpu_avg, "max": o.cpu_peak},
                "memory_used_pct": {"max": o.mem_peak},
            })
        return httpx.Response(404, json={"error": "Not found"})
