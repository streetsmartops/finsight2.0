"""Deployment configuration, read from environment variables or .env in the repository root."""
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from finsight.rag import DEFAULT_MODEL

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parents[2]


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    app_mode: Literal["demo", "live"] = "demo"
    database_path: Path = ROOT / "var" / "finsight.db"
    catalog_path: Path = PACKAGE_DIR / "data" / "instance_catalog.csv"
    static_dir: Path = ROOT / "frontend" / "dist"

    # Every /api request needs this token when it is set. Required in live mode.
    api_token: Optional[str] = None

    # Cost management app
    cost_api_url: Optional[str] = None
    cost_api_token: Optional[str] = None
    cost_service_id: str = "AmazonEC2"
    cost_sync_days: int = 3

    # Capacity management app
    capacity_api_url: Optional[str] = None
    capacity_session_cookie: Optional[str] = None

    http_timeout_seconds: float = 60.0

    # Optional. With a key, Claude words the answers on the Ask page, and the facts are sent to Anthropic.
    anthropic_api_key: Optional[str] = None
    finsight_model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def check_live(self) -> "Config":
        if self.app_mode == "live" and len(self.api_token or "") < 20:
            raise ValueError("Live mode needs API_TOKEN, at least 20 characters long")
        if self.cost_api_url and not self.cost_api_token:
            raise ValueError("COST_API_URL needs COST_API_TOKEN")
        return self


@lru_cache
def get_config() -> Config:
    return Config()
