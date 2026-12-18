# Config management: feature flags, backtests and the control plane

Every number an executive sees in FinSight depends on a few thresholds and feature flags: when a stream counts as over capacity, how big a spend spike has to be before it's flagged, which facts the assistant sees. Changing one of those is a production change, so FinSight manages them like code:

```mermaid
flowchart LR
    D[Draft candidate<br/>UI, API or<br/>config/candidates/*.json] --> B[Backtest<br/>candidate vs active<br/>on the same data]
    B --> G{Gates}
    G -- PASS --> A[Apply<br/>new version vN+1]
    G -- WARN --> K[Human acknowledges<br/>the trade-off] --> A
    G -- FAIL --> X[Refused<br/>HTTP 409]
    A --> L[Engines rebuilt<br/>cockpit + RAG use vN+1]
    L -. bad outcome .-> R[Rollback<br/>new version restoring vK]
    R --> L
```

- **Nothing reaches the cockpit untested.** The API refuses to apply a config that hasn't been backtested against the *current* active version.
- **Guardrails can't be traded away.** A FAIL verdict can't be overridden from the UI or the API.
- **Judgement calls stay with people.** A WARN applies only with an explicit acknowledgement, which is recorded.
- **Nothing is lost.** Every apply and every rollback appends a version, and history is never rewritten.

## Where things live

| What | Where | Notes |
|---|---|---|
| Typed model, schema, validation, store | `src/finsight/engine_config.py` | `FinSightConfig`, `SCHEMA`, `ConfigStore`, `diff()` |
| Backtest harness and gates | `src/finsight/config_backtest.py` | `run()`, `compare()`, CLI `python -m finsight.config_backtest` |
| Golden-question runner shared with evals | `src/finsight/evaluation.py` | used by both `evals/run_evals.py` and the backtest |
| Committed baseline (v1) | `config/finsight.default.json` | must equal the code defaults; a test enforces it |
| Named scenarios | `config/candidates/*.json` | overrides plus `_description` and `_expect` |
| Active version and history | `$FINSIGHT_CONFIG_DIR/history.jsonl` | default `var/config/`, git-ignored runtime state |
| Control-plane UI | `api/static/config.html`, served at `/config` | rendered from `SCHEMA` |
| API | `api/control_plane.py` (state in `api/state.py`) | `/api/config/*` |
| Generated report | `docs/backtest/BACKTEST_REPORT.md` | `make backtest` |

## What can be configured

The schema in `src/finsight/engine_config.py` is the single source of truth. The API validates against it and the UI renders from it, so adding a knob means one schema entry and one dataclass field.

### Parameters

| Parameter | Group | Default | Range | Effect |
|---|---|---|---|---|
| `capacity_threshold_pct` | Capacity-Mngt-App | 80.0 | 50–95 | Utilization at which a stream is over its capacity headroom. |
| `forecast_horizon_days` | Capacity-Mngt-App | 45 | 14–90 | How far ahead breaches are projected. |
| `warning_window_days` | Capacity-Mngt-App | 30 | 7–60 | A projected breach inside this window is WARNING; later is WATCH. Can't exceed the horizon. |
| `anomaly_window_days` | Cost-Mngt-App | 21 | 14–60 | Trailing days used for the median/MAD baseline. |
| `anomaly_z_threshold` | Cost-Mngt-App | 4.0 | 2.0–10.0 | Lower flags more spend spikes (more noise); higher misses incidents. |
| `retrieval_min_score` | Retrieval | 0.04 | 0.0–0.3 | Below this TF-IDF similarity a question is declined as off-domain. |
| `retrieval_top_k` | Retrieval | 6 | 1–12 | Most fact cards shown to the composer. |
| `dimension_boost` | Retrieval | 0.15 | 0.0–0.5 | Score added per product/region/service named in the question. |
| `anomaly_intent_weight` | Retrieval | 0.25 | 0.0–0.6 | Score added to anomaly cards on "spike/jump/why" questions (needs the flag). |

### Feature flags

| Flag | Default | Risk | Effect |
|---|---|---|---|
| `llm_composer` | on | low | Let Claude phrase answers when an API key is set. Off = deterministic template only (a kill switch). |
| `citation_verification` | on | guardrail | Reject LLM answers that cite facts they weren't shown. The backtest fails if it's off. |
| `risk_status_boost` | on | medium | On risk questions, rank CRITICAL / WARNING / WATCH facts first. |
| `anomaly_intent_boost` | off | experimental | On "why did spend spike" questions, rank cost anomalies by dollar impact above estate totals. |
| `action_cues` | on | low | Append a recommended next action to template answers. |

The risk label is shown in the UI so a reviewer knows which toggles deserve a second look. The defaults reproduce the original behaviour exactly, so the baseline config changes nothing.

## The backtest

`compare(active, candidate)` runs every check under both configs on the same seed-42 estate. A run takes about 1.5 s, and results are cached per config fingerprint.

| Check | What it measures | Why it matters |
|---|---|---|
| **Capacity holdout** | Fit on everything but the last 30 days, forecast them, score MAPE. Did a WARNING/CRITICAL call at the cutoff match a real breach inside the warning window? | A threshold change is only good if it still catches the breaches that happened. |
| **Anomaly ground truth** | Precision, recall and F1 of the detector against the 15 labelled incident stream-days (5 incidents × 3 products). | Recall is the number of real incidents caught; precision is the on-call noise. |
| **Golden questions** | The 24 cases in `evals/golden.json`: retrieval hits, grounding, declines, adversarial prompts. | A retrieval tweak that fixes one question must not break another. |
| **Unreliable-LLM drill** | A stub LLM cites a fact it was never shown on every third question. Are all answers still grounded? | Proves the citation guardrail works under the candidate's flags, with no API key or network needed. |
| **Status impact** | Which capacity streams change status (e.g. HEALTHY → WATCH). | Shows the policy impact of a threshold change before anyone commits to it. |

### Gates

| Gate | Severity | Rule |
|---|---|---|
| Answers stay grounded | blocking | 100% of golden answers cite only facts they were shown |
| Unreliable-LLM drill stays grounded | blocking | 100% |
| Off-domain questions declined | blocking | 100% |
| No golden-question regressions | blocking | no case that passes on the active config may fail |
| Incident recall holds | blocking | must not drop |
| Breach-alert recall holds | blocking | must not drop |
| Anomaly precision | warning | may drop at most 10 points |
| Forecast accuracy | warning | holdout MAPE may rise at most 1 point |
| Breach-alert precision | warning | may drop at most 10 points |

Any failing blocking gate gives **FAIL**. Otherwise any failing warning gate gives **WARN**. Otherwise the verdict is **PASS**.

### Scenarios and their verdicts

The committed scenarios double as regression tests: CI and `tests/test_config.py` fail if any scenario's verdict changes from its `_expect`.

| Scenario | Change | Verdict | Why |
|---|---|---|---|
| `anomaly-intent-boost` | `flags.anomaly_intent_boost` off → on | **PASS** | Golden set 23/24 → 24/24 (fixes `cost-01`), nothing else moves. |
| `capacity-threshold-75` | `capacity_threshold_pct` 80 → 75 | **PASS** | No gate moves; Assist/us-west-2 goes HEALTHY → WATCH. A policy decision with the evidence attached. |
| `sensitive-detector-z3` | `anomaly_z_threshold` 4 → 3 | **WARN** | Recall is already 100%, so it can't improve; flagged anomalies go 51 → 140 and precision drops from 29% to 11%. |
| `lenient-detector-z6` | `anomaly_z_threshold` 4 → 6 | **FAIL** | Flags 18 instead of 51, but misses a labelled incident (recall 100% → 93%). |
| `citation-verification-off` | `flags.citation_verification` on → off | **FAIL** | The unreliable-LLM drill lets 6 hallucinated citations through (grounding 100% → 70%). |

The full numbers are in [backtest/BACKTEST_REPORT.md](backtest/BACKTEST_REPORT.md).

## Using it

### In the UI (`/config`)

1. Pick a scenario, or change toggles and numbers by hand. Changed rows are marked, and the change list shows the diff against the active version.
2. **Run backtest.** The verdict banner, every gate (active vs candidate) and the impact summary appear.
3. **Apply as vN+1** with a change note. PASS applies straight away; WARN needs the acknowledgement checkbox; FAIL is refused, and the button says so.
4. **Probe the live config.** Ask a question against what's now active.
5. **Version history.** Every version shows who applied it, why, its verdict and its diff. Roll back to any earlier version.

The cockpit header shows the active version and links to the control plane whenever it's enabled.

### From the command line

```bash
make backtest                                         # every scenario, writes the report, checks _expect
python -m finsight.config_backtest --candidate anomaly-intent-boost
python -m finsight.config_backtest --candidate my-change.json   # any overrides file
python evals/run_evals.py --config active             # golden set against the live version
python evals/run_evals.py --config my-change.json     # …or against a candidate
```

### API

| Method and path | Body | Result |
|---|---|---|
| `GET /api/config` | | Active version, fingerprint, config and schema (`{"ui_enabled": false}` when off) |
| `GET /api/config/history` | | Every version, newest first |
| `GET /api/config/candidates` | | Named scenarios with their diff against the active config |
| `POST /api/config/backtest` | `{"scenario": "name"}` and/or `{"config": {...}}` | Verdict, gates, impact, both sides' metrics |
| `POST /api/config/apply` | same + `note`, `author`, `acknowledge_warning` | `200` new version · `409` not backtested, FAIL, or unacknowledged WARN · `422` invalid |
| `POST /api/config/rollback` | `{"version": 2, "note": "…"}` | `200` new version restoring v2 · `404` unknown version |

`config` is a partial override merged onto the **active** config, so `{"config": {"flags": {"action_cues": false}}}` is a valid candidate. Unknown keys and out-of-range values are rejected with `422`.

```bash
curl -s -XPOST localhost:8000/api/config/backtest -H 'content-type: application/json' \
     -d '{"scenario":"anomaly-intent-boost"}' | jq .verdict
curl -s -XPOST localhost:8000/api/config/apply -H 'content-type: application/json' \
     -d '{"scenario":"anomaly-intent-boost","note":"fix cost-01 ranking"}'
```

### Adding a scenario

Create `config/candidates/<name>.json`:

```json
{
  "_description": "One sentence a reviewer will read in the UI.",
  "_expect": "PASS",
  "retrieval_top_k": 8,
  "flags": {"risk_status_boost": false}
}
```

Run `make backtest`. If the verdict isn't what you expected, either the change is riskier than you thought or `_expect` is wrong: decide which before you commit.

## Safety and deployment

| Setting | Local (`make showcase`, `uvicorn`) | `docker compose` | Docker image / HF Space / Render / Fly | Static GitHub Pages |
|---|---|---|---|---|
| `FINSIGHT_CONFIG_UI` | on (default) | on | **off** | not present |
| History store | `var/config/` (`var/showcase-config/` for the showcase) | named volume | container-local | — |

- **Off on public URLs.** The image sets `FINSIGHT_CONFIG_UI=0`, and the public deploy configs set it again. When it's off, `/config` and every `/api/config/*` write return 404, and the cockpit hides the link.
- **Optional write guard.** Set `FINSIGHT_ADMIN_TOKEN` and backtest, apply and rollback need the `X-Admin-Token` header (the UI shows a token field). Reads stay open. It's a shared secret for a demo, not an identity system; see [TODO](../TODO.md).
- **The static site always snapshots the baseline.** `demo/static/build.py` uses a throwaway config store, so a locally applied experiment can never leak into the public demo.
- **Single process.** The store is a JSONL file with no locking. That's fine for one demo server, not for a fleet; see [TODO](../TODO.md).

## Design choices (and what production would change)

| Choice here | Why | In production |
|---|---|---|
| Backtest on the same synthetic estate with labelled incidents | Deterministic and explainable; every number in the report reproduces | Replay the last N days of real CUR/CloudWatch data, with incidents labelled from the postmortem tracker |
| Gates in code (`compare()`) | Reviewable in a PR, tested in CI | Same, plus per-team gate overrides kept in the repo |
| JSONL append-only history | Zero dependencies, readable with `cat` | Postgres or DynamoDB with optimistic locking; or GitOps: apply = PR to `config/active.json` |
| Apply switches the whole process at once | Simple to demo | Canary: route a share of `/api/ask` traffic to the candidate and compare live grounding and latency before full rollout |
| A shared token for writes | Enough for a laptop demo | SSO, with RBAC: proposer ≠ approver for guardrail flags |
