# FinSight showcase run

Transcript of `python demo/showcase/tour.py` against a local server started by `./demo/showcase/showcase.sh`. Template mode (no LLM key), seed-42 synthetic estate, so every number here reproduces exactly.

Start: config **v1** (`f04e5ed47a56`), 32 facts indexed.

## Act 1 · The miss

_An executive asks the most natural cost question. The baseline ranks one Observability anomaly and the estate total, and misses the biggest driver (EKS-Compute). Golden case cost-01 has been failing for exactly this reason._

- **Q:** "Why did our cloud spend spike, and where?"
- Top-3 evidence: FACT-029 (Observability), FACT-000 (Estate) → **EKS-Compute missing** ⛔

## Act 2 · The fix, proven before it ships

_Candidate: switch on the experimental anomaly-intent flag. The backtest replays the 24 golden questions, the labelled incidents, a 30-day forecast holdout and an unreliable-LLM drill under both configs._

- Candidate: `flags.anomaly_intent_boost False→True`
- Backtest verdict: **PASS**
- golden set 23/24 → 24/24 (fixed cost-01) · anomalies flagged 51 → 51
- Apply → **200**, active config is now **v2** (`6dd5349bf930`)
- **Q:** "Why did our cloud spend spike, and where?"
- Top-3 evidence: FACT-029 (Observability), FACT-019 (EKS-Compute), FACT-020 (EKS-Compute) → **EKS-Compute present** ✅

## Act 3 · The guardrail

_Someone wants to switch off citation verification to save latency. First they try to skip the backtest, then they run it._

- Apply → **409**: Backtest this candidate against the current active config before applying it.
- Candidate: `flags.citation_verification True→False`
- Backtest verdict: **FAIL**
- Gate failed (blocking): Unreliable-LLM drill stays grounded, 1.0 → 0.7 (must be 100%)
- golden set 24/24 → 24/24 · anomalies flagged 51 → 51
- Apply → **409**: Backtest FAILED, so the change is blocked: Unreliable-LLM drill stays grounded

## Act 4 · The trade-off

_A FinOps lead wants a more sensitive detector (z 4 → 3). Nothing breaks, but alert noise nearly triples, so the gate warns and asks a human to own the decision._

- Candidate: `anomaly_z_threshold 4.0→3.0`
- Backtest verdict: **WARN**
- Gate failed (warning): Anomaly precision, 0.294 → 0.107 (may drop at most 10 points)
- golden set 24/24 → 24/24 · anomalies flagged 51 → 140
- Apply → **409**: Backtest returned WARN. Re-send with acknowledge_warning=true to apply anyway.
- Apply → **200**, active config is now **v3** (`12af143d1f9b`)
- cockpit now shows 140 anomalies (was 51)

## Act 5 · The undo

_The noise is too much for the on-call team. Roll back to v2: a rollback is a new version, so the audit trail keeps every step._

- Rollback → **200**, active config is now **v4** (restores v2)
- cockpit back to 51 anomalies

| Version | Verdict | Change | Note |
|---|---|---|---|
| v1 | BASELINE | — | baseline from config/finsight.default.json |
| v2 | PASS | `flags.anomaly_intent_boost` False→True | fix cost-01 ranking |
| v3 | WARN | `anomaly_z_threshold` 4.0→3.0 | trial: catch smaller spikes |
| v4 | ROLLBACK | `anomaly_z_threshold` 3.0→4.0 | too noisy for on-call |

## Act 6 · The policy question

_Leadership asks: what if we alerted at 75% instead of 80%? The backtest answers before anyone commits to it._

- Candidate: `capacity_threshold_pct 80.0→75.0`
- Backtest verdict: **PASS**
- golden set 24/24 → 24/24 · anomalies flagged 51 → 51
- capacity status changes: Assist/us-west-2 HEALTHY→WATCH
- not applied: this one is a decision for the capacity review, with the evidence attached

## Where to look next

- Control plane: http://localhost:8000/config
- Cockpit (now on v4): http://localhost:8000/
- Full backtest report: [docs/backtest/BACKTEST_REPORT.md](../backtest/BACKTEST_REPORT.md)
- Design: [docs/CONFIG_MANAGEMENT.md](../CONFIG_MANAGEMENT.md)
