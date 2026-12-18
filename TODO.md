# FinSight roadmap

What would take this from a working demo to something a customer runs in production. Ordered by what unblocks the most.

## Now: config management hardening

- [ ] **Backtest on real data.** Replace the seed-42 estate with a replay of the last N days of AWS CUR and CloudWatch, with incident labels from the postmortem tracker. The gates stay the same; only `config_backtest._data()` changes.
- [ ] **Persistent, concurrent store.** Move `ConfigStore` from JSONL to Postgres or DynamoDB with optimistic locking on `version`, so two operators can't apply over each other.
- [ ] **GitOps mode.** Apply = open a PR that changes `config/active.json`; the backtest is the required CI check; merge = deploy. The UI becomes a PR author.
- [ ] **Real authN/Z.** Replace `FINSIGHT_ADMIN_TOKEN` with SSO (OIDC). Require proposer ≠ approver for `guardrail` and `experimental` flags.
- [ ] **Canary rollout.** Route a share of `/api/ask` to the candidate config and compare live grounding, decline rate and p95 latency before full rollout; auto-rollback on regression.
- [ ] **Multi-environment promotion.** dev → staging → prod, each with its own active version, promoting a fingerprint rather than re-entering values.
- [ ] **Per-flag targeting.** Turn flags on per tenant or per product line (Engage / Analyze / Assist), not only globally.
- [ ] **Config drift alarm.** Alert if a running instance's fingerprint differs from the store's active version.
- [ ] **Move to FastAPI lifespan** (replace the deprecated `on_event("startup")`).

## Next: intelligence

- [ ] **Hybrid retrieval.** Add embeddings beside TF-IDF (reciprocal rank fusion). Backtest it like any other config change.
- [ ] **Generalise intent routing.** `anomaly_intent_boost` is a keyword rule; replace it with a small classifier evaluated on a larger golden set.
- [ ] **Grow the golden set** from 24 to ~200 cases, including questions from real executives.
- [ ] **CUR adapter.** Read real AWS Cost and Usage Reports (Athena/Parquet) behind the same `generate()` interface.
- [ ] **Anomaly precision.** 36 of the 51 flags are $15–45 blips on low-spend streams. Add a minimum-excess floor (a new config parameter) and backtest it: precision should rise with recall held at 100%.

## Later: reach

- [ ] **MCP server.** Expose `ask`, `capacity` and `anomalies` as MCP tools so Claude Desktop, Slack agents or IDEs can call FinSight directly.
- [ ] **Slack / Teams digest.** A weekly grounded summary with citations, sent by a scheduler.
- [ ] **Static demo parity for the control plane.** A read-only replay of the showcase in the GitHub Pages build.

## Repo housekeeping

- [ ] Decide the licence (MIT vs proprietary) and align `LICENSE`, the README and the Hugging Face card.
- [ ] Make the estate sizing in the `rag.py` system prompt configurable instead of hard-coded.
- [ ] Fix the "HPA misconfig left *Assist* pods over-provisioned" cause attached to Engage and Analyze rows in the data generator.

## Readability: what's left after the first pass

The first pass split `decide()`, typed the overview rows, split the fleet app factory and the sample site's control plane, named the retrieval constants and renamed the clashing modules, with behaviour proven unchanged. Still worth doing:

- [ ] `fleet/intelligence.py::build_facts` (complexity 25) and `knowledge_base.build_corpus` (138 lines): one function per fact family.
- [ ] `fleet/connectors.py::CapacityClient.snapshot` (complexity 21): split parsing from validation.
- [ ] `api/static/index.html`: about 190 lines of inline JavaScript building HTML in strings; move it to a module or into the React app.
- [ ] `engine_config.SCHEMA`: rows over 120 characters; move labels and help text to a JSON or YAML file.
- [ ] Docstrings on the remaining public functions in `fleet/`.
