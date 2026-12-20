# FinSight showcase: a functional demo you can run on a laptop

A 12-minute live demo that shows FinSight working end to end, then the part interviewers rarely see in a portfolio project: **how a change gets to production safely**. It runs entirely on `localhost`, offline, with deterministic numbers, so every value below is what you'll see on screen.

```bash
make showcase          # fresh config store → tests → server → backtests → scripted tour
make showcase-live     # same, but the tour pauses between acts so you can talk over it
# then open http://localhost:8000 (cockpit) and http://localhost:8000/config (control plane)
```

`make showcase` wipes `var/showcase-config/` first, so every run starts at **v1** (the committed baseline). It writes two artifacts you can show afterwards:

- [`docs/backtest/BACKTEST_REPORT.md`](backtest/BACKTEST_REPORT.md): every scenario, every gate.
- [`docs/showcase/SHOWCASE_RUN.md`](showcase/SHOWCASE_RUN.md): the transcript of the scripted tour.

To present from the UI instead of the terminal, start a clean server with `./demo/showcase/showcase.sh --no-tour` and follow the click path below.

---

## The story in one line

> "The engines own the numbers, the model only phrases them, and **no threshold or flag reaches an executive without being backtested against labelled incidents and gated**. Here's a real defect, the fix proven before it ships, a guardrail that can't be traded away, a judgement call left to a human, and a one-click undo."

That's the forward-deployed loop in miniature: customer question → defect → measured fix → safe rollout → audit trail.

---

## Run of show

| Min | Act | Click / do | Say | On screen |
|---|---|---|---|---|
| 0–2 | **0 · The product** | Cockpit `/`. Run the [presenter guide](../demo/PRESENTER_GUIDE.md) rows 1–5. | "One screen for capacity, cost and a grounded assistant. Every sentence cites a fact an engine computed." | $4.97M · 51 anomalies · 1 CRITICAL stream · header **config v1** |
| 2–3 | **1 · The miss** | Ask chip *Why did our cloud spend spike, and where?* | "This is the question every CFO asks first, and the baseline answers it badly: one Observability spike and the estate total. It misses the biggest driver, EKS-Compute. Our golden set has been flagging this as `cost-01`." | Evidence FACT-029 (Observability), FACT-000 (Estate) |
| 3–5 | **2 · The fix, proven** | Header **Control plane · v1 →**. Scenario `anomaly-intent-boost` → **Run backtest**. | "I don't ship ranking tweaks on intuition. The same change runs against 24 golden questions, 15 labelled incident days, a 30-day forecast holdout and an unreliable-LLM drill." | **PASS**. Golden **23/24 → 24/24**, fixed `cost-01`. Every other gate unchanged. |
| | | Note "fix cost-01 ranking" → **Apply as v2**. Probe panel re-asks. | "Applied as a new version. The cockpit is on it now." | Evidence now includes **FACT-019/020 EKS-Compute** |
| 5–7 | **3 · The guardrail** | Toggle **Citation verification** off → **Run backtest** → **Try to apply**. | "Someone wants to save latency by skipping citation checks. The drill uses a deliberately unreliable model that cites facts it never saw. With verification off, 6 hallucinated citations reach users. That's a blocking gate, so there's no override." | **FAIL** · drill grounding 100% → **70%** · apply returns **409** |
| 7–9 | **4 · The trade-off** | **Reset to active**. Set *Anomaly robust-z threshold* to **3** → **Run backtest**. | "FinOps wants a more sensitive detector. Nothing breaks, because recall is already 100%, but alerts nearly triple. That's a judgement call, so the system makes a human own it." | **WARN** · flagged **51 → 140** · precision 29% → 11% |
| | | Tick *I accept the warning* → **Apply as v3**. Back to cockpit. | "Accepted, recorded, live." | Cockpit shows **140** anomalies |
| 9–10 | **5 · The undo** | Control plane → history → **Roll back to v2**. | "On-call says it's too noisy. Rollback is one click and it's a new version, so the audit trail keeps every step and every reason." | v4 ROLLBACK · cockpit back to **51** |
| 10–11 | **6 · The policy question** | Scenario `capacity-threshold-75` → **Run backtest**. Don't apply. | "Leadership asks: what if we alerted at 75%? I answer with evidence before anyone commits: one stream, Assist us-west-2, moves from HEALTHY to WATCH. That goes to the capacity review, not to me." | **PASS** · status change **Assist/us-west-2 HEALTHY → WATCH** |
| 11–12 | **7 · How it's built** | Terminal: `make backtest` · open `BACKTEST_REPORT.md` · CI file. | "The same gates run in CI on every PR. Each scenario carries its expected verdict, so if someone weakens a gate, the build goes red." | 5 scenarios, verdicts match `_expect` |

**Short version (5 min):** acts 1, 2, 3 and 5.

---

## What each act proves (for an FDE / platform panel)

| Act | Capability | Where it is in the code |
|---|---|---|
| 1 | Evals that find real defects, not vanity metrics | `evals/golden.json` · `src/finsight/evaluation.py` |
| 2 | Changes measured against ground truth before rollout | `src/finsight/config_backtest.py::compare` |
| 3 | Safety guardrails that are tested, not assumed | `guardrail_drill()` · `rag.py` citation verification |
| 4 | Separating "safe" from "a business decision" | gate severities · `acknowledge_warning` |
| 5 | Operability: versioning, audit, rollback | `src/finsight/engine_config.py::ConfigStore` |
| 6 | Turning a policy question into evidence | status-impact diff in the backtest |
| 7 | CI as the enforcement point | `.github/workflows/ci.yml` · `tests/test_config.py` |

---

## Likely questions

**"Isn't this overkill for a demo?"**
The whole control plane, UI included, is about 1,250 lines. In customer deployments the expensive failures weren't model quality; they were someone changing a threshold on a Friday. This is the smallest thing that makes that impossible.

**"Your data is synthetic. Does the backtest mean anything?"**
The method transfers, the numbers don't. Production swaps the seed-42 estate for the last N days of CUR and CloudWatch data, with incident labels from the postmortem tracker. That's `TODO.md` item 1.

**"Why is anomaly precision only 29%?"**
All 15 labelled incident days are caught, at $128–562 of excess each. The other 36 flags are small blips ($15–45) on low-spend S3, RDS and Observability streams, where a few dollars is a 4-sigma move; together they're $512 of the $4,734 flagged. I tuned for recall, because missing a real incident costs more than a false alarm. The next fix is a minimum-dollar floor, and it would go through this same backtest. The WARN gate exists so precision can't quietly get worse.

**"Why not just use LaunchDarkly or Unleash?"**
They roll flags out. They don't know whether a flag breaks grounding. In production I'd keep a flag service for targeting and rollout, and put this backtest in front of it as the promotion gate.

**"How would two people change config at the same time?"**
They can't safely today: it's a single-process JSONL store. Production is optimistic locking on the version number, or GitOps, where applying means a PR to `config/active.json` and this backtest is the required check.

**"What stops someone with API access from bypassing the gate?"**
The gate is enforced server-side in `/api/config/apply`, not in the UI. Writes can be token-guarded (`FINSIGHT_ADMIN_TOKEN`), and the control plane is off on every public deployment. Production needs SSO and proposer ≠ approver for guardrail flags (TODO).

---

## Pre-flight checklist

- [ ] `make showcase` finishes with all 5 scenarios matching their expected verdict
- [ ] Cockpit header shows **config v4** after the tour; restart with `./demo/showcase/showcase.sh --no-tour` for a clean **v1** before presenting from the UI
- [ ] Browser tabs: cockpit, `/config`, `BACKTEST_REPORT.md`, the backup video
- [ ] Zoom 110–125%, notifications off
- [ ] Stop afterwards: `./demo/showcase/showcase.sh --stop`

**If something breaks:** `./demo/showcase/showcase.sh --no-tour` resets everything in under a minute. If the browser misbehaves, `make tour` tells the same story in the terminal.
