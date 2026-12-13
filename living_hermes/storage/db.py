from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from typing import Iterator


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS capability_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint_sha256 TEXT NOT NULL,
    tools_json TEXT NOT NULL,
    detected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS probes (
    probe_id TEXT PRIMARY KEY,
    tool_name TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    recipe_json TEXT NOT NULL,
    cursor_value TEXT,
    status TEXT NOT NULL,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    heal_attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_run_at TEXT,
    next_run_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_items (
    probe_id TEXT NOT NULL,
    item_hash TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (probe_id, item_hash)
);

CREATE TABLE IF NOT EXISTS signals (
    signal_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    channel_id TEXT,
    payload_json TEXT NOT NULL,
    entities_json TEXT NOT NULL,
    gate1_json TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sensor_versions (
    probe TEXT, item TEXT, digest TEXT, revision INTEGER, PRIMARY KEY(probe,item)
);
CREATE TABLE IF NOT EXISTS sensor_jobs (
    tool TEXT PRIMARY KEY, existing TEXT, attempts INTEGER DEFAULT 0, ready REAL, error TEXT
);
CREATE TABLE IF NOT EXISTS sensor_health (
    probe TEXT PRIMARY KEY, success REAL, changed REAL, idle INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sensor_daily (
    day TEXT, probe TEXT, polls INTEGER DEFAULT 0, changes INTEGER DEFAULT 0,
    errors INTEGER DEFAULT 0, PRIMARY KEY(day,probe)
);
CREATE TABLE IF NOT EXISTS goal_monitors (
    channel TEXT, goal TEXT, alias TEXT, keywords TEXT, url TEXT DEFAULT '', digest TEXT DEFAULT '', ready REAL,
    checked REAL, failures INTEGER DEFAULT 0, state TEXT, PRIMARY KEY(channel,goal)
);

CREATE TABLE IF NOT EXISTS living_goals (
    channel TEXT NOT NULL,
    id TEXT NOT NULL,
    topic TEXT NOT NULL,
    progress TEXT NOT NULL,
    previous TEXT NOT NULL DEFAULT '',
    updated REAL NOT NULL,
    signal_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    PRIMARY KEY(channel,id)
);

CREATE TABLE IF NOT EXISTS communication_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,
    sent REAL NOT NULL,
    topic TEXT NOT NULL,
    kind TEXT NOT NULL,
    reaction TEXT,
    responded REAL
);
CREATE INDEX IF NOT EXISTS communication_by_channel ON communication_history(channel,sent);

CREATE TABLE IF NOT EXISTS communication_settings (
    channel TEXT PRIMARY KEY,
    tone TEXT NOT NULL DEFAULT 'natural',
    detail TEXT NOT NULL DEFAULT 'auto',
    pace TEXT NOT NULL DEFAULT 'normal',
    learning INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS reflection_runs (
    day TEXT NOT NULL,
    slot TEXT NOT NULL,
    created REAL NOT NULL,
    scope TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'started',
    loop_id TEXT,
    notes TEXT,
    PRIMARY KEY(day, slot)
);

CREATE TABLE IF NOT EXISTS model_usage (
    day TEXT NOT NULL,
    model TEXT NOT NULL,
    purpose TEXT NOT NULL,
    calls INTEGER NOT NULL,
    tokens INTEGER NOT NULL,
    measured INTEGER NOT NULL,
    PRIMARY KEY(day,model,purpose)
);

CREATE TABLE IF NOT EXISTS event_inbox (
    signal_id TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'pending',
    ready REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    claim TEXT
);
CREATE INDEX IF NOT EXISTS inbox_ready ON event_inbox(state,ready);

CREATE TABLE IF NOT EXISTS message_outbox (
    message_id TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'pending',
    payload TEXT NOT NULL,
    loop_id TEXT,
    channel TEXT,
    urgent INTEGER NOT NULL,
    created REAL NOT NULL,
    ready REAL NOT NULL,
    expires REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    sent REAL
);
CREATE INDEX IF NOT EXISTS outbox_ready ON message_outbox(state,ready);
CREATE INDEX IF NOT EXISTS outbox_loop ON message_outbox(loop_id,state);
CREATE INDEX IF NOT EXISTS outbox_sent ON message_outbox(channel,sent);

CREATE TABLE IF NOT EXISTS planning_queue (
    signal_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    available_at TEXT NOT NULL,
    fallback_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS loop_channels (
    loop_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    PRIMARY KEY(loop_id, channel_id)
);

CREATE TABLE IF NOT EXISTS open_loops (
    loop_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    entities_json TEXT NOT NULL,
    origin_source TEXT NOT NULL,
    origin_channel TEXT,
    due_at TEXT,
    next_check_at TEXT,
    expires_at TEXT,
    status TEXT NOT NULL,
    check_count INTEGER NOT NULL DEFAULT 0,
    last_notified_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_approvals (
    approval_id TEXT PRIMARY KEY,
    loop_id TEXT,
    category TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    jev_confidence REAL NOT NULL,
    channel_id TEXT NOT NULL,
    status TEXT NOT NULL,
    expires_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id TEXT PRIMARY KEY,
    approval_id TEXT,
    mode TEXT NOT NULL,
    category TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    jev_confidence REAL NOT NULL,
    outcome TEXT NOT NULL,
    result_summary TEXT NOT NULL,
    reversal_hint TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preferences (
    pref_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    match_pattern TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    instruction TEXT NOT NULL,
    origin_channel TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channel_activity (
    channel_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    supports_buttons INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS budget_usage (
    date_key TEXT PRIMARY KEY,
    jev_calls INTEGER NOT NULL DEFAULT 0,
    llm_investigations INTEGER NOT NULL DEFAULT 0,
    notifications_sent INTEGER NOT NULL DEFAULT 0,
    autonomous_actions INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS scheduler_leases (
    lease_name TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    channel_id TEXT,
    topic TEXT NOT NULL,
    rendered_text TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_cache (
    cache_key TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    card_text TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def resolve_data_dir(plugin_name: str = "living-hermes") -> Path:
    """Use Hermes profile-aware plugin_data_dir when available, else ~/.hermes/plugin-data."""
    try:
        from plugins.plugin_storage import plugin_data_dir  # type: ignore[import-not-found]

        path = Path(plugin_data_dir(plugin_name))
        path.mkdir(parents=True, exist_ok=True)
        return path
    except ImportError:
        path = Path.home() / ".hermes" / "plugin-data" / plugin_name
        path.mkdir(parents=True, exist_ok=True)
        return path


class DatabaseManager:
    def __init__(self, db_path: Path | None = None, plugin_name: str = "living-hermes") -> None:
        self.plugin_name = plugin_name
        self._db_path = db_path

    def _open_connection(self) -> sqlite3.Connection:
        if self._db_path is None:
            try:
                from plugins.plugin_storage import plugin_db  # type: ignore[import-not-found]

                conn = plugin_db(self.plugin_name)
                conn.row_factory = sqlite3.Row
                return conn
            except ImportError:
                self._db_path = resolve_data_dir(self.plugin_name) / "state.db"

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = self._open_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def acquire_lease(
        self,
        owner: str,
        ttl_seconds: int = 120,
        lease_name: str = "living_tick",
        now: datetime | None = None,
    ) -> bool:
        current = now or datetime.now(timezone.utc)
        expires = current + timedelta(seconds=ttl_seconds)
        conn = self._open_connection()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT owner, expires_at FROM scheduler_leases WHERE lease_name = ?",
                    (lease_name,),
                ).fetchone()
                if row is not None:
                    existing_exp = datetime.fromisoformat(row["expires_at"])
                    if row["owner"] != owner and existing_exp > current:
                        conn.execute("ROLLBACK")
                        return False
                conn.execute(
                    """
                    INSERT INTO scheduler_leases (lease_name, owner, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(lease_name) DO UPDATE SET
                        owner = excluded.owner,
                        expires_at = excluded.expires_at
                    """,
                    (lease_name, owner, expires.isoformat()),
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def release_lease(self, owner: str, lease_name: str = "living_tick") -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM scheduler_leases WHERE lease_name = ? AND owner = ?",
                (lease_name, owner),
            )
