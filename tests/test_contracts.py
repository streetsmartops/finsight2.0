"""
Contract tests that close the gaps listed in docs/diagrams/BDD_FLOWS.md:

* Forecast.status boundaries (the 30/31-day WARNING/WATCH edge)
* LLM path: failure -> template fallback, and hallucinated citations rejected
* Anomaly questions get the anomaly action cue (was dead code: key mismatch)
"""

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pandas as pd
import pytest

from finsight import FinSightRAG, Forecast, generate


@pytest.fixture(scope="module")
def rag():
    cost, util = generate()
    return FinSightRAG(cost, util)


# --------------------------------------------------------------------------- #
# Forecast.status
# --------------------------------------------------------------------------- #

def _fc(**kw):
    empty = pd.DataFrame({"date": [], "value": []})
    fc = pd.DataFrame({"date": [pd.Timestamp("2025-07-01")], "yhat": [1.0],
                       "lower": [0.0], "upper": [2.0]})
    return Forecast(metric_name="m", history=empty, forecast=fc,
                    in_sample_mae=0.0, in_sample_mape=0.0, **kw)


@pytest.mark.parametrize("kw, expected", [
    (dict(), "INFO"),                                                   # no threshold
    (dict(threshold=80.0), "HEALTHY"),                                  # never crosses
    (dict(threshold=80.0, already_breached=True), "CRITICAL"),
    (dict(threshold=80.0, breach_date=pd.Timestamp("2025-07-01"), breach_in_days=1), "WARNING"),
    (dict(threshold=80.0, breach_date=pd.Timestamp("2025-07-30"), breach_in_days=30), "WARNING"),
    (dict(threshold=80.0, breach_date=pd.Timestamp("2025-07-31"), breach_in_days=31), "WATCH"),
    # already_breached wins over a future breach date
    (dict(threshold=80.0, already_breached=True,
          breach_date=pd.Timestamp("2025-07-10"), breach_in_days=10), "CRITICAL"),
])
def test_forecast_status_boundaries(kw, expected):
    assert _fc(**kw).status == expected


# --------------------------------------------------------------------------- #
# LLM composition path (no network: the SDK is faked)
# --------------------------------------------------------------------------- #

def _fake_anthropic(monkeypatch, reply=None, exc=None):
    class _Messages:
        def create(self, **_):
            if exc:
                raise exc
            block = types.SimpleNamespace(type="text", text=reply)
            return types.SimpleNamespace(content=[block])

    class _Client:
        def __init__(self, **_):
            self.messages = _Messages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=_Client))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-for-test")


def test_llm_failure_falls_back_to_template(monkeypatch, rag):
    _fake_anthropic(monkeypatch, exc=RuntimeError("upstream 529"))
    ans = rag.ask("Will we run out of capacity next quarter?")
    assert ans.used_llm is False
    assert "FACT-012" in ans.citations            # template still leads with CRITICAL
    assert "LLM composition unavailable" in ans.answer


def test_llm_grounded_answer_is_used(monkeypatch, rag):
    _fake_anthropic(monkeypatch, reply="Assist in us-east-1 is over its headroom [FACT-012].")
    ans = rag.ask("Will we run out of capacity next quarter?")
    assert ans.used_llm is True
    assert ans.citations == ["FACT-012"]


@pytest.mark.parametrize("reply", [
    "Everything is fine [FACT-999].",            # id that does not exist
    "Engage owns most of the spend [FACT-001].",  # real id, but not in the evidence shown
    "Everything is fine, no citation needed.",   # no citation at all
])
def test_llm_ungrounded_answer_is_rejected(monkeypatch, rag, reply):
    _fake_anthropic(monkeypatch, reply=reply)
    ans = rag.ask("Will we run out of capacity next quarter?")
    assert ans.used_llm is False
    shown = {e.id for e in ans.evidence}
    assert set(ans.citations) <= shown


# --------------------------------------------------------------------------- #
# Template action cues
# --------------------------------------------------------------------------- #

def test_anomaly_question_gets_guardrail_action(monkeypatch, rag):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ans = rag.ask("What happened with RDS in eu-west-1?")
    assert "Recommended action: confirm the suspected root cause" in ans.answer
