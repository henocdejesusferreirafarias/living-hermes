from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from living_hermes.models import (
    AuditRecord,
    ChannelActivity,
    Gate1Decision,
    OpenLoop,
    PendingApproval,
    PreferenceRule,
    ProbeRecipe,
    ProbeRecord,
    Signal,
)
from living_hermes.storage.db import DatabaseManager


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _parse_dt(val: str | None) -> datetime | None:
    return datetime.fromisoformat(val) if val else None


class StorageRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # --- Capability Snapshots ---
    def get_latest_capability_snapshot(self) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT fingerprint_sha256, tools_json, detected_at FROM capability_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return {
            "fingerprint_sha256": row["fingerprint_sha256"],
            "tools": json.loads(row["tools_json"]),
            "detected_at": row["detected_at"],
        }

    def save_capability_snapshot(
        self, fingerprint: str, tools: dict[str, Any], detected_at: datetime | None = None
    ) -> None:
        ts = (detected_at or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO capability_snapshots (fingerprint_sha256, tools_json, detected_at) VALUES (?, ?, ?)",
                (fingerprint, json.dumps(tools, sort_keys=True), ts),
            )

    # --- Probes & Seen Items ---
    def upsert_probe(self, record: ProbeRecord) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO probes (
                    probe_id, tool_name, source_kind, recipe_json, cursor_value,
                    status, consecutive_failures, heal_attempts, last_error,
                    last_run_at, next_run_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(probe_id) DO UPDATE SET
                    tool_name = excluded.tool_name,
                    source_kind = excluded.source_kind,
                    recipe_json = excluded.recipe_json,
                    cursor_value = excluded.cursor_value,
                    status = excluded.status,
                    consecutive_failures = excluded.consecutive_failures,
                    heal_attempts = excluded.heal_attempts,
                    last_error = excluded.last_error,
                    last_run_at = excluded.last_run_at,
                    next_run_at = excluded.next_run_at,
                    updated_at = excluded.updated_at
                """,
                (
                    record.probe_id,
                    record.tool_name,
                    record.source_kind,
                    record.recipe.model_dump_json(),
                    record.cursor_value,
                    record.status,
                    record.consecutive_failures,
                    record.heal_attempts,
                    record.last_error,
                    _iso(record.last_run_at),
                    _iso(record.next_run_at),
                    record.updated_at.isoformat(),
                ),
            )

    def _row_to_probe(self, row: Any) -> ProbeRecord:
        return ProbeRecord(
            probe_id=row["probe_id"],
            tool_name=row["tool_name"],
            source_kind=row["source_kind"],
            recipe=ProbeRecipe.model_validate_json(row["recipe_json"]),
            cursor_value=row["cursor_value"],
            status=row["status"],
            consecutive_failures=row["consecutive_failures"],
            heal_attempts=row["heal_attempts"],
            last_error=row["last_error"],
            last_run_at=_parse_dt(row["last_run_at"]),
            next_run_at=_parse_dt(row["next_run_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def list_probes(self, status: str | None = None) -> list[ProbeRecord]:
        with self.db.connect() as conn:
            if status:
                rows = conn.execute("SELECT * FROM probes WHERE status = ?", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM probes").fetchall()
        return [self._row_to_probe(r) for r in rows]

    def get_probe(self, probe_id: str) -> ProbeRecord | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM probes WHERE probe_id = ?", (probe_id,)).fetchone()
        return self._row_to_probe(row) if row else None

    def enqueue_signal(self, signal: Signal, seen=None, version=None) -> bool:
        """Record source deduplication, signal and pending work in one transaction."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if version and seen:
                previous = conn.execute("SELECT digest,revision FROM sensor_versions WHERE probe=? AND item=?",
                                        seen).fetchone()
                if previous and previous[0] == version:
                    return False
                rev = previous[1]+1 if previous else 1
                conn.execute("INSERT OR REPLACE INTO sensor_versions VALUES(?,?,?,?)", (*seen, version, rev))
                if previous:
                    signal.signal_id += f"-v{rev}"
                    signal.metadata["change"] = "updated"
                    seen = None
                # On migration the first sight of an already-seen ID only seeds the baseline.
            if seen and not conn.execute(
                "INSERT OR IGNORE INTO seen_items(probe_id,item_hash,first_seen_at) VALUES(?,?,?)",
                (*seen, signal.created_at.isoformat()),
            ).rowcount:
                return False
            if not conn.execute(
                "INSERT OR IGNORE INTO event_inbox(signal_id,ready) VALUES(?,?)",
                (signal.signal_id, signal.created_at.timestamp()),
            ).rowcount:
                return False
            conn.execute(
                "INSERT OR IGNORE INTO signals(signal_id,source,kind,channel_id,payload_json,"
                "entities_json,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (signal.signal_id, signal.source, signal.kind, signal.channel_id,
                 signal.model_dump_json(), json.dumps(signal.entities), "new", signal.created_at.isoformat()),
            )
            return True

    def save_signal(self, signal: Signal, gate1: Gate1Decision | None = None, status: str = "new") -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO signals (
                    signal_id, source, kind, channel_id, payload_json,
                    entities_json, gate1_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO UPDATE SET
                    gate1_json = excluded.gate1_json,
                    status = excluded.status
                """,
                (
                    signal.signal_id,
                    signal.source,
                    signal.kind,
                    signal.channel_id,
                    signal.model_dump_json(),
                    json.dumps(signal.entities),
                    gate1.model_dump_json() if gate1 else None,
                    status,
                    signal.created_at.isoformat(),
                ),
            )

    # --- Open Loops ---
    def upsert_loop(self, loop: OpenLoop) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO open_loops (
                    loop_id, topic, kind, summary, entities_json,
                    origin_source, origin_channel, due_at, next_check_at,
                    expires_at, status, check_count, last_notified_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(loop_id) DO UPDATE SET
                    topic = excluded.topic,
                    kind = excluded.kind,
                    summary = excluded.summary,
                    entities_json = excluded.entities_json,
                    due_at = excluded.due_at,
                    next_check_at = excluded.next_check_at,
                    expires_at = excluded.expires_at,
                    status = excluded.status,
                    check_count = excluded.check_count,
                    last_notified_at = excluded.last_notified_at,
                    updated_at = excluded.updated_at
                """,
                (
                    loop.loop_id,
                    loop.topic,
                    loop.kind,
                    loop.summary,
                    json.dumps(loop.entities),
                    loop.origin_source,
                    loop.origin_channel,
                    _iso(loop.due_at),
                    _iso(loop.next_check_at),
                    _iso(loop.expires_at),
                    loop.status,
                    loop.check_count,
                    _iso(loop.last_notified_at),
                    loop.updated_at.isoformat(),
                ),
            )

    def _row_to_loop(self, row: Any) -> OpenLoop:
        return OpenLoop(
            loop_id=row["loop_id"],
            topic=row["topic"],
            kind=row["kind"],
            summary=row["summary"],
            entities=json.loads(row["entities_json"]),
            origin_source=row["origin_source"],
            origin_channel=row["origin_channel"],
            due_at=_parse_dt(row["due_at"]),
            next_check_at=_parse_dt(row["next_check_at"]),
            expires_at=_parse_dt(row["expires_at"]),
            status=row["status"],
            check_count=row["check_count"],
            last_notified_at=_parse_dt(row["last_notified_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def get_loop(self, loop_id: str) -> OpenLoop | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM open_loops WHERE loop_id = ?", (loop_id,)).fetchone()
        return self._row_to_loop(row) if row else None

    def list_loops(self, status: str | None = "open") -> list[OpenLoop]:
        with self.db.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM open_loops WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM open_loops ORDER BY updated_at DESC").fetchall()
        return [self._row_to_loop(r) for r in rows]

    # --- Pending Approvals ---
    def save_approval(self, approval: PendingApproval) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_approvals (
                    approval_id, loop_id, category, tool_name, args_json,
                    summary, jev_confidence, channel_id, status, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(approval_id) DO UPDATE SET
                    status = excluded.status
                """,
                (
                    approval.approval_id,
                    approval.loop_id,
                    approval.category,
                    approval.tool_name,
                    json.dumps(approval.args),
                    approval.summary,
                    approval.jev_confidence,
                    approval.channel_id,
                    approval.status,
                    _iso(approval.expires_at),
                    approval.created_at.isoformat(),
                ),
            )

    def _row_to_approval(self, row: Any) -> PendingApproval:
        return PendingApproval(
            approval_id=row["approval_id"],
            loop_id=row["loop_id"],
            category=row["category"],
            tool_name=row["tool_name"],
            args=json.loads(row["args_json"]),
            summary=row["summary"],
            jev_confidence=row["jev_confidence"],
            channel_id=row["channel_id"],
            status=row["status"],
            expires_at=_parse_dt(row["expires_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def get_approval(self, approval_id: str) -> PendingApproval | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
        return self._row_to_approval(row) if row else None

    def in_channel(self, loop, channel):
        if not channel:
            return False
        if loop.origin_channel == channel:
            return True
        with self.db.connect() as conn:
            return bool(conn.execute(
                "SELECT 1 FROM loop_channels WHERE loop_id=? AND channel_id=?",
                (loop.loop_id, channel),
            ).fetchone())

    def record_delivery(self, loop_id, channels, now):
        with self.db.connect() as conn:
            conn.executemany("INSERT OR IGNORE INTO loop_channels VALUES (?,?)",
                             [(loop_id, cid) for cid in channels])
            conn.execute("UPDATE open_loops SET last_notified_at=?, updated_at=? WHERE loop_id=?",
                         (now.isoformat(), now.isoformat(), loop_id))

    def decide_approval(self, approval_id, channel, approve, now):
        """Claim once, including when two gateway callbacks arrive together."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id=? AND status='pending'",
                (approval_id,),
            ).fetchone()
            if not row:
                return None
            item = self._row_to_approval(row)
            if item.expires_at and item.expires_at <= now:
                item.status = "expired"
            elif not channel or item.channel_id != channel:
                return None
            else:
                item.status = "approved" if approve else "rejected"
            changed = conn.execute(
                "UPDATE pending_approvals SET status=? WHERE approval_id=? AND status='pending'",
                (item.status, approval_id),
            )
            return item if changed.rowcount == 1 else None

    def list_pending_approvals(self, now: datetime | None = None) -> list[PendingApproval]:
        current = now or datetime.now(timezone.utc)
        active: list[PendingApproval] = []
        expired_ids: list[str] = []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_approvals WHERE status = 'pending' ORDER BY created_at DESC"
            ).fetchall()
            for r in rows:
                apr = self._row_to_approval(r)
                if apr.expires_at is not None and apr.expires_at <= current:
                    expired_ids.append(apr.approval_id)
                else:
                    active.append(apr)
            if expired_ids:
                conn.executemany(
                    "UPDATE pending_approvals SET status = 'expired' WHERE approval_id = ? AND status='pending'",
                    [(aid,) for aid in expired_ids],
                )
        return active

    # --- Audit Log ---
    def append_audit(self, record: AuditRecord) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (
                    audit_id, approval_id, mode, category, tool_name,
                    args_json, jev_confidence, outcome, result_summary,
                    reversal_hint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.audit_id,
                    record.approval_id,
                    record.mode,
                    record.category,
                    record.tool_name,
                    json.dumps(record.args),
                    record.jev_confidence,
                    record.outcome,
                    record.result_summary,
                    record.reversal_hint,
                    record.created_at.isoformat(),
                ),
            )

    def list_audit_log(self, limit: int = 50) -> list[AuditRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            AuditRecord(
                audit_id=r["audit_id"],
                approval_id=r["approval_id"],
                mode=r["mode"],
                category=r["category"],
                tool_name=r["tool_name"],
                args=json.loads(r["args_json"]),
                jev_confidence=r["jev_confidence"],
                outcome=r["outcome"],
                result_summary=r["result_summary"],
                reversal_hint=r["reversal_hint"],
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]

    # --- Preferences ---
    def add_preference(self, pref: PreferenceRule) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO preferences (
                    pref_id, scope, match_pattern, rule_type, instruction, origin_channel, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pref.pref_id,
                    pref.scope,
                    pref.match_pattern,
                    pref.rule_type,
                    pref.instruction,
                    pref.origin_channel,
                    pref.created_at.isoformat(),
                ),
            )

    def list_preferences(self) -> list[PreferenceRule]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM preferences ORDER BY created_at DESC").fetchall()
        return [
            PreferenceRule(
                pref_id=r["pref_id"],
                scope=r["scope"],
                match_pattern=r["match_pattern"],
                rule_type=r["rule_type"],
                instruction=r["instruction"],
                origin_channel=r["origin_channel"],
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]

    # --- Channels ---
    def touch_channel(self, activity: ChannelActivity) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO channel_activity (channel_id, platform, last_seen_at, supports_buttons, metadata_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    platform = excluded.platform,
                    last_seen_at = excluded.last_seen_at,
                    supports_buttons = excluded.supports_buttons,
                    metadata_json = excluded.metadata_json
                """,
                (
                    activity.channel_id,
                    activity.platform,
                    activity.last_seen_at.isoformat(),
                    1 if activity.supports_buttons else 0,
                    json.dumps(activity.metadata),
                ),
            )

    def get_last_active_channel(self) -> ChannelActivity | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM channel_activity ORDER BY last_seen_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return ChannelActivity(
            channel_id=row["channel_id"],
            platform=row["platform"],
            last_seen_at=datetime.fromisoformat(row["last_seen_at"]),
            supports_buttons=bool(row["supports_buttons"]),
            metadata=json.loads(row["metadata_json"]),
        )

    def list_channels(self) -> list[ChannelActivity]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM channel_activity ORDER BY last_seen_at DESC"
            ).fetchall()
        return [
            ChannelActivity(
                channel_id=r["channel_id"],
                platform=r["platform"],
                last_seen_at=datetime.fromisoformat(r["last_seen_at"]),
                supports_buttons=bool(r["supports_buttons"]),
                metadata=json.loads(r["metadata_json"]),
            )
            for r in rows
        ]

    # --- Budgets ---
    def get_budget(self, date_key: str) -> dict[str, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM budget_usage WHERE date_key = ?", (date_key,)
            ).fetchone()
        if row is None:
            return {
                "jev_calls": 0,
                "llm_investigations": 0,
                "notifications_sent": 0,
                "autonomous_actions": 0,
            }
        return {
            "jev_calls": row["jev_calls"],
            "llm_investigations": row["llm_investigations"],
            "notifications_sent": row["notifications_sent"],
            "autonomous_actions": row["autonomous_actions"],
        }

    def increment_budget(
        self,
        date_key: str,
        jev_calls: int = 0,
        llm_investigations: int = 0,
        notifications_sent: int = 0,
        autonomous_actions: int = 0,
    ) -> dict[str, int]:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO budget_usage (date_key, jev_calls, llm_investigations, notifications_sent, autonomous_actions)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(date_key) DO UPDATE SET
                    jev_calls = budget_usage.jev_calls + excluded.jev_calls,
                    llm_investigations = budget_usage.llm_investigations + excluded.llm_investigations,
                    notifications_sent = budget_usage.notifications_sent + excluded.notifications_sent,
                    autonomous_actions = budget_usage.autonomous_actions + excluded.autonomous_actions
                """,
                (date_key, jev_calls, llm_investigations, notifications_sent, autonomous_actions),
            )
        return self.get_budget(date_key)

    # --- Shadow Events & Memory Cache ---
    def record_shadow_event(
        self,
        event_id: str,
        event_type: str,
        channel_id: str | None,
        topic: str,
        rendered_text: str,
        metadata: dict[str, Any],
        created_at: datetime | None = None,
    ) -> None:
        ts = (created_at or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO shadow_events (event_id, event_type, channel_id, topic, rendered_text, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (event_id, event_type, channel_id, topic, rendered_text, json.dumps(metadata), ts),
            )

    def list_shadow_events(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM shadow_events ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "event_id": r["event_id"],
                "event_type": r["event_type"],
                "channel_id": r["channel_id"],
                "topic": r["topic"],
                "rendered_text": r["rendered_text"],
                "metadata": json.loads(r["metadata_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def get_memory_card(self, cache_key: str = "user_card") -> dict[str, str] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT content_hash, card_text, updated_at FROM memory_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        return {
            "content_hash": row["content_hash"],
            "card_text": row["card_text"],
            "updated_at": row["updated_at"],
        }

    def save_memory_card(
        self, content_hash: str, card_text: str, cache_key: str = "user_card", updated_at: datetime | None = None
    ) -> None:
        ts = (updated_at or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO memory_cache (cache_key, content_hash, card_text, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (cache_key, content_hash, card_text, ts),
            )

    # --- Runtime Settings ---
    def get_runtime_setting(self, key: str) -> Any | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM runtime_settings WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["value_json"])

    def set_runtime_setting(self, key: str, value: Any, now: datetime | None = None) -> None:
        ts = (now or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), ts),
            )

    def list_runtime_settings(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM runtime_settings").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}
