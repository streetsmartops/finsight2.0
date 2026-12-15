# Runbook

The FinSight app is one process with one SQLite file. It serves the web pages and the API on port 8100.

## Deploy

1. Fill in `.env` as described in [Configuration](CONFIGURATION.md).
2. Start it with Docker:

   ```bash
   docker compose up --build -d live
   ```

   Or without Docker:

   ```bash
   make setup && make app
   ```
3. Check it. The reply should show `"mode":"live"`.

   ```bash
   curl http://localhost:8100/health
   ```
4. Open the page, enter the `API_TOKEN`, and select **Sync now** on Sources.

Before others use it:

- Put it behind HTTPS. The access token is sent with every request, and compose only listens on this computer.
- Everyone shares one token and has the same rights. Use your proxy's sign-in if you need to know who did what.
- Run one copy. SQLite is a single file, so do not scale to several.
- Keep `.env` out of source control. It holds working credentials for both apps, and your Anthropic key if you set one.

## Sync every day

Run the sync once a day, soon after midnight UTC. The capacity app reports the last 24 hours and FinSight saves them as yesterday, so a later run blurs two days together.

```cron
15 0 * * * cd /path/to/FinSight && make sync
```

With Docker:

```cron
15 0 * * * cd /path/to/FinSight && docker compose exec -T live python -m finsight.fleet.sync
```

That time is UTC, so check your server's time zone. The command exits with 1 if either app failed. Alert on that. **A missed day of usage cannot be read later**, although you can import it. Missed cost is filled in for up to 3 days.

Cost app data often arrives hours after midnight. That is expected: later syncs read the last 3 days again.

## Back up and restore

Back up while FinSight is running:

```bash
sqlite3 var/finsight-live.db ".backup 'finsight-backup.db'"
```

To restore, stop FinSight, replace the file, delete any `-wal` and `-shm` files next to it, and start again.

The usage history cannot be rebuilt from the capacity app, so keep backups.

## Upgrade

1. Back up the database.
2. Get the new code.
3. Run `make setup` and restart, or `docker compose up --build -d live`.

## Rotate credentials

Change the value in `.env` and restart. With Docker, run `docker compose up -d live`, because `restart` does not read the file again. People enter the new `API_TOKEN` on their next visit.

## Troubleshoot

Sources shows the last result for each app. `make sync` prints the same.

| Message or symptom | What to do |
|---|---|
| Live mode needs API_TOKEN | Set one of at least 20 characters |
| The cost (or capacity) app rejected the sign-in | Renew `COST_API_TOKEN` or `CAPACITY_SESSION_COOKIE`, then restart |
| Could not reach the … app | Check the address, and that this machine can reach it |
| The … app did not return JSON | The address points to a web page or sign-in proxy, not the app |
| The capacity app returned an error (500) for …/metrics | Its Datadog keys are missing or wrong |
| The capacity app lists no running servers | Refresh its AWS data first |
| Waiting for the capacity app | Cost is read per account, and accounts come from the capacity app. Fix that link first |
| Account … has 1000 or more servers | The cost app returns at most 1000 per account and day. Import that account's cost as CSV |
| Cost only, or Usage only, is high | The apps cover different accounts or days. Check the cost app has loaded that day |
| Memory not reported | The capacity app is not sending `memory_used_pct`. See [Configuration](CONFIGURATION.md). Databases count here when the capacity app has no page life for them |
| Every server says not enough data | Wait for 21 days, or import history |
| … holds demo data (or live data) | Set a different `DATABASE_PATH` for demo and live |
| "Claude's wording was not available" | Read the server log. Usually the key is wrong, Anthropic could not be reached, or the reply failed the number check. The facts shown are still correct |
| The forecast needs 28 days of cost | Wait, or import history |
| Paper mode does not move | It waits two days for cost to settle and needs both cost and usage |
| The page is blank or not found | Run `make setup` to build the web pages |
