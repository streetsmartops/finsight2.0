"""The cockpit's data and active config, shared by the cockpit and the control plane.

The estate is generated once at startup. The config can change at runtime
(the control plane applies or rolls back a version), so the engines read it
through ``current_config()`` on every request rather than capturing it.
"""
from __future__ import annotations

from finsight import CostMngtApp, FinSightRAG, forecast_capacity, generate
from finsight.engine_config import ConfigStore, FinSightConfig


class State:
    cost = None
    util = None
    cards = None
    rag = None
    store: ConfigStore = None
    config: FinSightConfig = None
    version: int = 0
    backtests: dict = {}     # candidate fingerprint -> last backtest result


def activate(cfg: FinSightConfig, version: int) -> None:
    """Rebuild the knowledge base + RAG under a config. Engines read State.config."""
    State.config, State.version = cfg, version
    State.rag = FinSightRAG(State.cost, State.util, config=cfg)
    State.cards = State.rag.cards


def bootstrap() -> None:
    """Generate the estate and load the active config. Runs once at startup."""
    State.cost, State.util = generate()
    State.store = ConfigStore()
    entry = State.store.active_entry()
    activate(State.store.active(), entry["version"])


def current_config() -> FinSightConfig:
    return State.config


def capacity_forecast(prod: str, region: str):
    c = current_config()
    return forecast_capacity(State.util, prod, region, horizon=c.forecast_horizon_days,
                             threshold_pct=c.capacity_threshold_pct, warning_days=c.warning_window_days)


def detector() -> CostMngtApp:
    c = current_config()
    return CostMngtApp(window=c.anomaly_window_days, z_threshold=c.anomaly_z_threshold)
