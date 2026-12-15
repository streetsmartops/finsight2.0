"""Read-only clients for the cost and capacity apps. They only ever send GET requests."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote

import httpx

from finsight.fleet.models import Resource

UNATTRIBUTED = "__UNATTRIBUTED__"
# The cost app returns at most this many servers for one account and day.
COST_ROW_LIMIT = 1000
WORKERS = 8


class SourceError(Exception):
    """A problem the user can act on."""


def _get(client: httpx.Client, label: str, path: str, **params) -> Any:
    try:
        response = client.get(path, params=params)
    except httpx.HTTPError as error:
        raise SourceError(f"Could not reach the {label} app: {type(error).__name__}") from error
    if response.status_code in (301, 302, 303, 307, 401, 403):
        raise SourceError(f"The {label} app rejected the sign-in. Renew its credentials")
    if response.status_code != 200:
        raise SourceError(f"The {label} app returned an error ({response.status_code}) for {path}")
    try:
        return response.json()
    except ValueError as error:
        raise SourceError(f"The {label} app did not return JSON for {path}. Check its address") from error


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class CostRow:
    cost_usd: float
    instance_type: Optional[str]


class CostClient:
    """Costificator: daily cost for each EC2 instance, markup and Savings Plan fees included."""

    def __init__(self, base_url: str, token: str, service_id: str, timeout: float = 60, transport=None):
        self._service = service_id
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport,
            headers={"Authorization": f"Bearer {token}"},
        )

    def daily_costs(self, day: date, account_ids: Iterable[str]) -> Dict[str, CostRow]:
        rows: Dict[str, CostRow] = {}
        for account in sorted(set(account_ids)):
            page = 1
            while True:
                data = _get(
                    self._client, "cost", "/api/v1/analytics/drilldown",
                    dimension="resource", service_id=self._service, account_id=account,
                    start_date=day.isoformat(), end_date=day.isoformat(), page=page, page_size=100,
                )
                if data["total_count"] >= COST_ROW_LIMIT:
                    raise SourceError(
                        f"Account {account} has {COST_ROW_LIMIT} or more servers, the most the cost app returns"
                    )
                for item in data["items"]:
                    if item["entity_id"] != UNATTRIBUTED and item["entity_id"].startswith("i-"):
                        rows[item["entity_id"]] = CostRow(float(item["total_cost"]), item.get("instance_type"))
                if page >= data["total_pages"]:
                    break
                page += 1
        return rows

    def tags(self, resource_id: str, day: date) -> Dict[str, str]:
        """Tags for one server, or nothing if the cost app does not know it."""
        try:
            data = _get(self._client, "cost", f"/api/v1/analytics/resource/{quote(resource_id, safe='')}",
                        start_date=day.isoformat(), end_date=day.isoformat())
        except SourceError:
            return {}
        return {str(k).lower(): str(v) for k, v in (data.get("tags") or {}).items()}


@dataclass(frozen=True)
class Usage:
    cpu_avg: Optional[float]
    cpu_peak: Optional[float]
    mem_peak: Optional[float]


@dataclass(frozen=True)
class CapacitySnapshot:
    resources: List[Resource]
    instance_types: Dict[str, str]
    usage: Dict[str, Usage]
    ple_min: Dict[str, float]
    active_users: Dict[str, float]


class CapacityClient:
    """CapacitOR: running servers, their Datadog usage and database memory pressure."""

    def __init__(self, base_url: str, cookie: Optional[str], timeout: float = 60, transport=None):
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport,
            headers={"Cookie": cookie} if cookie else {},
        )

    def _usage(self, cluster: str, instance_id: str) -> Usage:
        data = _get(
            self._client, "capacity",
            f"/api/clusters/{quote(cluster, safe='')}/instances/{quote(instance_id, safe='')}/metrics",
            period="1d", refresh="true",
        )
        cpu = data.get("cpu_usage") or {}
        # `memory_usage` there is the fraction of memory that is *free*, so it is not used here.
        # `memory_used_pct` is an optional addition to that app, described in docs/app/CONFIGURATION.md.
        memory = data.get("memory_used_pct") or {}
        peak = _number(cpu.get("max", cpu.get("max_value")))
        if not peak:
            # The app fills gaps with 0. A running server never peaks at exactly 0% CPU.
            return Usage(None, None, None)
        return Usage(
            cpu_avg=_number(cpu.get("avg", cpu.get("avg_value"))),
            cpu_peak=peak,
            mem_peak=_number(memory.get("max", memory.get("max_value"))) or None,
        )

    def snapshot(self) -> CapacitySnapshot:
        clusters = [c["cluster"] for c in _get(self._client, "capacity", "/api/clusters")]
        databases = {i["instanceId"]: i for i in _get(self._client, "capacity", "/api/database-sizing")["instances"]}
        prefetch = _get(self._client, "capacity", "/api/active-users-prefetch")
        resources, types = [], {}
        for cluster in clusters:
            for item in _get(self._client, "capacity", f"/api/clusters/{quote(cluster, safe='')}/instances"):
                if item.get("state") != "running":
                    continue
                types[item["id"]] = item["instance_type"]
                resources.append(Resource(
                    resource_id=item["id"], name=item.get("name") or item["id"], service=cluster,
                    account_id=item.get("account_id") or "", region=item.get("region") or "",
                    role="db" if item["id"] in databases else "app",
                ))
        if not resources:
            raise SourceError("The capacity app lists no running servers. Refresh its AWS data first")
        errors: List[SourceError] = []

        def read(resource: Resource) -> Usage:
            try:
                return self._usage(resource.service, resource.resource_id)
            except SourceError as error:
                errors.append(error)
                return Usage(None, None, None)

        with ThreadPoolExecutor(WORKERS) as pool:
            usage = dict(zip([r.resource_id for r in resources], pool.map(read, resources)))
        # One unreadable server is a gap. All of them means the app cannot reach its metrics.
        if len(errors) == len(resources):
            raise errors[0]
        ple = {}
        for rid, item in databases.items():
            value = _number(((item.get("metrics") or {}).get("ple") or {}).get("min"))
            if value is not None:
                ple[rid] = value
        users = {
            name: value for name, data in (prefetch.get("clusters") or {}).items()
            if (value := _number((data or {}).get("activeUsers"))) is not None
        }
        return CapacitySnapshot(resources, types, usage, ple, users)
