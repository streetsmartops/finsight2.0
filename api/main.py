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

Layout: this file is the cockpit; ``api/state.py`` holds the data and the
active config; ``api/control_plane.py`` holds the /config routes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Make the packages importable whether run from repo root or elsewhere.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from finsight import annualized_spend, forecast_cost   # noqa: E402
from api import control_plane                          # noqa: E402
from api.state import State, bootstrap, capacity_forecast, current_config, detector  # noqa: E402

app = FastAPI(title="FinSight Executive Cockpit", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.on_event("startup")
def _startup() -> None:
    bootstrap()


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
        "config_fingerprint": current_config().fingerprint() if State.config else None,
        "flags": dict(current_config().flags) if State.config else {},
        "config_ui": control_plane.CONFIG_UI,
    }


@app.get("/api/overview")
def overview() -> dict:
    cost = State.cost
    ann = annualized_spend(cost)
    latest = float(cost.groupby("date")["cost_usd"].sum().iloc[-1])

    anomalies = detector().detect(cost)
    n_anom = int(len(anomalies))
    excess = float(anomalies["excess_usd"].sum()) if n_anom else 0.0

    # Count capacity statuses
    statuses = {"CRITICAL": 0, "WARNING": 0, "WATCH": 0, "HEALTHY": 0}
    for prod in sorted(cost["product"].unique()):
        for region in sorted(cost["region"].unique()):
            fc = capacity_forecast(prod, region)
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
            fc = capacity_forecast(prod, region)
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
    return {"rows": rows, "threshold_pct": current_config().capacity_threshold_pct,
            "horizon_days": current_config().forecast_horizon_days}


@app.get("/api/anomalies")
def anomalies() -> dict:
    an = detector().detect(State.cost)
    return {"rows": an.head(15).to_dict(orient="records")}


@app.get("/api/forecast/cost")
def forecast_cost_endpoint() -> dict:
    fc = forecast_cost(State.cost, horizon=current_config().forecast_horizon_days)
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


app.include_router(control_plane.router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
