"""Keep tests away from the developer's own settings."""
import pytest

from finsight.fleet.config import Config


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    monkeypatch.setitem(Config.model_config, "env_file", None)
    for name in Config.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
