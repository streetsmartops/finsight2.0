"""Run from the repository root: pytest tests/fleet"""
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from finsight.fleet import demo
from finsight.fleet.backtest import run_backtest
from finsight.fleet.catalog import Catalog
from finsight.fleet.config import PACKAGE_DIR, Config
from finsight.fleet.connectors import CapacityClient, CostClient, SourceError
from finsight.fleet.engine import decide, forecast, simulate_day
from finsight.fleet.main import create_app
from finsight.fleet.models import Observation, Policy, Resource
from finsight.fleet.service import Service

CATALOG = Catalog.load(PACKAGE_DIR / "data" / "instance_catalog.csv")
POLICY = Policy()
D0 = date(2026, 1, 1)
APP, DB = Resource("i-1", "web"), Resource("i-2", "db", role="db")


def series(days, size="m6a.2xlarge", cpu=30, mem=30, ple=None, cost=10.0, avg=None):
    value = lambda v, i: v(i) if callable(v) else v
    return [Observation(D0 + timedelta(days=i), size, cost, avg if avg is not None else value(cpu, i) / 2,
                        value(cpu, i), value(mem, i), ple) for i in range(days)]


def run(history, resource=APP, size="m6a.2xlarge", policy=POLICY, last_change=None):
    return decide(resource, history, CATALOG.get(size), history[-1].day, policy, CATALOG, last_change)


# Decisions
def test_reduces_when_cpu_and_memory_both_fit():
    d = run(series(40))
    assert (d.action, d.to_type) == ("reduce", "m6a.xlarge")
    assert d.evidence["after"]["cpu_peak_pct"] == 60


def test_keeps_memory_bound_server_with_idle_cpu():
    d = run(series(40, size="r6a.2xlarge", cpu=10, mem=78), size="r6a.2xlarge")
    assert d.action == "keep" and "memory" in d.reason


def test_one_busy_day_blocks_a_reduction():
    d = run(series(40, cpu=lambda i: 85 if i == 20 else 10))
    assert d.action == "keep"


def test_unknown_memory_never_reduces_memory():
    d = run(series(40, size="m6a.2xlarge", cpu=20, mem=None))
    assert CATALOG.get(d.to_type).memory_gb >= 32


def test_growth_adds_capacity_before_the_limit():
    history = series(40, cpu=lambda i: 45 + i)
    assert max(o.cpu_peak for o in history) < POLICY.cpu_limit_pct
    d = run(history)
    assert d.action == "add" and 0 < d.evidence["days_to_limit"] <= POLICY.horizon_days


def test_a_single_jump_is_not_treated_as_growth():
    points = [(D0 + timedelta(days=i), 2.0 if i < 14 else 4.0) for i in range(35)]
    assert forecast(points, 30).high == 4.0


def test_month_end_spikes_are_not_treated_as_growth():
    points = [(D0 + timedelta(days=i), 12.0 if i in (1, 2, 32, 33) else 2.0) for i in range(35)]
    assert forecast(points, 30).high == 12.0


def test_steady_growth_with_quiet_weekends_is_projected():
    points = [(d := D0 + timedelta(days=i), (4 + 0.05 * i) * (0.7 if d.weekday() > 4 else 1)) for i in range(35)]
    assert forecast(points, 30).high == pytest.approx(4 + 0.05 * 64, abs=0.3)


def test_database_uses_page_life_not_memory_percent():
    full = dict(size="r6i.4xlarge", cpu=25, mem=97)
    assert run(series(40, ple=2600, **full), DB, "r6i.4xlarge").to_type == "r6i.2xlarge"
    assert run(series(40, ple=800, **full), DB, "r6i.4xlarge").action == "keep"
    assert run(series(40, ple=None, **full), DB, "r6i.4xlarge").action == "keep"


def test_burstable_respects_sustained_cpu():
    d = run(series(40, size="t3a.large", cpu=45, mem=20, avg=28), size="t3a.large")
    assert d.to_type != "t3a.medium"


def test_needs_enough_data_and_respects_cooldown():
    assert run(series(10)).action == "keep"
    history = series(40)
    assert run(history, last_change=history[-1].day - timedelta(days=5)).action == "keep"


def test_simulated_cost_and_shortage():
    obs = Observation(D0, "m6a.2xlarge", 10.0, 20, 50, 30)
    half = simulate_day(APP, obs, CATALOG.get("m6a.xlarge"), POLICY, CATALOG)
    assert half.cost_usd == pytest.approx(5.0) and half.short and half.causes == ["CPU"]
    same = simulate_day(APP, obs, CATALOG.get("m6a.2xlarge"), POLICY, CATALOG)
    assert same.cost_usd == 10.0 and not same.short


# Backtest
def strategy(result, key):
    return next(s for s in result["strategies"] if s["key"] == key)


def test_backtest_does_not_look_ahead():
    """Changing the future must not change any decision made before it."""
    calm = series(120)
    cut = D0 + timedelta(days=80)
    storm = [o if o.day <= cut else Observation(o.day, o.instance_type, 10.0, 50, 99, 99) for o in calm]
    start, end = D0 + timedelta(days=35), D0 + timedelta(days=119)
    for key in ("cost_only", "capacity_only", "fused"):
        before = [
            [t for t in strategy(run_backtest([(APP, h)], start, end, POLICY, CATALOG), key)["trades"]
             if t["decided"] <= cut.isoformat()] for h in (calm, storm)
        ]
        assert before[0] == before[1]


def test_backtest_totals():
    start, end = D0 + timedelta(days=35), D0 + timedelta(days=64)
    result = run_backtest([(APP, series(65))], start, end, POLICY, CATALOG)
    assert strategy(result, "actual")["cost_usd"] == 300
    fused = strategy(result, "fused")
    # Two days at the old size while the change is made, then 28 at half the price.
    assert fused["cost_usd"] == pytest.approx(2 * 10 + 28 * 5)
    assert fused["short_days"] == 0 and fused["changes"] == 1


def test_commitment_limits_savings():
    policy = Policy(commitment_daily_usd=8)
    result = run_backtest([(APP, series(65))], D0 + timedelta(days=35), D0 + timedelta(days=64), policy, CATALOG)
    assert strategy(result, "fused")["cost_usd"] == pytest.approx(2 * 10 + 28 * 8)


# Connectors
def test_connectors_match_the_demo_feed():
    feed = demo.DemoFeed(CATALOG)
    cost = CostClient("http://cost", demo.TOKEN, "AmazonEC2", transport=feed.cost_transport())
    capacity = CapacityClient("http://capacity", demo.COOKIE, transport=feed.capacity_transport())
    costs, snap = cost.daily_costs(demo.OPENING_DAY, ["111111111111"]), capacity.snapshot()
    assert set(costs) == {r.resource_id for r in snap.resources} and len(costs) == 30
    for rid, (_, days) in feed.data.items():
        o = days[demo.OPENING_DAY]
        assert (costs[rid].cost_usd, snap.usage[rid].cpu_peak, snap.usage[rid].mem_peak) == (o.cost_usd, o.cpu_peak, o.mem_peak)


def test_free_memory_is_not_read_as_used_memory():
    """The capacity app's memory_usage is the free fraction, so it must be ignored."""
    def reply(request):
        path = request.url.path
        if path == "/api/clusters":
            return httpx.Response(200, json=[{"cluster": "web"}])
        if path.endswith("/instances"):
            return httpx.Response(200, json=[{"id": "i-1", "instance_type": "m6a.large", "state": "running"}])
        if path.endswith("/metrics"):
            return httpx.Response(200, json={"cpu_usage": {"avg": 5, "max": 9}, "memory_usage": {"avg": 0.9, "max": 0.95}})
        return httpx.Response(200, json={"instances": [], "clusters": {}})
    snap = CapacityClient("http://capacity", None, transport=httpx.MockTransport(reply)).snapshot()
    assert snap.usage["i-1"].cpu_peak == 9 and snap.usage["i-1"].mem_peak is None


def capacity_with(servers, metrics):
    def reply(request):
        path = request.url.path
        if path == "/api/clusters":
            return httpx.Response(200, json=[{"cluster": "web"}])
        if path.endswith("/instances"):
            return httpx.Response(200, json=[{"id": i, "instance_type": "m6a.large", "state": "running"} for i in servers])
        if path.endswith("/metrics"):
            return metrics(path.split("/")[-2])
        return httpx.Response(200, json={"instances": [], "clusters": {}})
    return CapacityClient("http://capacity", None, transport=httpx.MockTransport(reply))


def test_one_unreadable_server_is_a_gap_but_all_is_an_error():
    good = httpx.Response(200, json={"cpu_usage": {"avg": 5, "max": 9}, "memory_used_pct": {"avg": 30, "max": 40}})
    bad = httpx.Response(500)
    usage = capacity_with(["i-1", "i-2"], lambda i: good if i == "i-1" else bad).snapshot().usage
    assert usage["i-1"].mem_peak == 40 and usage["i-2"].cpu_peak is None
    with pytest.raises(SourceError):
        capacity_with(["i-1", "i-2"], lambda i: bad).snapshot()


def test_missing_usage_is_not_read_as_idle():
    empty = httpx.Response(200, json={"cpu_usage": {"avg": 0, "max": 0}})
    assert capacity_with(["i-1"], lambda i: empty).snapshot().usage["i-1"].cpu_peak is None


def test_empty_capacity_app_is_an_error():
    with pytest.raises(SourceError, match="no running servers"):
        capacity_with([], None).snapshot()


@pytest.mark.parametrize("status,words", [(401, "sign-in"), (302, "sign-in"), (500, "error (500)")])
def test_connector_errors_are_clear(status, words):
    client = CostClient("http://cost", "x", "AmazonEC2", transport=httpx.MockTransport(lambda r: httpx.Response(status)))
    with pytest.raises(SourceError) as error:
        client.daily_costs(D0, ["1"])
    assert words in str(error.value)


# App
@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Config(_env_file=None, database_path=tmp_path / "demo.db"))) as c:
        yield c


def test_demo_flow(client):
    view = client.get("/api/paper").json()
    orders = view["paper"]["orders"]
    assert orders and all(o["status"] == "proposed" for o in orders)
    ids = [o["id"] for o in orders]
    assert client.post("/api/paper/orders", json={"ids": ids, "approve": True}).status_code == 200
    assert client.post("/api/paper/orders", json={"ids": ids, "approve": True}).status_code == 400
    paper = client.post("/api/demo/advance", json={"days": 30}).json()["paper"]
    assert paper["days"] == 30 and paper["saving_usd"] > 0
    # Each order's result adds up to the total.
    assert sum(o["realised_usd"] for o in paper["orders"]) == pytest.approx(paper["saving_usd"], abs=0.5)
    sources = client.get("/api/sources").json()
    assert sources["match"]["both"] == 30 and sources["latest"]["cost"]["ok"]


def test_doing_nothing_matches_reality(client):
    paper = client.post("/api/demo/advance", json={"days": 10}).json()["paper"]
    assert paper["saving_usd"] == 0 and paper["short_days_caused"] == 0


def test_demo_is_repeatable(client):
    first = client.post("/api/demo/advance", json={"days": 14}).json()["paper"]["actual_usd"]
    client.post("/api/demo/reset")
    assert client.post("/api/demo/advance", json={"days": 14}).json()["paper"]["actual_usd"] == first


def test_demo_stops_at_its_last_day(client):
    assert client.post("/api/demo/advance", json={"days": 60}).json()["days_left"] == 0
    assert client.post("/api/demo/advance", json={"days": 1}).status_code == 400


def test_one_source_failing_keeps_the_other(client):
    service = client.app.state.service
    service.feed._cost = lambda request: httpx.Response(503)
    service.feed.today += timedelta(days=1)
    result = client.post("/api/sources/sync").json()["sources"]
    assert result["capacity"]["ok"] and not result["cost"]["ok"]
    assert "503" in result["cost"]["message"]


def test_policy_validation(client):
    good = client.get("/api/policy").json()["policy"]
    assert client.put("/api/policy", json={**good, "cpu_target_pct": 60}).status_code == 200
    bad = client.put("/api/policy", json={**good, "cpu_target_pct": 95})
    assert bad.status_code == 422 and "below the CPU limit" in bad.json()["detail"]


TOKEN = "t" * 24


@pytest.fixture
def live(tmp_path):
    config = Config(_env_file=None, app_mode="live", api_token=TOKEN, database_path=tmp_path / "live.db")
    with TestClient(create_app(config), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def test_live_mode_needs_a_token(live):
    with pytest.raises(ValueError):
        Config(_env_file=None, app_mode="live")
    assert live.get("/api/overview", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert live.get("/health", headers={"Authorization": ""}).status_code == 200
    assert live.get("/api/overview").json()["servers"] == []


def test_csv_import_and_backtest(live):
    lines = ["resource_id,day,instance_type,cost_usd,cpu_avg,cpu_peak,mem_peak"]
    lines += [f"i-1,{o.day},{o.instance_type},10,15,30,30" for o in series(80)]
    assert live.post("/api/sources/import", content="\n".join(lines)).json()["rows"] == 80
    span = live.get("/api/backtest").json()["range"]
    result = live.post("/api/backtest", json={"start": span["suggested_start"], "end": span["last"]}).json()
    assert strategy(result, "fused")["saving_usd"] > 0
    assert live.post("/api/paper/open", json={"auto_approve": False}).json()["paper"]["opened"] == "2026-03-19"
    assert live.post("/api/demo/advance", json={"days": 1}).status_code == 400


@pytest.mark.parametrize("text,words", [
    ("a,b\n1,2", "needs these columns"),
    ("resource_id,day,instance_type,cpu_peak\ni-1,2026-01-01,m6a.large,140", "above 100"),
    ("resource_id,day,instance_type,cost_usd\ni-1,2026-01-01,m6a.large,nan", "zero or more"),
    ("resource_id,day,instance_type\ni-1,yesterday,m6a.large", "Line 2"),
])
def test_csv_errors(live, text, words):
    reply = live.post("/api/sources/import", content=text)
    assert reply.status_code == 400 and words in reply.json()["detail"]


def test_demo_and_live_data_cannot_mix(tmp_path):
    path = tmp_path / "x.db"
    Service(Config(_env_file=None, database_path=path))
    with pytest.raises(RuntimeError):
        Service(Config(_env_file=None, app_mode="live", api_token=TOKEN, database_path=path))
