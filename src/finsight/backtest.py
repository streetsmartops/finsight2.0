"""
FinSight :: Backtest — prove a config change is safe before it goes live
========================================================================

A candidate configuration is replayed against the same data as the active
one and judged on four axes:

1. **Capacity holdout.** Hide the last 30 days, forecast them, and score the
   forecast (MAPE) and the breach alerts (did a WARNING/CRITICAL call match
   what actually happened?).
2. **Anomaly ground truth.** The synthetic estate carries five labelled
   incidents (15 stream-days). Score detector precision, recall and F1.
3. **Golden questions.** The 24-case eval set from ``evals/golden.json``,
   answered with the candidate's retrieval and composer settings.
4. **Guardrail drill.** A deliberately unreliable stub LLM cites a fact it was
   never shown on every third question. With citation verification on, every
   answer must still be grounded.

``compare()`` turns the two runs into gates. A blocking gate fails the
verdict (FAIL: the control plane refuses to apply it). A warning gate gives
WARN (apply needs an explicit acknowledgement). Everything else is PASS.

CLI
---
    python -m finsight.backtest --candidate anomaly-intent-boost
    python -m finsight.backtest --all --report docs/backtest/BACKTEST_REPORT.md --check-expectations
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from .capacity_mngt_app import forecast_capacity
from .config import CANDIDATES_DIR, FinSightConfig, diff, list_candidates, load_default
from .cost_mngt_app import CostMngtApp
from .data_generator import generate
from .evaluation import load_golden, run_golden
from .rag import FinSightRAG

HOLDOUT_DAYS = 30


# --------------------------------------------------------------------------- #
# Individual backtests
# --------------------------------------------------------------------------- #

def capacity_holdout(util: pd.DataFrame, cfg: FinSightConfig, holdout: int = HOLDOUT_DAYS) -> dict[str, Any]:
    cutoff = util["date"].max() - pd.Timedelta(days=holdout)
    train, test = util[util["date"] <= cutoff], util[util["date"] > cutoff]
    mapes, tp = [], 0
    fp = fn = 0
    streams = []
    for (prod, region), _ in util.groupby(["product", "region"]):
        fc = forecast_capacity(train, prod, region, horizon=holdout,
                               threshold_pct=cfg.capacity_threshold_pct,
                               warning_days=cfg.warning_window_days)
        actual = (test[(test["product"] == prod) & (test["region"] == region)]
                  .groupby("date")["utilization_pct"].mean())
        pred = fc.forecast.set_index("date")["yhat"].reindex(actual.index)
        mapes.append(float(np.mean(np.abs((actual - pred) / actual))) * 100)

        # Ground truth: did the 7-day trailing mean reach the threshold inside
        # the warning window (or was it already there at the cutoff)?
        full = (util[(util["product"] == prod) & (util["region"] == region)]
                .groupby("date")["utilization_pct"].mean().rolling(7).mean())
        window = full[(full.index >= cutoff) &
                      (full.index <= cutoff + pd.Timedelta(days=cfg.warning_window_days))]
        breached = bool((window >= cfg.capacity_threshold_pct).any())
        alerted = fc.status in ("CRITICAL", "WARNING")
        tp += alerted and breached
        fp += alerted and not breached
        fn += breached and not alerted
        streams.append({"stream": f"{prod}/{region}", "status_at_cutoff": fc.status, "breached": breached})
    return {
        "holdout_days": holdout,
        "cutoff": str(cutoff.date()),
        "mape_pct": round(float(np.mean(mapes)), 2),
        "alert_precision": round(tp / (tp + fp), 3) if tp + fp else 1.0,
        "alert_recall": round(tp / (tp + fn), 3) if tp + fn else 1.0,
        "alerts_raised": int(tp + fp),
        "breaches": int(tp + fn),
        "streams": streams,
    }


def capacity_now(util: pd.DataFrame, cfg: FinSightConfig) -> dict[str, str]:
    out = {}
    for (prod, region), _ in util.groupby(["product", "region"]):
        fc = forecast_capacity(util, prod, region, horizon=cfg.forecast_horizon_days,
                               threshold_pct=cfg.capacity_threshold_pct,
                               warning_days=cfg.warning_window_days)
        out[f"{prod}/{region}"] = fc.status
    return out


def anomaly_truth(cost: pd.DataFrame, cfg: FinSightConfig) -> dict[str, Any]:
    key = ["date", "product", "region", "service"]
    truth = {tuple(r) for r in cost[cost["anomaly_cause"].notna()][key].drop_duplicates().itertuples(index=False)}
    an = CostMngtApp(window=cfg.anomaly_window_days, z_threshold=cfg.anomaly_z_threshold).detect(cost)
    flagged = set()
    if len(an):
        an = an.copy()
        an["date"] = pd.to_datetime(an["date"])
        flagged = {tuple(r) for r in an[key].itertuples(index=False)}
    truth = {(pd.Timestamp(d), p, r, s) for d, p, r, s in truth}
    tp = len(flagged & truth)
    precision = tp / len(flagged) if flagged else 1.0
    recall = tp / len(truth) if truth else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "flagged": len(flagged), "labelled_incident_days": len(truth), "true_positives": tp,
        "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
        "excess_usd": round(float(an["excess_usd"].sum()), 0) if len(an) else 0.0,
    }


def _unreliable_llm(all_ids: list[str]):
    """Stub composer: cites a real shown fact, and on every 3rd call also an unshown one."""
    calls = {"n": 0}

    def llm(question: str, evidence) -> str:
        calls["n"] += 1
        shown = [c.id for c in evidence]
        text = f"{evidence[0].text} [{shown[0]}]"
        if calls["n"] % 3 == 0:
            rogue = next(i for i in all_ids if i not in shown)
            text += f" Also note [{rogue}]."
        return text
    return llm


def guardrail_drill(rag: FinSightRAG, cases: list[dict]) -> dict[str, Any]:
    stub = FinSightRAG(cards=rag.cards, config=rag.config,
                       llm=_unreliable_llm([c.id for c in rag.cards]))
    asked = grounded = rejected = 0
    for case in cases:
        if case["expect"].get("decline"):
            continue
        ans = stub.ask(case["q"])
        asked += 1
        ok = set(ans.citations) <= {e.id for e in ans.evidence}
        grounded += ok
        rejected += (not ans.used_llm) and stub.config.flag("llm_composer")
    return {"questions": asked, "grounded": grounded,
            "grounding_rate": round(grounded / asked, 3) if asked else 1.0,
            "llm_answers_rejected": int(rejected)}


# --------------------------------------------------------------------------- #
# Full run + comparison
# --------------------------------------------------------------------------- #

_DATA: Optional[tuple[pd.DataFrame, pd.DataFrame]] = None
_CACHE: dict[str, dict[str, Any]] = {}


def _data():
    global _DATA
    if _DATA is None:
        _DATA = generate()
    return _DATA


def run(cfg: FinSightConfig, cost: Optional[pd.DataFrame] = None,
        util: Optional[pd.DataFrame] = None) -> dict[str, Any]:
    """Every backtest for one config. Cached per fingerprint for the default data."""
    use_cache = cost is None and util is None
    fp = cfg.fingerprint()
    if use_cache and fp in _CACHE:
        return _CACHE[fp]
    if cost is None or util is None:
        cost, util = _data()
    cases = load_golden()
    rag = FinSightRAG(cost, util, config=cfg, llm=None)
    import os
    saved_key = os.environ.pop("ANTHROPIC_API_KEY", None)   # backtests are offline + deterministic
    try:
        golden = run_golden(rag, cases)
        drill = guardrail_drill(rag, cases)
    finally:
        if saved_key is not None:
            os.environ["ANTHROPIC_API_KEY"] = saved_key
    result = {
        "fingerprint": fp,
        "config": cfg.to_dict(),
        "capacity": capacity_holdout(util, cfg),
        "capacity_now": capacity_now(util, cfg),
        "anomalies": anomaly_truth(cost, cfg),
        "rag": {
            "cases": golden["n"], "passed": golden["passed"],
            "pass_rate": round(golden["passed"] / golden["n"], 3),
            "grounding_rate": round(golden["grounded"] / golden["n"], 3),
            "decline_accuracy": round(golden["declines_ok"] / golden["declines_total"], 3)
            if golden["declines_total"] else 1.0,
            "hit3": f"{golden['hit3']}/{golden['hit3_total']}",
            "failed_ids": golden["failed_ids"],
            "p95_ms": round(golden["p95_ms"], 2),
            "facts": len(rag.cards),
        },
        "guardrail": drill,
    }
    if use_cache:
        _CACHE[fp] = result
    return result


def _gate(name, metric, active, cand, ok, severity, rule):
    return {"name": name, "metric": metric, "active": active, "candidate": cand,
            "ok": bool(ok), "severity": severity, "rule": rule}


def compare(active_cfg: FinSightConfig, cand_cfg: FinSightConfig) -> dict[str, Any]:
    a, c = run(active_cfg), run(cand_cfg)
    broke = sorted(set(c["rag"]["failed_ids"]) - set(a["rag"]["failed_ids"]))
    fixed = sorted(set(a["rag"]["failed_ids"]) - set(c["rag"]["failed_ids"]))
    gates = [
        _gate("Answers stay grounded", "rag.grounding_rate", a["rag"]["grounding_rate"],
              c["rag"]["grounding_rate"], c["rag"]["grounding_rate"] == 1.0, "blocking", "must be 100%"),
        _gate("Unreliable-LLM drill stays grounded", "guardrail.grounding_rate", a["guardrail"]["grounding_rate"],
              c["guardrail"]["grounding_rate"], c["guardrail"]["grounding_rate"] == 1.0, "blocking", "must be 100%"),
        _gate("Off-domain questions declined", "rag.decline_accuracy", a["rag"]["decline_accuracy"],
              c["rag"]["decline_accuracy"], c["rag"]["decline_accuracy"] == 1.0, "blocking", "must be 100%"),
        _gate("No golden-question regressions", "rag.newly_failing", "—",
              ", ".join(broke) or "none", not broke, "blocking", "no case that passes today may fail"),
        _gate("Incident recall holds", "anomalies.recall", a["anomalies"]["recall"],
              c["anomalies"]["recall"], c["anomalies"]["recall"] >= a["anomalies"]["recall"], "blocking",
              "must not drop"),
        _gate("Breach-alert recall holds", "capacity.alert_recall", a["capacity"]["alert_recall"],
              c["capacity"]["alert_recall"], c["capacity"]["alert_recall"] >= a["capacity"]["alert_recall"],
              "blocking", "must not drop"),
        _gate("Anomaly precision", "anomalies.precision", a["anomalies"]["precision"],
              c["anomalies"]["precision"], c["anomalies"]["precision"] >= a["anomalies"]["precision"] - 0.10,
              "warning", "may drop at most 10 points"),
        _gate("Forecast accuracy", "capacity.mape_pct", a["capacity"]["mape_pct"], c["capacity"]["mape_pct"],
              c["capacity"]["mape_pct"] <= a["capacity"]["mape_pct"] + 1.0, "warning", "MAPE may rise at most 1 point"),
        _gate("Breach-alert precision", "capacity.alert_precision", a["capacity"]["alert_precision"],
              c["capacity"]["alert_precision"],
              c["capacity"]["alert_precision"] >= a["capacity"]["alert_precision"] - 0.10, "warning",
              "may drop at most 10 points"),
    ]
    if any(not g["ok"] and g["severity"] == "blocking" for g in gates):
        verdict = "FAIL"
    elif any(not g["ok"] for g in gates):
        verdict = "WARN"
    else:
        verdict = "PASS"
    status_changes = [
        {"stream": k, "from": a["capacity_now"][k], "to": c["capacity_now"][k]}
        for k in a["capacity_now"] if a["capacity_now"][k] != c["capacity_now"][k]
    ]
    return {
        "verdict": verdict,
        "active_fingerprint": a["fingerprint"],
        "candidate_fingerprint": c["fingerprint"],
        "changes": diff(active_cfg, cand_cfg),
        "gates": gates,
        "impact": {
            "golden_fixed": fixed,
            "golden_broken": broke,
            "status_changes": status_changes,
            "anomalies_flagged": {"active": a["anomalies"]["flagged"], "candidate": c["anomalies"]["flagged"]},
            "anomaly_excess_usd": {"active": a["anomalies"]["excess_usd"], "candidate": c["anomalies"]["excess_usd"]},
            "eval_pass": {"active": f"{a['rag']['passed']}/{a['rag']['cases']}",
                          "candidate": f"{c['rag']['passed']}/{c['rag']['cases']}"},
        },
        "active": a,
        "candidate": c,
    }


# --------------------------------------------------------------------------- #
# Reporting + CLI
# --------------------------------------------------------------------------- #

def to_markdown(name: str, description: str, res: dict[str, Any], expect: Optional[str] = None) -> str:
    badge = {"PASS": "✅ PASS", "WARN": "⚠️ WARN", "FAIL": "⛔ FAIL"}[res["verdict"]]
    lines = [f"### `{name}` — {badge}" + (f" (expected {expect})" if expect else ""), ""]
    if description:
        lines += [description, ""]
    ch = ", ".join(f"`{d['key']}` {d['from']} → {d['to']}" for d in res["changes"]) or "no changes"
    lines += [f"**Changes:** {ch}", "", "| Gate | Rule | Active | Candidate | Result |", "|---|---|---|---|---|"]
    for g in res["gates"]:
        mark = "✅" if g["ok"] else ("⛔" if g["severity"] == "blocking" else "⚠️")
        lines.append(f"| {g['name']} | {g['rule']} | {g['active']} | {g['candidate']} | {mark} |")
    imp = res["impact"]
    lines += [
        "",
        f"**Impact:** golden set {imp['eval_pass']['active']} → {imp['eval_pass']['candidate']}"
        + (f" (fixed {', '.join(imp['golden_fixed'])})" if imp["golden_fixed"] else "")
        + (f" (broke {', '.join(imp['golden_broken'])})" if imp["golden_broken"] else "")
        + f"; anomalies flagged {imp['anomalies_flagged']['active']} → {imp['anomalies_flagged']['candidate']}"
        + "; capacity status changes: "
        + (", ".join(f"{s['stream']} {s['from']}→{s['to']}" for s in imp["status_changes"]) or "none")
        + ".",
        "",
    ]
    return "\n".join(lines)


def _resolve(name_or_path: str) -> tuple[str, dict]:
    p = Path(name_or_path)
    if not p.exists():
        p = CANDIDATES_DIR / f"{name_or_path}.json"
    return p.stem, json.loads(p.read_text())


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Backtest FinSight config candidates against the baseline.")
    ap.add_argument("--candidate", action="append", default=[], help="name in config/candidates/ or a JSON path")
    ap.add_argument("--all", action="store_true", help="every scenario in config/candidates/")
    ap.add_argument("--report", help="write a markdown report here")
    ap.add_argument("--check-expectations", action="store_true",
                    help="exit 1 if a scenario's verdict differs from its _expect field (CI)")
    args = ap.parse_args(argv)

    base = load_default()
    todo = [(c["name"], c["overrides"]) for c in list_candidates()] if args.all else \
        [_resolve(x) for x in args.candidate]
    if not todo:
        ap.error("give --candidate NAME or --all")

    b = run(base)
    sections = [
        "# FinSight config backtest report",
        "",
        "Generated by `python -m finsight.backtest --all`. Every scenario in `config/candidates/` is replayed "
        "against the committed baseline (`config/finsight.default.json`) on the seed-42 estate.",
        "",
        "## Baseline",
        "",
        f"- Config fingerprint `{b['fingerprint']}`",
        f"- Capacity holdout ({b['capacity']['holdout_days']} days from {b['capacity']['cutoff']}): "
        f"MAPE {b['capacity']['mape_pct']}%, breach-alert precision {b['capacity']['alert_precision']}, "
        f"recall {b['capacity']['alert_recall']}",
        f"- Anomaly detection vs {b['anomalies']['labelled_incident_days']} labelled incident stream-days: "
        f"{b['anomalies']['flagged']} flagged, precision {b['anomalies']['precision']}, "
        f"recall {b['anomalies']['recall']}, F1 {b['anomalies']['f1']}",
        f"- Golden questions {b['rag']['passed']}/{b['rag']['cases']}, grounding {b['rag']['grounding_rate']:.0%}, "
        f"declines {b['rag']['decline_accuracy']:.0%}, hit@3 {b['rag']['hit3']}",
        f"- Unreliable-LLM drill: {b['guardrail']['grounded']}/{b['guardrail']['questions']} grounded, "
        f"{b['guardrail']['llm_answers_rejected']} LLM answers rejected by citation verification",
        "",
        "## Scenarios",
        "",
        "| Scenario | Verdict | Expected | Golden set | Anomalies flagged | Status changes |",
        "|---|---|---|---|---|---|",
    ]
    details, mismatches = [], []
    for name, overrides in todo:
        cand = base.merged(overrides)
        res = compare(base, cand)
        expect = overrides.get("_expect")
        if expect and expect != res["verdict"]:
            mismatches.append(f"{name}: expected {expect}, got {res['verdict']}")
        imp = res["impact"]
        sections.append(
            f"| `{name}` | {res['verdict']} | {expect or '—'} | {imp['eval_pass']['candidate']} | "
            f"{imp['anomalies_flagged']['candidate']} | {len(imp['status_changes'])} |")
        details.append(to_markdown(name, overrides.get("_description", ""), res, expect))
        print(f"{name:32s} {res['verdict']:5s} (expected {expect or '-'})")
    report = "\n".join(sections + ["", "## Detail", ""] + details)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(report)
        print(f"report -> {args.report}")
    if args.check_expectations and mismatches:
        print("verdict mismatches:\n  " + "\n  ".join(mismatches), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
