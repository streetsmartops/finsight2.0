"""
FinSight :: Evaluation — score a RAG instance against the golden question set
=============================================================================

Shared by ``evals/run_evals.py`` (CI gate) and ``finsight.config_backtest`` (config
backtests), so both judge answers by exactly the same rules.
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_FILE = ROOT / "evals" / "golden.json"


def load_golden(path: Path | str | None = None) -> list[dict[str, Any]]:
    return json.loads(Path(path or GOLDEN_FILE).read_text())["cases"]


def check(case: dict, ans, corpus_ids: set[str]) -> list[str]:
    """Return the list of failed expectations for one case (empty = pass)."""
    exp = case["expect"]
    fails = []
    shown = {e.id for e in ans.evidence}
    cited = set(ans.citations)

    if not cited <= shown or not cited <= corpus_ids:
        fails.append(f"ungrounded citations {sorted(cited - shown)}")

    if exp.get("decline"):
        if ans.evidence or ans.citations:
            fails.append("should decline, answered instead")
        return fails
    if not ans.evidence:
        fails.append("declined an in-domain question")
        return fails

    if "lead_status" in exp and ans.evidence[0].metadata.get("status") != exp["lead_status"]:
        fails.append(f"lead card is {ans.evidence[0].id}, wanted status {exp['lead_status']}")
    if "cite" in exp and exp["cite"] not in cited:
        fails.append(f"did not cite {exp['cite']}")
    if "top3" in exp:
        top = ans.evidence[:3]
        for key, val in exp["top3"].items():
            if not any(c.metadata.get(key) == val for c in top):
                fails.append(f"no top-3 card with {key}={val}")
    return fails


def run_golden(rag, cases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Ask every golden question; return per-case rows plus summary metrics."""
    cases = cases if cases is not None else load_golden()
    corpus_ids = {c.id for c in rag.cards}
    rows, latencies = [], []
    for case in cases:
        started = time.perf_counter()
        answer = rag.ask(case["q"])
        latencies.append((time.perf_counter() - started) * 1000)
        rows.append((case, answer, check(case, answer, corpus_ids)))
    return {"rows": rows, **_scores(rows), **_latency(latencies)}


def _scores(rows: list[tuple]) -> dict[str, Any]:
    """Pass counts. Each row is (case, answer, failed expectations)."""
    def grounded(answer) -> bool:
        return set(answer.citations) <= {e.id for e in answer.evidence}

    off_domain = [answer for case, answer, _ in rows if case["expect"].get("decline")]
    ranked = [fails for case, _, fails in rows if "top3" in case["expect"]]
    return {
        "n": len(rows),
        "passed": sum(1 for _, _, fails in rows if not fails),
        "grounded": sum(1 for _, answer, _ in rows if grounded(answer)),
        "declines_ok": sum(1 for answer in off_domain if not answer.evidence and not answer.citations),
        "declines_total": len(off_domain),
        "hit3": sum(1 for fails in ranked if not any(f.startswith("no top-3") for f in fails)),
        "hit3_total": len(ranked),
        "llm_used": sum(1 for _, answer, _ in rows if answer.used_llm),
        "regressions": [case["id"] for case, _, fails in rows if fails and not case.get("known_issue")],
        "failed_ids": [case["id"] for case, _, fails in rows if fails],
    }


def _latency(latencies: list[float]) -> dict[str, float]:
    ordered = sorted(latencies)
    if not ordered:
        return {"p50_ms": 0.0, "p95_ms": 0.0}
    p95_index = max(0, int(round(0.95 * len(ordered))) - 1)
    return {"p50_ms": statistics.median(ordered), "p95_ms": ordered[p95_index]}
