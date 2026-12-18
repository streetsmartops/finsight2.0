"""Config control plane: candidate -> backtest -> gate -> apply -> rollback.

Feature-flagged by FINSIGHT_CONFIG_UI: on for local demos, off on the public
deployments (Hugging Face Space, Render and Fly set FINSIGHT_CONFIG_UI=0).
When FINSIGHT_ADMIN_TOKEN is set, every write needs it in X-Admin-Token.
See docs/CONFIG_MANAGEMENT.md.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from finsight import config_backtest as bt
from finsight.engine_config import SCHEMA, ConfigError, FinSightConfig, diff, list_candidates

from api.state import State, activate, current_config


def _env_on(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off", "")


CONFIG_UI = _env_on("FINSIGHT_CONFIG_UI")
ADMIN_TOKEN = os.environ.get("FINSIGHT_ADMIN_TOKEN", "")
STATIC_DIR = Path(__file__).resolve().parent / "static"

router = APIRouter()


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
        return current_config().merged(overrides), label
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


@router.get("/config")
def config_page() -> FileResponse:
    if not CONFIG_UI:
        raise HTTPException(404, "Not found")
    return FileResponse(str(STATIC_DIR / "config.html"))


@router.get("/api/config")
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


@router.get("/api/config/history")
def config_history(request: Request) -> dict:
    _guard(request)
    rows = []
    for e in reversed(State.store.history()):
        rows.append({k: e.get(k) for k in ("version", "at", "fingerprint", "author", "note",
                                             "verdict", "rollback_of")} | {
            "changes": e.get("changes", []),
        })
    return {"active_version": State.version, "rows": rows}


@router.get("/api/config/candidates")
def config_candidates(request: Request) -> dict:
    _guard(request)
    return {"rows": [{k: c[k] for k in ("name", "description", "expect")} |
                     {"changes": diff(current_config(), current_config().merged(c["overrides"]))}
                     for c in list_candidates()]}


@router.post("/api/config/backtest")
def config_backtest(req: CandidateRequest, request: Request) -> dict:
    _guard(request, write=True)
    cand, label = _candidate(req)
    result = bt.compare(current_config(), cand)
    result["label"] = label
    State.backtests[cand.fingerprint()] = result
    return _slim(result)


@router.post("/api/config/apply")
def config_apply(req: ApplyRequest, request: Request) -> dict:
    _guard(request, write=True)
    cand, label = _candidate(req)
    fp = cand.fingerprint()
    if fp == current_config().fingerprint():
        raise HTTPException(409, "That config is already active.")
    res = State.backtests.get(fp)
    if not res or res["active_fingerprint"] != current_config().fingerprint():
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
    activate(cand, entry["version"])
    return {"version": entry["version"], "fingerprint": entry["fingerprint"], "verdict": res["verdict"],
            "changes": entry["changes"]}


@router.post("/api/config/rollback")
def config_rollback(req: RollbackRequest, request: Request) -> dict:
    _guard(request, write=True)
    try:
        target = State.store.version(req.version)
    except KeyError:
        raise HTTPException(404, f"No version {req.version}.")
    cfg = FinSightConfig.from_dict(target["config"])
    if cfg.fingerprint() == current_config().fingerprint():
        raise HTTPException(409, f"Version {req.version} is already what is running.")
    entry = State.store.apply(cfg, author=req.author, note=req.note or f"rollback to v{req.version}",
                              verdict="ROLLBACK", rollback_of=req.version)
    activate(cfg, entry["version"])
    return {"version": entry["version"], "fingerprint": entry["fingerprint"], "rolled_back_to": req.version,
            "changes": entry["changes"]}
