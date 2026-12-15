"""
FinSight :: Config — typed, validated, versioned runtime configuration
======================================================================

Every tunable that changes what an executive sees lives here: engine
parameters, retrieval knobs and feature flags. Configuration is managed like
code, not like a settings page:

    candidate  ->  backtest  ->  gate  ->  apply (new version)  ->  rollback

* ``FinSightConfig``  — the typed model. Defaults reproduce the original
  behaviour exactly, so an empty override changes nothing.
* ``SCHEMA``          — one source of truth for bounds, steps and help text.
  The API validates against it and the control-plane UI renders from it.
* ``ConfigStore``     — the active version plus an append-only history
  (JSONL) on disk. A rollback is just a new version, so the audit trail
  never loses an entry.

The store lives in ``FINSIGHT_CONFIG_DIR`` (default ``<repo>/var/config``),
which is git-ignored runtime state. The committed baseline is
``config/finsight.default.json``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = ROOT / "config" / "finsight.default.json"
CANDIDATES_DIR = ROOT / "config" / "candidates"


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

DEFAULT_FLAGS: dict[str, bool] = {
    "llm_composer": True,           # use Claude when ANTHROPIC_API_KEY is set
    "citation_verification": True,  # reject LLM answers citing facts not shown
    "risk_status_boost": True,      # rank CRITICAL/WARNING first on risk questions
    "anomaly_intent_boost": False,  # experimental: rank anomalies first on "spike" questions
    "action_cues": True,            # append a recommended action to template answers
}


@dataclass
class FinSightConfig:
    # Capacity-Mngt-App
    capacity_threshold_pct: float = 80.0
    forecast_horizon_days: int = 45
    warning_window_days: int = 30
    # Cost-Mngt-App
    anomaly_window_days: int = 21
    anomaly_z_threshold: float = 4.0
    # Retrieval
    retrieval_min_score: float = 0.04
    retrieval_top_k: int = 6
    dimension_boost: float = 0.15
    anomaly_intent_weight: float = 0.25
    # Feature flags
    flags: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_FLAGS))

    # -- helpers ----------------------------------------------------------- #
    def flag(self, name: str) -> bool:
        return bool(self.flags.get(name, DEFAULT_FLAGS.get(name, False)))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def fingerprint(self) -> str:
        """Stable short hash; the backtest-to-apply handshake uses it."""
        blob = json.dumps(self.to_dict(), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:12]

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]] = None) -> "FinSightConfig":
        """Build from a (possibly partial) dict and validate it. Unknown keys fail loudly."""
        data = copy.deepcopy(data or {})
        data = {k: v for k, v in data.items() if not k.startswith("_")}   # _meta keys
        flags = dict(DEFAULT_FLAGS)
        flags.update(data.pop("flags", {}) or {})
        unknown = set(data) - set(SCHEMA["params"])
        if unknown:
            raise ConfigError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        bad_flags = set(flags) - set(SCHEMA["flags"])
        if bad_flags:
            raise ConfigError(f"unknown flag(s): {', '.join(sorted(bad_flags))}")
        cfg = cls(**data, flags=flags)
        validate(cfg)
        return cfg

    def merged(self, overrides: dict[str, Any]) -> "FinSightConfig":
        base = self.to_dict()
        overrides = copy.deepcopy(overrides or {})
        flags = {**base.pop("flags"), **(overrides.pop("flags", {}) or {})}
        base.update({k: v for k, v in overrides.items() if not k.startswith("_")})
        base["flags"] = flags
        return FinSightConfig.from_dict(base)


class ConfigError(ValueError):
    """A configuration failed validation."""


# --------------------------------------------------------------------------- #
# Schema: bounds, steps and help text (drives validation and the UI)
# --------------------------------------------------------------------------- #

SCHEMA: dict[str, Any] = {
    "params": {
        "capacity_threshold_pct": {"group": "Capacity-Mngt-App", "type": "float", "min": 50, "max": 95, "step": 1,
                                   "label": "Headroom threshold (%)", "help": "Utilization at which a stream is over its capacity headroom."},
        "forecast_horizon_days":  {"group": "Capacity-Mngt-App", "type": "int", "min": 14, "max": 90, "step": 1,
                                   "label": "Forecast horizon (days)", "help": "How far ahead breaches are projected."},
        "warning_window_days":    {"group": "Capacity-Mngt-App", "type": "int", "min": 7, "max": 60, "step": 1,
                                   "label": "WARNING window (days)", "help": "A projected breach inside this window is WARNING; later is WATCH."},
        "anomaly_window_days":    {"group": "Cost-Mngt-App", "type": "int", "min": 14, "max": 60, "step": 1,
                                   "label": "Baseline window (days)", "help": "Trailing days used for the median/MAD baseline."},
        "anomaly_z_threshold":    {"group": "Cost-Mngt-App", "type": "float", "min": 2.0, "max": 10.0, "step": 0.5,
                                   "label": "Anomaly robust-z threshold", "help": "Lower flags more spend spikes (more noise); higher misses incidents."},
        "retrieval_min_score":    {"group": "Retrieval", "type": "float", "min": 0.0, "max": 0.3, "step": 0.01,
                                   "label": "Relevance floor", "help": "Below this TF-IDF similarity a question is declined as off-domain."},
        "retrieval_top_k":        {"group": "Retrieval", "type": "int", "min": 1, "max": 12, "step": 1,
                                   "label": "Evidence cards (top-k)", "help": "Most fact cards shown to the composer."},
        "dimension_boost":        {"group": "Retrieval", "type": "float", "min": 0.0, "max": 0.5, "step": 0.05,
                                   "label": "Named-dimension boost", "help": "Score added per product/region/service named in the question."},
        "anomaly_intent_weight":  {"group": "Retrieval", "type": "float", "min": 0.0, "max": 0.6, "step": 0.05,
                                   "label": "Anomaly-intent boost", "help": "Score added to anomaly cards on 'spike/jump/why' questions (needs the flag)."},
    },
    "flags": {
        "llm_composer":          {"label": "LLM composer", "help": "Let Claude phrase answers when an API key is set. Off = deterministic template only.", "risk": "low"},
        "citation_verification": {"label": "Citation verification", "help": "Reject LLM answers that cite facts they were not shown. Guardrail: backtest fails if off.", "risk": "guardrail"},
        "risk_status_boost":     {"label": "Risk-status boost", "help": "On risk questions, rank CRITICAL / WARNING / WATCH facts first.", "risk": "medium"},
        "anomaly_intent_boost":  {"label": "Anomaly-intent boost", "help": "Experimental. On 'why did spend spike' questions, rank cost anomalies above estate totals.", "risk": "experimental"},
        "action_cues":           {"label": "Action cues", "help": "Append a recommended next action to template answers.", "risk": "low"},
    },
}


def validate(cfg: FinSightConfig) -> None:
    errors = []
    for name, spec in SCHEMA["params"].items():
        val = getattr(cfg, name)
        if spec["type"] == "int":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or int(val) != val:
                errors.append(f"{name} must be an integer")
                continue
            setattr(cfg, name, int(val))
        elif isinstance(val, bool) or not isinstance(val, (int, float)):
            errors.append(f"{name} must be a number")
            continue
        if not spec["min"] <= val <= spec["max"]:
            errors.append(f"{name}={val} is outside [{spec['min']}, {spec['max']}]")
    for name, val in cfg.flags.items():
        if not isinstance(val, bool):
            errors.append(f"flag {name} must be true or false")
    if cfg.warning_window_days > cfg.forecast_horizon_days:
        errors.append("warning_window_days cannot exceed forecast_horizon_days")
    if errors:
        raise ConfigError("; ".join(errors))


def load_default() -> FinSightConfig:
    if DEFAULT_FILE.exists():
        return FinSightConfig.from_dict(json.loads(DEFAULT_FILE.read_text()))
    return FinSightConfig()


def list_candidates() -> list[dict[str, Any]]:
    """Named scenario files under config/candidates/ (overrides + _meta)."""
    out = []
    for p in sorted(CANDIDATES_DIR.glob("*.json")):
        data = json.loads(p.read_text())
        out.append({"name": p.stem, "description": data.get("_description", ""),
                    "expect": data.get("_expect"), "overrides": data})
    return out


# --------------------------------------------------------------------------- #
# Store: active version + append-only history
# --------------------------------------------------------------------------- #

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ConfigStore:
    """Versioned config on disk. Thread-safety is out of scope (single-process demo)."""

    def __init__(self, directory: Optional[Path] = None):
        self.dir = Path(directory or os.environ.get("FINSIGHT_CONFIG_DIR") or ROOT / "var" / "config")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.history_file = self.dir / "history.jsonl"
        if not self.history_file.exists() or not self.history_file.read_text().strip():
            self._append(load_default(), author="system", note="baseline from config/finsight.default.json",
                         verdict="BASELINE", backtest=None)

    # -- reads ------------------------------------------------------------- #
    def history(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.history_file.read_text().splitlines() if line.strip()]

    def active_entry(self) -> dict[str, Any]:
        return self.history()[-1]

    def active(self) -> FinSightConfig:
        return FinSightConfig.from_dict(self.active_entry()["config"])

    def version(self, n: int) -> dict[str, Any]:
        for e in self.history():
            if e["version"] == n:
                return e
        raise KeyError(n)

    # -- writes ------------------------------------------------------------ #
    def apply(self, cfg: FinSightConfig, *, author: str, note: str, verdict: str,
              backtest: Optional[dict[str, Any]] = None, rollback_of: Optional[int] = None) -> dict[str, Any]:
        validate(cfg)
        return self._append(cfg, author=author, note=note, verdict=verdict,
                            backtest=backtest, rollback_of=rollback_of, changes=diff(self.active(), cfg))

    def _append(self, cfg: FinSightConfig, **meta) -> dict[str, Any]:
        prev = self.history() if self.history_file.exists() else []
        entry = {
            "version": (prev[-1]["version"] + 1) if prev else 1,
            "at": _now(),
            "fingerprint": cfg.fingerprint(),
            "config": cfg.to_dict(),
            **meta,
        }
        with self.history_file.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry


def diff(a: FinSightConfig, b: FinSightConfig) -> list[dict[str, Any]]:
    """Field-level changes from a to b, flags included."""
    out = []
    da, db = a.to_dict(), b.to_dict()
    for k in SCHEMA["params"]:
        if da[k] != db[k]:
            out.append({"key": k, "from": da[k], "to": db[k]})
    for k in SCHEMA["flags"]:
        if da["flags"].get(k) != db["flags"].get(k):
            out.append({"key": f"flags.{k}", "from": da["flags"].get(k), "to": db["flags"].get(k)})
    return out
