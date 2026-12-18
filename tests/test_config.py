"""
Config management: the typed model, the versioned store, the backtest gates
and the control-plane API (candidate -> backtest -> gate -> apply -> rollback).
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

from finsight import FinSightRAG, generate                       # noqa: E402
from finsight import config_backtest as bt                              # noqa: E402
from finsight.engine_config import (                                    # noqa: E402
    ConfigError, ConfigStore, FinSightConfig, diff, list_candidates, load_default,
)

COST_Q = "Why did our cloud spend spike, and where?"


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

def test_committed_baseline_equals_code_defaults():
    """config/finsight.default.json must not drift from the dataclass defaults."""
    assert load_default().to_dict() == FinSightConfig().to_dict()
    assert load_default().fingerprint() == FinSightConfig().fingerprint()


def test_fingerprint_tracks_content():
    a = FinSightConfig()
    assert a.fingerprint() == FinSightConfig().fingerprint()
    assert a.merged({"anomaly_z_threshold": 3.0}).fingerprint() != a.fingerprint()
    assert a.merged({"flags": {"action_cues": False}}).fingerprint() != a.fingerprint()


@pytest.mark.parametrize("overrides, msg", [
    ({"anomaly_z_threshold": 99}, "outside"),
    ({"retrieval_top_k": 2.5}, "integer"),
    ({"warning_window_days": 60, "forecast_horizon_days": 30}, "cannot exceed"),
    ({"not_a_param": 1}, "not_a_param"),
    ({"flags": {"not_a_flag": True}}, "not_a_flag"),
    ({"flags": {"llm_composer": "yes"}}, "true or false"),
])
def test_invalid_configs_are_rejected(overrides, msg):
    with pytest.raises(ConfigError, match=msg):
        FinSightConfig().merged(overrides)


def test_merge_ignores_meta_keys_and_diff_reports_flags():
    base = FinSightConfig()
    cand = base.merged({"_description": "x", "_expect": "PASS", "capacity_threshold_pct": 75,
                        "flags": {"anomaly_intent_boost": True}})
    keys = {d["key"] for d in diff(base, cand)}
    assert keys == {"capacity_threshold_pct", "flags.anomaly_intent_boost"}


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def test_store_versions_and_rollback_are_append_only(tmp_path):
    store = ConfigStore(tmp_path)
    assert [e["version"] for e in store.history()] == [1]
    assert store.active_entry()["verdict"] == "BASELINE"

    v2 = store.apply(store.active().merged({"anomaly_z_threshold": 5.0}),
                     author="t", note="n", verdict="PASS")
    assert v2["version"] == 2 and v2["changes"] == [{"key": "anomaly_z_threshold", "from": 4.0, "to": 5.0}]

    v3 = store.apply(FinSightConfig.from_dict(store.version(1)["config"]),
                     author="t", note="undo", verdict="ROLLBACK", rollback_of=1)
    assert v3["version"] == 3 and v3["rollback_of"] == 1
    assert store.active().fingerprint() == FinSightConfig().fingerprint()
    # History survives a reopen; nothing was rewritten.
    assert [e["version"] for e in ConfigStore(tmp_path).history()] == [1, 2, 3]


def test_store_refuses_invalid_config(tmp_path):
    store = ConfigStore(tmp_path)
    bad = FinSightConfig()
    bad.anomaly_z_threshold = 50
    with pytest.raises(ConfigError):
        store.apply(bad, author="t", note="", verdict="PASS")
    assert len(store.history()) == 1


# --------------------------------------------------------------------------- #
# Engines honour the config; defaults change nothing
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def data():
    return generate()


def _top3_services(rag):
    import re
    ev = rag.ask(COST_Q).evidence[:3]
    return [(re.search(r"(\S+) spend for", e.text) or [None, e.source])[1] for e in ev]


def test_anomaly_intent_flag_is_off_by_default_and_fixes_cost01_when_on(data):
    cost, util = data
    off = FinSightRAG(cost, util, config=FinSightConfig())
    on = FinSightRAG(cost, util, config=FinSightConfig().merged({"flags": {"anomaly_intent_boost": True}}))
    assert "EKS-Compute" not in _top3_services(off)
    assert "EKS-Compute" in _top3_services(on)


def test_detector_threshold_flows_into_the_knowledge_base(data):
    cost, util = data
    strict = FinSightRAG(cost, util, config=FinSightConfig().merged({"anomaly_z_threshold": 6.0}))
    summary = next(c for c in strict.cards if "n_anomalies" in c.metadata)
    assert summary.metadata["n_anomalies"] == 18


def test_action_cues_flag(data):
    cost, util = data
    off = FinSightRAG(cost, util, config=FinSightConfig().merged({"flags": {"action_cues": False}}))
    assert "Recommended action" not in off.ask(COST_Q).answer


# --------------------------------------------------------------------------- #
# Backtest
# --------------------------------------------------------------------------- #

def test_baseline_backtest_metrics():
    r = bt.run(load_default())
    assert r["anomalies"]["labelled_incident_days"] == 15
    assert r["anomalies"]["recall"] == 1.0
    assert r["capacity"]["alert_recall"] == 1.0
    assert r["rag"]["grounding_rate"] == 1.0 and r["rag"]["decline_accuracy"] == 1.0
    # The drill really does inject bad citations, and verification catches all of them.
    assert r["guardrail"]["llm_answers_rejected"] > 0
    assert r["guardrail"]["grounding_rate"] == 1.0


@pytest.mark.parametrize("cand", list_candidates(), ids=lambda c: c["name"])
def test_every_scenario_gets_its_expected_verdict(cand):
    assert cand["expect"], f"{cand['name']} needs an _expect field"
    base = load_default()
    assert bt.compare(base, base.merged(cand["overrides"]))["verdict"] == cand["expect"]


def test_identical_config_passes_every_gate():
    base = load_default()
    res = bt.compare(base, base)
    assert res["verdict"] == "PASS" and all(g["ok"] for g in res["gates"])


# --------------------------------------------------------------------------- #
# Control-plane API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api.control_plane as cp
    import api.main as m
    monkeypatch.setenv("FINSIGHT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(cp, "CONFIG_UI", True)
    monkeypatch.setattr(cp, "ADMIN_TOKEN", "")
    m.State.backtests = {}
    with TestClient(m.app) as c:
        yield c, m


def test_api_lifecycle_gates_apply_and_rollback(client):
    c, _ = client
    assert c.get("/api/config").json()["version"] == 1

    # No backtest, no apply.
    assert c.post("/api/config/apply", json={"scenario": "anomaly-intent-boost"}).status_code == 409

    r = c.post("/api/config/backtest", json={"scenario": "anomaly-intent-boost"}).json()
    assert r["verdict"] == "PASS" and r["impact"]["golden_fixed"] == ["cost-01"]
    r = c.post("/api/config/apply", json={"scenario": "anomaly-intent-boost", "note": "fix"})
    assert r.status_code == 200 and r.json()["version"] == 2
    assert c.get("/api/health").json()["flags"]["anomaly_intent_boost"] is True

    # FAIL is refused even after a backtest.
    assert c.post("/api/config/backtest", json={"scenario": "citation-verification-off"}).json()["verdict"] == "FAIL"
    r = c.post("/api/config/apply", json={"scenario": "citation-verification-off"})
    assert r.status_code == 409 and "FAILED" in r.json()["detail"]

    # WARN needs an acknowledgement, and the engines pick the change up.
    body = {"config": {"anomaly_z_threshold": 3.0}}
    assert c.post("/api/config/backtest", json=body).json()["verdict"] == "WARN"
    assert c.post("/api/config/apply", json=body).status_code == 409
    assert c.post("/api/config/apply", json={**body, "acknowledge_warning": True}).status_code == 200
    assert c.get("/api/overview").json()["anomalies_detected"] == 140

    # Rollback is a new version and restores the engines.
    r = c.post("/api/config/rollback", json={"version": 1}).json()
    assert r["version"] == 4 and r["rolled_back_to"] == 1
    assert c.get("/api/overview").json()["anomalies_detected"] == 51
    hist = c.get("/api/config/history").json()["rows"]
    assert [h["verdict"] for h in hist] == ["ROLLBACK", "WARN", "PASS", "BASELINE"]


def test_api_backtest_is_tied_to_the_active_version(client):
    c, _ = client
    c.post("/api/config/backtest", json={"config": {"anomaly_z_threshold": 3.0}})
    c.post("/api/config/backtest", json={"scenario": "anomaly-intent-boost"})
    assert c.post("/api/config/apply", json={"scenario": "anomaly-intent-boost"}).status_code == 200
    # The z=3 backtest was against v1; v2 is now active, so it must be re-run.
    r = c.post("/api/config/apply", json={"config": {"anomaly_z_threshold": 3.0}, "acknowledge_warning": True})
    assert r.status_code == 409 and "current active" in r.json()["detail"]


def test_api_rejects_invalid_and_unknown(client):
    c, _ = client
    assert c.post("/api/config/backtest", json={"config": {"anomaly_z_threshold": 99}}).status_code == 422
    assert c.post("/api/config/backtest", json={"scenario": "nope"}).status_code == 404
    assert c.post("/api/config/rollback", json={"version": 42}).status_code == 404


def test_api_control_plane_can_be_switched_off(client, monkeypatch):
    import api.control_plane as cp
    c, _ = client
    monkeypatch.setattr(cp, "CONFIG_UI", False)
    assert c.get("/api/config").json() == {"ui_enabled": False}
    assert c.get("/config").status_code == 404
    assert c.post("/api/config/backtest", json={"scenario": "anomaly-intent-boost"}).status_code == 404
    # The cockpit itself is unaffected.
    assert c.get("/api/overview").status_code == 200


def test_api_admin_token_guards_writes(client, monkeypatch):
    import api.control_plane as cp
    c, _ = client
    monkeypatch.setattr(cp, "ADMIN_TOKEN", "s3cret")
    body = {"scenario": "anomaly-intent-boost"}
    assert c.post("/api/config/backtest", json=body).status_code == 401
    assert c.post("/api/config/backtest", json=body, headers={"X-Admin-Token": "s3cret"}).status_code == 200
    assert c.get("/api/config").status_code == 200      # reads stay open


def test_history_file_is_valid_jsonl(client, tmp_path):
    c, _ = client
    c.post("/api/config/backtest", json={"scenario": "anomaly-intent-boost"})
    c.post("/api/config/apply", json={"scenario": "anomaly-intent-boost"})
    lines = (tmp_path / "history.jsonl").read_text().splitlines()
    assert [json.loads(x)["version"] for x in lines] == [1, 2]
