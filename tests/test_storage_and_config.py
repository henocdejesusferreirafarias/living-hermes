from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from living_hermes.config import LivingHermesConfig
from living_hermes.models import (
    AuditRecord,
    ChannelActivity,
    OpenLoop,
    PendingApproval,
    PreferenceRule,
    ProbeRecipe,
    Signal,
)
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def test_default_config_starts_in_shadow_mode_with_strict_budgets():
    cfg = LivingHermesConfig()
    assert cfg.mode == "shadow"
    assert cfg.jev.max_state_chars == 1500
    assert cfg.budgets.max_jev_calls_per_day == 500
    assert cfg.budgets.max_investigations_per_day == 25
    assert cfg.budgets.max_notifications_per_day == 8
    assert cfg.budgets.urgent_reserved_quota == 2
    assert cfg.autonomy.categories["read_research"].policy == "auto"
    assert cfg.autonomy.categories["destructive"].policy == "deny"
    assert cfg.delivery.routing_strategy == "last_active"


def test_sqlite_schema_and_wal_mode(tmp_db: DatabaseManager):
    with tmp_db.connect() as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
    assert mode.lower() == "wal"
    expected = {
        "capability_snapshots",
        "probes",
        "seen_items",
        "signals",
        "open_loops",
        "pending_approvals",
        "audit_log",
        "preferences",
        "channel_activity",
        "budget_usage",
        "scheduler_leases",
        "shadow_events",
        "memory_cache",
    }
    assert expected.issubset(tables)


def test_lease_lock_prevents_concurrent_ticks(tmp_db: DatabaseManager):
    assert tmp_db.acquire_lease("worker-a", ttl_seconds=60) is True
    assert tmp_db.acquire_lease("worker-b", ttl_seconds=60) is False
    tmp_db.release_lease("worker-a")
    assert tmp_db.acquire_lease("worker-b", ttl_seconds=60) is True


def test_repositories_roundtrip_core_entities(repo: StorageRepository):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)

    loop = OpenLoop(
        loop_id="loop-detran",
        topic="Concurso DETRAN-MA edital",
        kind="web_watch",
        summary="Aguardando publicação do edital DETRAN-MA",
        entities=["DETRAN-MA", "São Bento"],
        origin_source="conversation",
        origin_channel="telegram:123",
        next_check_at=now,
    )
    repo.upsert_loop(loop)
    loaded = repo.get_loop("loop-detran")
    assert loaded is not None
    assert loaded.topic == "Concurso DETRAN-MA edital"
    assert loaded.entities == ["DETRAN-MA", "São Bento"]

    repo.touch_channel(
        ChannelActivity(
            channel_id="whatsapp:5598",
            platform="whatsapp",
            last_seen_at=now,
            supports_buttons=False,
        )
    )
    latest = repo.get_last_active_channel()
    assert latest is not None
    assert latest.channel_id == "whatsapp:5598"

    usage = repo.increment_budget("2026-12-06", jev_calls=2, notifications_sent=1)
    assert usage["jev_calls"] == 2
    assert usage["notifications_sent"] == 1

    repo.add_preference(
        PreferenceRule(
            pref_id="pref-1",
            scope="sender",
            match_pattern="promo@shop.com",
            rule_type="mute",
            instruction="Ignore promotional emails from shop.com",
            origin_channel="telegram:123",
            created_at=now,
        )
    )
    assert len(repo.list_preferences()) == 1

    repo.append_audit(
        AuditRecord(
            audit_id="aud-1",
            mode="live",
            category="internal_notes",
            tool_name="notes_append",
            args={"title": "DETRAN"},
            jev_confidence=0.94,
            outcome="executed",
            result_summary="Appended note",
            reversal_hint="Delete note entry DETRAN",
            created_at=now,
        )
    )
    assert len(repo.list_audit_log(limit=10)) == 1
