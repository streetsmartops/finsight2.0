"""SQLite storage."""
import json
import sqlite3
import threading
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from finsight.fleet.models import Observation, Policy, Resource

SCHEMA = """
CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY, name TEXT NOT NULL, service TEXT NOT NULL, team TEXT NOT NULL,
    environment TEXT NOT NULL, account_id TEXT NOT NULL, region TEXT NOT NULL, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
    resource_id TEXT NOT NULL, day TEXT NOT NULL, instance_type TEXT NOT NULL,
    cost_usd REAL, cpu_avg REAL, cpu_peak REAL, mem_peak REAL, ple_min REAL, active_users REAL,
    PRIMARY KEY (resource_id, day)
);
CREATE INDEX IF NOT EXISTS observations_day ON observations(day);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY, finished_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    source TEXT NOT NULL, day TEXT NOT NULL, ok INTEGER NOT NULL, servers INTEGER NOT NULL, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS backtests (
    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_positions (
    resource_id TEXT PRIMARY KEY, instance_type TEXT NOT NULL, changed_day TEXT, order_id INTEGER
);
CREATE TABLE IF NOT EXISTS paper_orders (
    id INTEGER PRIMARY KEY, resource_id TEXT NOT NULL, created_day TEXT NOT NULL,
    action TEXT NOT NULL, from_type TEXT NOT NULL, to_type TEXT NOT NULL, reason TEXT NOT NULL,
    evidence TEXT NOT NULL, expected_daily_usd REAL NOT NULL,
    status TEXT NOT NULL, effective_day TEXT
);
CREATE TABLE IF NOT EXISTS paper_marks (
    day TEXT NOT NULL, resource_id TEXT NOT NULL, instance_type TEXT NOT NULL, order_id INTEGER,
    actual_usd REAL NOT NULL, paper_usd REAL NOT NULL,
    actual_short INTEGER NOT NULL, paper_short INTEGER NOT NULL,
    PRIMARY KEY (day, resource_id)
);
"""

OBS_FIELDS = ("instance_type", "cost_usd", "cpu_avg", "cpu_peak", "mem_peak", "ple_min", "active_users")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = str(path)
        # One writer at a time. Reentrant, so a service method can group several steps.
        self.lock = threading.RLock()
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        """Commit on success and roll back on error."""
        conn = sqlite3.connect(self._path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # Settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    def policy(self) -> Policy:
        return Policy(**self.get_setting("policy", {}))

    # Servers and observations
    def save_resources(self, resources: Iterable[Resource]) -> None:
        """Insert or update. Blank incoming values keep what is already stored."""
        with self.connect() as conn:
            conn.executemany(
                """INSERT INTO resources VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(resource_id) DO UPDATE SET
                    name = excluded.name, service = excluded.service, role = excluded.role,
                    team = COALESCE(NULLIF(excluded.team, ''), team),
                    environment = COALESCE(NULLIF(excluded.environment, ''), environment),
                    account_id = COALESCE(NULLIF(excluded.account_id, ''), account_id),
                    region = COALESCE(NULLIF(excluded.region, ''), region)""",
                [(r.resource_id, r.name, r.service, r.team, r.environment, r.account_id, r.region, r.role)
                 for r in resources],
            )

    def save_observations(self, rows: Iterable[Tuple[str, Observation]]) -> None:
        """Merge by server and day, so cost and usage can arrive separately."""
        updates = ", ".join(f"{f} = COALESCE(excluded.{f}, {f})" for f in OBS_FIELDS)
        with self.connect() as conn:
            conn.executemany(
                f"""INSERT INTO observations (resource_id, day, {', '.join(OBS_FIELDS)})
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(resource_id, day) DO UPDATE SET {updates}""",
                [(rid, o.day.isoformat(), *(getattr(o, f) for f in OBS_FIELDS)) for rid, o in rows],
            )

    def resources(self) -> Dict[str, Resource]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM resources ORDER BY service, name").fetchall()
        return {r["resource_id"]: Resource(**dict(r)) for r in rows}

    def fleet(self, start: Optional[date] = None, end: Optional[date] = None) -> List[Tuple[Resource, List[Observation]]]:
        """Servers that have observations between the dates, with those observations in day order."""
        history = defaultdict(list)
        with self.connect() as conn:
            for row in conn.execute(
                "SELECT * FROM observations WHERE day >= ? AND day <= ? ORDER BY day",
                ((start or date.min).isoformat(), (end or date.max).isoformat()),
            ):
                values = dict(row)
                rid = values.pop("resource_id")
                values["day"] = date.fromisoformat(values["day"])
                history[rid].append(Observation(**values))
        return [(r, history[rid]) for rid, r in self.resources().items() if rid in history]

    def day_range(self) -> Tuple[Optional[date], Optional[date]]:
        with self.connect() as conn:
            low, high = conn.execute("SELECT MIN(day), MAX(day) FROM observations").fetchone()
        return (date.fromisoformat(low), date.fromisoformat(high)) if low else (None, None)

    def last_day_with_both(self) -> Optional[date]:
        with self.connect() as conn:
            day = conn.execute(
                "SELECT MAX(day) FROM observations WHERE cost_usd IS NOT NULL AND cpu_peak IS NOT NULL"
            ).fetchone()[0]
        return date.fromisoformat(day) if day else None

    def clear(self, tables: Iterable[str]) -> None:
        with self.connect() as conn:
            for table in tables:
                conn.execute(f"DELETE FROM {table}")
