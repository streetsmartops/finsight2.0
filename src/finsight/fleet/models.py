"""Shared data types."""
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


@dataclass(frozen=True)
class Resource:
    resource_id: str
    name: str
    service: str = "untagged"
    team: str = ""
    environment: str = ""
    account_id: str = ""
    region: str = ""
    role: str = "app"  # "app" or "db"


@dataclass(frozen=True)
class Observation:
    """One server on one day: cost from the cost app, usage from the capacity app."""
    day: date
    instance_type: str
    cost_usd: Optional[float] = None
    cpu_avg: Optional[float] = None     # percent
    cpu_peak: Optional[float] = None    # percent
    mem_peak: Optional[float] = None    # percent used
    ple_min: Optional[float] = None     # seconds, SQL Server page life expectancy
    active_users: Optional[float] = None


@dataclass
class Decision:
    action: Literal["add", "reduce", "keep"]
    to_type: str
    reason: str
    evidence: Dict[str, Any] = field(default_factory=dict)


class Policy(BaseModel):
    """Rules for sizing decisions, edited on the Settings page."""
    model_config = ConfigDict(extra="forbid")

    lookback_days: int = Field(35, ge=14, le=120)
    horizon_days: int = Field(30, ge=0, le=120)
    cadence_days: int = Field(7, ge=1, le=30)
    lead_days: int = Field(2, ge=1, le=30)
    cooldown_days: int = Field(28, ge=0, le=180)
    min_data_days: int = Field(21, ge=7, le=120)
    cpu_target_pct: float = Field(70, ge=20, le=95)
    cpu_limit_pct: float = Field(90, ge=30, le=100)
    mem_target_pct: float = Field(80, ge=20, le=95)
    mem_limit_pct: float = Field(95, ge=30, le=100)
    ple_safe_seconds: float = Field(500, ge=0)
    ple_limit_seconds: float = Field(300, ge=0)
    min_saving_pct: float = Field(10, ge=0, le=90)
    commitment_daily_usd: float = Field(0, ge=0)

    @model_validator(mode="after")
    def check_order(self) -> "Policy":
        if self.cpu_target_pct >= self.cpu_limit_pct:
            raise ValueError("The CPU target must be below the CPU limit")
        if self.mem_target_pct >= self.mem_limit_pct:
            raise ValueError("The memory target must be below the memory limit")
        if self.ple_limit_seconds > self.ple_safe_seconds:
            raise ValueError("The page life expectancy limit cannot be above the safe level")
        if self.min_data_days > self.lookback_days:
            raise ValueError("Days of data needed cannot be more than the days to look back")
        return self
