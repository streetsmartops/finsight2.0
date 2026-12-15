# Configuration

Settings that belong to the deployment are environment variables. Rules that people tune are on the Settings page.

## Link your apps

1. Copy `.env.example` to `.env` and fill it in.
2. **Cost app.** Set `COST_API_URL` and `COST_API_TOKEN`. The token is a sign-in token (JWT) from the cost app. It lasts 24 hours by default, so either give FinSight a longer-lived one or renew it before each sync.
3. **Capacity app.** Set `CAPACITY_API_URL`. If that app uses single sign-on, set `CAPACITY_SESSION_COOKIE` to its full cookie, such as `capacitor_session=abc123`. A session lasts 8 hours by default.
4. Optional but recommended: have the capacity app report memory use, as described below.
5. Start FinSight, open **Sources** and select **Sync now**.

FinSight matches servers by EC2 instance ID. **Matched in both** should be close to your number of running servers.

### Memory use from the capacity app

The capacity app reports the share of memory that is free, under the name `memory_usage`, and keeps its best moment of the day instead of its worst. That cannot show a memory peak. FinSight looks for one extra value in the same reply, from `/api/clusters/{cluster}/instances/{id}/metrics`:

```json
{"memory_used_pct": {"avg": 41.2, "max": 63.8}}
```

Both are percentages of memory **in use** over the last day. Leave `memory_usage` as it is, because the capacity app's own pages read it. The ready-made patch is kept with the private Headroom project and not here, because it contains lines of the capacity app's private code.

Without this value FinSight still works. It treats memory as unknown and never suggests less of it.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `APP_MODE` | `demo` | `demo` uses simulated data. `live` uses your apps |
| `API_TOKEN` | none | Token people enter to open FinSight. Live mode requires at least 20 characters |
| `DATABASE_PATH` | `var/finsight.db` | SQLite file, relative to where you start the app. Demo and live need separate files |
| `COST_API_URL` | none | Address of the cost app |
| `COST_API_TOKEN` | none | Sign-in token for the cost app |
| `COST_SERVICE_ID` | `AmazonEC2` | Name of the EC2 service in the cost app |
| `COST_SYNC_DAYS` | `3` | Days of cost to read again on each sync, because AWS revises recent costs |
| `CAPACITY_API_URL` | none | Address of the capacity app |
| `CAPACITY_SESSION_COOKIE` | none | Cookie header for the capacity app |
| `ANTHROPIC_API_KEY` | none | Optional. Claude words the answers on the Ask page. See below |
| `FINSIGHT_MODEL` | `claude-opus-5-5` | Which Claude model to use |
| `HTTP_TIMEOUT_SECONDS` | `60` | Time to wait for each reply |
| `CATALOG_PATH` | the file below | Instance sizes and prices |
| `STATIC_DIR` | `frontend/dist` | Built web pages |

## Claude on the Ask page

Without a key, answers are the matching facts as written, and nothing leaves your server.

With `ANTHROPIC_API_KEY` set, Claude turns those facts into a shorter answer. For each question, FinSight sends the question and up to six facts to Anthropic. **Facts include service and team names and costs**, so check that this is allowed before using it with real data. Anthropic charges for each question.

FinSight checks every reply. If it cites a fact that was not sent, cites nothing, or contains a number that is not in the facts, FinSight discards it and shows the facts instead. This check covers numbers and citations, not every possible misstatement.

## Rules on the Settings page

| Setting | Default | Meaning |
|---|---:|---|
| CPU target / limit | 70% / 90% | Size for the target. Above the limit counts as short |
| Memory target / limit | 80% / 95% | The same for memory |
| Safe page life / limit | 500 / 300 sec | SQL Server page life expectancy. Memory is reduced only if it stays above the first |
| Days to look back | 35 | Long enough to include a month end |
| Days to look ahead | 30 | How far growth is projected |
| Days of data needed | 21 | No suggestion with less |
| Smallest saving | 10% | Skip smaller reductions |
| Days between reviews | 7 | For backtests and paper mode |
| Lead time | 2 days | From a decision to the change being live |
| Wait before reducing | 28 days | After any change. Adding capacity never waits |
| Spending commitment | $0 a day | Savings Plan spend you owe whatever you run. Fleet cost cannot fall below it |

Set the spending commitment if you have Savings Plans. Without it, savings can look larger than your bill would show.

## Instance catalog

`src/finsight/fleet/data/instance_catalog.csv` lists the sizes FinSight can choose from. Prices are on-demand Linux rates for US East, entered by hand for reference. **Check them against current AWS prices for your region before you rely on the savings.** FinSight uses the ratio between two prices to scale your real cost.

| Column | Meaning |
|---|---|
| `instance_type`, `vcpu`, `memory_gb`, `hourly_usd` | Size and price |
| `interchange_group` | FinSight only moves servers between sizes in the same group |
| `cpu_baseline_pct` | Sustained CPU share for burstable sizes such as `t3`. Leave empty for others |

Servers with a size that is not listed keep their cost and get no suggestions. Restart FinSight after editing the file.

## Import history

The capacity app only reports the last 24 hours, so linked data builds up one day at a time. To backtest now, import a UTF-8 CSV on the Sources page in live mode, up to 50 MB. Each row is one server on one day.

| Column | Required | Meaning |
|---|---|---|
| `resource_id`, `day`, `instance_type` | Yes | Instance ID, date as `YYYY-MM-DD`, and size that day |
| `name`, `service`, `team`, `environment`, `account_id`, `region` | No | Descriptions |
| `role` | No | `db` for a database, otherwise `app`. Databases stay in the same family |
| `cost_usd` | No | Cost for the day |
| `cpu_avg`, `cpu_peak`, `mem_peak` | No | Percentages from 0 to 100. Memory is the share **in use** |
| `ple_min` | No | Lowest page life expectancy, in seconds |
| `active_users` | No | Active users of the service |

```csv
resource_id,day,instance_type,name,service,role,cost_usd,cpu_avg,cpu_peak,mem_peak
i-0123456789abcdef0,2026-01-01,m6a.2xlarge,web-01,web,app,8.29,12,31,44
```

Leave unknown values empty. Do not use 0, which means an idle server. Importing a row again replaces that server and day.
