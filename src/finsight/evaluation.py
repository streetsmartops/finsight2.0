"""
FinSight :: Evaluation — score a RAG instance against the golden question set
=============================================================================

Shared by ``evals/run_evals.py`` (CI gate) and ``finsight.backtest`` (config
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
        t0 = time.perf_counter()
        ans = rag.ask(case["q"])
        latencies.append((time.perf_counter() - t0) * 1000)
        rows.append((case, ans, check(case, ans, corpus_ids)))

    n = len(rows)
    off = [(c, a) for c, a, _ in rows if c["expect"].get("decline")]
    dim = [(c, f) for c, _, f in rows if "top3" in c["expect"]]
    lat = sorted(latencies)
    return {
        "rows": rows,
        "n": n,
        "passed": sum(1 for _, _, f in rows if not f),
        "grounded": sum(1 for _, a, _ in rows if set(a.citations) <= {e.id for e in a.evidence}),
        "declines_ok": sum(1 for _, a in off if not a.evidence and not a.citations),
        "declines_total": len(off),
        "hit3": sum(1 for _, f in dim if not any(x.startswith("no top-3") for x in f)),
        "hit3_total": len(dim),
        "llm_used": sum(1 for _, a, _ in rows if a.used_llm),
        "regressions": [c["id"] for c, _, f in rows if f and not c.get("known_issue")],
        "failed_ids": [c["id"] for c, _, f in rows if f],
        "p50_ms": statistics.median(lat) if lat else 0.0,
        "p95_ms": lat[max(0, int(round(0.95 * n)) - 1)] if lat else 0.0,
    }
