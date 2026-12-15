"""
FinSight :: API — Executive Cockpit (FastAPI)
=============================================

API-first surface for the FinSight intelligence layer. Exposes the RAG
assistant and the underlying engine outputs as JSON endpoints, plus a single
static HTML cockpit that consumes them.

Run:
    uvicorn api.main:app --reload --port 8000
    open http://localhost:8000

Endpoints
---------
    GET  /                      -> the HTML cockpit (static)
    GET  /api/health           -> liveness + whether an LLM key is configured
    GET  /api/overview         -> estate KPIs for the dashboard cards
    GET  /api/capacity         -> per-product/region capacity status table
    GET  /api/anomalies        -> detected cost anomalies (CostMngtApp)
    GET  /api/forecast/cost    -> estate daily-spend forecast (CapacityMngtApp)
    POST /api/ask              -> { question } -> grounded RAG answer + evidence

    Control plane (feature-flagged by FINSIGHT_CONFIG_UI, see docs/CONFIG_MANAGEMENT.md)
    GET  /config               -> the control-plane UI
    GET  /api/config           -> active config, version, schema, flags
    GET  /api/config/history   -> append-only version history
    GET  /api/config/candidates-> named scenarios from config/candidates/
    POST /api/config/backtest  -> candidate vs active, gates + verdict
    POST /api/config/apply     -> apply a backtested candidate (FAIL is refused)
    POST /api/config/rollback  -> re-apply an earlier version

The data + engines are built once at startup and cached in app state, so the
cockpit is responsive. Everything is deterministic given the seed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Make the package importable whether run from repo root or elsewhere.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from finsight import (                       # noqa: E402
    generate,
    annualized_spend,
    forecast_cost,
    forecast_capacity,
    CostMngtApp,
    FinSightRAG,
)
from finsight import backtest as bt         # noqa: E402
from finsight.config import (               # noqa: E402
    SCHEMA,
    ConfigError,
    ConfigStore,
    FinSightConfig,
    diff,
    list_candidates,
)

app = FastAPI(title="FinSight Executive Cockpit", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --------------------------------------------------------------------------- #
# Build data + engines once at startup
# --------------------------------------------------------------------------- #

class State:
    cost = None
    util = None
    cards = None
    rag = None
    store: ConfigStore = None
    config: FinSightConfig = None
    version: int = 0
    backtests: dict = {}     # candidate fingerprint -> last backtest result


def _env_on(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off", "")


# The control plane is on for local demos and off on the public deployments
# (Hugging Face Space, Render, Fly set FINSIGHT_CONFIG_UI=0).
CONFIG_UI = _env_on("FINSIGHT_CONFIG_UI")
ADMIN_TOKEN = os.environ.get("FINSIGHT_ADMIN_TOKEN", "")


def _activate(cfg: FinSightConfig, version: int) -> None:
    """Rebuild the knowledge base + RAG under a config. Engines read State.config."""
    State.config, State.version = cfg, version
    State.rag = FinSightRAG(State.cost, State.util, config=cfg)
    State.cards = State.rag.cards


@app.on_event("startup")
def _bootstrap() -> None:
    State.cost, State.util = generate()
    State.store = ConfigStore()
    entry = State.store.active_entry()
    _activate(State.store.active(), entry["version"])


def _cfg() -> FinSightConfig:
    return State.config


def _forecast(prod: str, region: str):
    c = _cfg()
    return forecast_capacity(State.util, prod, region, horizon=c.forecast_horizon_days,
                             threshold_pct=c.capacity_threshold_pct, warning_days=c.warning_window_days)


def _detector() -> CostMngtApp:
    c = _cfg()
    return CostMngtApp(window=c.anomaly_window_days, z_threshold=c.anomaly_z_threshold)


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #

class AskRequest(BaseModel):
    question: str = Field(..., max_length=500)


# Optional per-client limit for public deployments (e.g. a Hugging Face Space
# with an LLM key): FINSIGHT_ASK_PER_MIN=20. Unset or 0 disables it.
ASK_PER_MIN = int(os.environ.get("FINSIGHT_ASK_PER_MIN", "0") or 0)
_ask_log: dict[str, deque] = defaultdict(deque)


def _rate_limit(request: Request) -> None:
    if ASK_PER_MIN <= 0:
        return
    fwd = request.headers.get("x-forwarded-for", "")
    client = fwd.split(",")[0].strip() or (request.client.host if request.client else "?")
    now, log = time.monotonic(), _ask_log[client]
    while log and now - log[0] > 60:
        log.popleft()
    if len(log) >= ASK_PER_MIN:
        raise HTTPException(429, f"Limit is {ASK_PER_MIN} questions per minute. Try again shortly.")
    log.append(now)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "facts_indexed": len(State.cards or []),
        "config_version": State.version,
        "config_fingerprint": _cfg().fingerprint() if State.config else None,
        "flags": dict(_cfg().flags) if State.config else {},
        "config_ui": CONFIG_UI,
    }


@app.get("/api/overview")
def overview() -> dict:
    cost = State.cost
    ann = annualized_spend(cost)
    latest = float(cost.groupby("date")["cost_usd"].sum().iloc[-1])

    anomalies = _detector().detect(cost)
    n_anom = int(len(anomalies))
    excess = float(anomalies["excess_usd"].sum()) if n_anom else 0.0

    # Count capacity statuses
    statuses = {"CRITICAL": 0, "WARNING": 0, "WATCH": 0, "HEALTHY": 0}
    for prod in sorted(cost["product"].unique()):
        for region in sorted(cost["region"].unique()):
            fc = _forecast(prod, region)
            statuses[fc.status] = statuses.get(fc.status, 0) + 1

    return {
        "annualized_spend_usd": round(ann, 0),
        "latest_daily_usd": round(latest, 0),
        "deployments": 167,
        "team_size": 51,
        "anomalies_detected": n_anom,
        "anomaly_excess_usd": round(excess, 0),
        "capacity_statuses": statuses,
    }


@app.get("/api/capacity")
def capacity() -> dict:
    rows = []
    for prod in sorted(State.cost["product"].unique()):
        for region in sorted(State.cost["region"].unique()):
            fc = _forecast(prod, region)
            rows.append({
                "product": prod,
                "region": region,
                "current_util_pct": round(fc.current_value, 1),
                "status": fc.status,
                "breach_date": str(fc.breach_date.date()) if fc.breach_date is not None else None,
                "breach_in_days": fc.breach_in_days,
            })
    # Sort worst-first
    rank = {"CRITICAL": 0, "WARNING": 1, "WATCH": 2, "HEALTHY": 3}
    rows.sort(key=lambda r: (rank.get(r["status"], 9), -r["current_util_pct"]))
    return {"rows": rows, "threshold_pct": _cfg().capacity_threshold_pct,
            "horizon_days": _cfg().forecast_horizon_days}


@app.get("/api/anomalies")
def anomalies() -> dict:
    an = _detector().detect(State.cost)
    return {"rows": an.head(15).to_dict(orient="records")}


@app.get("/api/forecast/cost")
def forecast_cost_endpoint() -> dict:
    fc = forecast_cost(State.cost, horizon=_cfg().forecast_horizon_days)
    hist = fc.history.copy()
    hist["date"] = hist["date"].dt.strftime("%Y-%m-%d")
    fut = fc.forecast.copy()
    fut["date"] = fut["date"].dt.strftime("%Y-%m-%d")
    return {
        "history": hist.tail(60).to_dict(orient="records"),
        "forecast": fut.to_dict(orient="records"),
        "mape_pct": round(fc.in_sample_mape * 100, 1),
    }


@app.post("/api/ask")
def ask(req: AskRequest, request: Request) -> dict:
    _rate_limit(request)
    ans = State.rag.ask(req.question)
    return ans.to_dict()


# --------------------------------------------------------------------------- #
# Control plane: candidate -> backtest -> gate -> apply -> rollback
# --------------------------------------------------------------------------- #

class CandidateRequest(BaseModel):
    scenario: Optional[str] = Field(None, description="name of a file in config/candidates/")
    config: Optional[dict[str, Any]] = Field(None, description="params and/or flags, merged onto the active config")


class ApplyRequest(CandidateRequest):
    note: str = Field("", max_length=300)
    author: str = Field("operator", max_length=60)
    acknowledge_warning: bool = False


class RollbackRequest(BaseModel):
    version: int
    note: str = Field("", max_length=300)
    author: str = Field("operator", max_length=60)


def _guard(request: Request, write: bool = False) -> None:
    if not CONFIG_UI:
        raise HTTPException(404, "The config control plane is disabled (FINSIGHT_CONFIG_UI=0).")
    if write and ADMIN_TOKEN and request.headers.get("x-admin-token") != ADMIN_TOKEN:
        raise HTTPException(401, "This control plane needs the X-Admin-Token header.")


def _candidate(req: CandidateRequest) -> tuple[FinSightConfig, str]:
    overrides: dict[str, Any] = {}
    label = "custom"
    if req.scenario:
        match = [c for c in list_candidates() if c["name"] == req.scenario]
        if not match:
            raise HTTPException(404, f"No scenario named {req.scenario!r}.")
        overrides = dict(match[0]["overrides"])
        label = req.scenario
    if req.config:
        cfg_over = dict(req.config)
        flags = {**overrides.get("flags", {}), **cfg_over.pop("flags", {})}
        overrides = {**overrides, **cfg_over, "flags": flags}
    try:
        return _cfg().merged(overrides), label
    except ConfigError as e:
        raise HTTPException(422, str(e))


def _slim(result: dict) -> dict:
    """Drop bulky per-stream detail from a backtest before returning it."""
    out = {k: v for k, v in result.items() if k not in ("active", "candidate")}
    for side in ("active", "candidate"):
        r = result[side]
        out[side] = {
            "fingerprint": r["fingerprint"],
            "capacity": {k: v for k, v in r["capacity"].items() if k != "streams"},
            "anomalies": r["anomalies"],
            "rag": r["rag"],
            "guardrail": r["guardrail"],
        }
    return out


@app.get("/config")
def config_page() -> FileResponse:
    if not CONFIG_UI:
        raise HTTPException(404, "Not found")
    return FileResponse(str(STATIC_DIR / "config.html"))


@app.get("/api/config")
def get_config(request: Request) -> dict:
    if not CONFIG_UI:
        return {"ui_enabled": False}
    entry = State.store.active_entry()
    return {
        "ui_enabled": True,
        "write_requires_token": bool(ADMIN_TOKEN),
        "version": entry["version"],
        "fingerprint": entry["fingerprint"],
        "applied_at": entry["at"],
        "config": entry["config"],
        "schema": SCHEMA,
    }


@app.get("/api/config/history")
def config_history(request: Request) -> dict:
    _guard(request)
    rows = []
    for e in reversed(State.store.history()):
        rows.append({k: e.get(k) for k in ("version", "at", "fingerprint", "author", "note",
                                             "verdict", "rollback_of")} | {
            "changes": e.get("changes", []),
        })
    return {"active_version": State.version, "rows": rows}


@app.get("/api/config/candidates")
def config_candidates(request: Request) -> dict:
    _guard(request)
    return {"rows": [{k: c[k] for k in ("name", "description", "expect")} |
                     {"changes": diff(_cfg(), _cfg().merged(c["overrides"]))}
                     for c in list_candidates()]}


@app.post("/api/config/backtest")
def config_backtest(req: CandidateRequest, request: Request) -> dict:
    _guard(request, write=True)
    cand, label = _candidate(req)
    result = bt.compare(_cfg(), cand)
    result["label"] = label
    State.backtests[cand.fingerprint()] = result
    return _slim(result)


@app.post("/api/config/apply")
def config_apply(req: ApplyRequest, request: Request) -> dict:
    _guard(request, write=True)
    cand, label = _candidate(req)
    fp = cand.fingerprint()
    if fp == _cfg().fingerprint():
        raise HTTPException(409, "That config is already active.")
    res = State.backtests.get(fp)
    if not res or res["active_fingerprint"] != _cfg().fingerprint():
        raise HTTPException(409, "Backtest this candidate against the current active config before applying it.")
    if res["verdict"] == "FAIL":
        blocked = [g["name"] for g in res["gates"] if not g["ok"] and g["severity"] == "blocking"]
        raise HTTPException(409, "Backtest FAILED, so the change is blocked: " + "; ".join(blocked))
    if res["verdict"] == "WARN" and not req.acknowledge_warning:
        raise HTTPException(409, "Backtest returned WARN. Re-send with acknowledge_warning=true to apply anyway.")
    entry = State.store.apply(
        cand, author=req.author, note=req.note or f"apply {label}", verdict=res["verdict"],
        backtest={"verdict": res["verdict"], "against_version": State.version,
                  "eval_pass": res["impact"]["eval_pass"]["candidate"]},
    )
    _activate(cand, entry["version"])
    return {"version": entry["version"], "fingerprint": entry["fingerprint"], "verdict": res["verdict"],
            "changes": entry["changes"]}


@app.post("/api/config/rollback")
def config_rollback(req: RollbackRequest, request: Request) -> dict:
    _guard(request, write=True)
    try:
        target = State.store.version(req.version)
    except KeyError:
        raise HTTPException(404, f"No version {req.version}.")
    cfg = FinSightConfig.from_dict(target["config"])
    if cfg.fingerprint() == _cfg().fingerprint():
        raise HTTPException(409, f"Version {req.version} is already what is running.")
    entry = State.store.apply(cfg, author=req.author, note=req.note or f"rollback to v{req.version}",
                              verdict="ROLLBACK", rollback_of=req.version)
    _activate(cfg, entry["version"])
    return {"version": entry["version"], "fingerprint": entry["fingerprint"], "rolled_back_to": req.version,
            "changes": entry["changes"]}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
