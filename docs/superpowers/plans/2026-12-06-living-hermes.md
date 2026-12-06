# Living Hermes (`living-hermes`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `living-hermes`, a Hermes Agent v0.22+ catalog-compliant always-on proactivity and configurable autonomy plugin powered by LLM-compiled deterministic probes, a Jev (TypeSafe AI System One) decision layer with strict context packing, a Dots-style System 2 investigator, and omnichannel gateway learning/delivery.

**Architecture:** Three cognitive layers — Layer 0 discovers Hermes MCPs/tools dynamically (even after setup), compiles read-only declarative probe recipes once, polls deltas with 0 LLM tokens, and merges them with cross-channel conversation hooks into a unified `SignalBus` and `OpenLoopManager` backed by Hermes's native memory. Layer 1 packs compact, budget-capped context (`<= 1500` chars) for Jev (`typesafe-sdk`) to run fast calibrated triage (Gate 1) and autonomy/delivery policy gating (Gate 2) with pluggable fallback. Layer 2 wakes the Hermes Investigator only on high-signal items, synthesizes Dots-style findings with explicit uncertainty and self-follow-ups, executes authorized actions with immutable audit logs, and delivers/learns across every connected Hermes channel.

**Tech Stack:** Python >=3.11, Pydantic v2, PyYAML, SQLite (WAL mode via Hermes `plugin_db`), `typesafe-sdk` (optional runtime dependency with graceful fallback), `pytest`.

## Global Constraints

- Plugin identifier: `living-hermes` ("Living Hermes"), version `"0.1.0"`, `requires_hermes: ">=0.22.0"`.
- Must pass Hermes Plugin Catalog compliance: `plugin.yaml` declarations (`provides_tools`, `provides_hooks`, `provides_commands`, `config_schema`, `requires_env`) MUST match `register(ctx)` registrations 1-to-1.
- Official Hermes plugin API only: `ctx.register_tool`, `ctx.register_hook` (`on_session_start`, `on_session_end`, `pre_llm_call`, `post_llm_call`, `post_tool_call`), `ctx.register_command`, `ctx.register_cli_command`.
- Persistent state MUST use `plugin_data_dir("living-hermes")` and `plugin_db("living-hermes")` (with standalone fallback for local tests), never the plugin install directory.
- Compiled probes MUST be strictly declarative YAML/JSON recipes targeting read-only tools — never `eval`, `exec`, or arbitrary generated code.
- Every Jev `system_one` call MUST pass through `ContextPacker` with an enforced hard character cap (`jev_max_state_chars`, default `1500`).
- Default mode on fresh install is `shadow` (never sends unsolicited live notifications or executes side-effect actions in `shadow` mode).
- Channel-agnostic: observes, learns from, and routes deliveries across all Hermes channels (Telegram, WhatsApp, Discord, Slack, Signal, Matrix, CLI, Desktop).
- Local test runner on Windows: `python -m pytest`.

---

## File Structure Map

| File | Responsibility |
|---|---|
| `pyproject.toml`, `.gitignore` | Package metadata, dependencies, pytest config |
| `plugin.yaml`, `__init__.py` | Hermes Catalog manifest and `register(ctx)` entry point |
| `living_hermes/config.py` | Pydantic config matching `plugin.yaml` `config_schema` |
| `living_hermes/models.py` | Domain models (`Signal`, `OpenLoop`, `ProbeRecipe`, `Gate1Decision`, `Gate2Decision`, `InvestigationResult`, `ActionProposal`, `PendingApproval`, `AuditRecord`, `PreferenceRule`, `ChannelActivity`) |
| `living_hermes/storage/db.py` | Profile-scoped SQLite WAL connection, schema migration, and lease lock |
| `living_hermes/storage/repositories.py` | CRUD repositories for all 10 tables |
| `living_hermes/capability_watcher/watcher.py` | SHA-256 tool registry fingerprinting and dynamic add/remove drift detection |
| `living_hermes/probes/schema.py` | Declarative `ProbeRecipe` validation & read-only safety checks |
| `living_hermes/probes/entities.py` | Deterministic regex/date/currency/domain/location extractor |
| `living_hermes/probes/compiler.py` | One-shot LLM probe compiler + live dry-run validator + auto-heal recompiler |
| `living_hermes/probes/runner.py` | Zero-LLM deterministic poller, cursor persistence, dedupe, auth-error & circuit breaker handling |
| `living_hermes/signals/bus.py` | Unified `SignalBus` normalizing probe deltas, chat turns, and due-loop triggers |
| `living_hermes/loops/manager.py` | Cross-source Open Loop lifecycle, deterministic top-K matching, due checks |
| `living_hermes/memory_bridge/bridge.py` | Native Hermes/Holographic memory reader + cached <=250-char `user_card` |
| `living_hermes/decision/engine.py` | `DecisionEngine` protocol & decision helper types |
| `living_hermes/decision/context_packer.py` | Hard-budget `ContextPacker` for Gate 1 and Gate 2 Jev payloads |
| `living_hermes/decision/jev_engine.py` | `JevDecisionEngine` wrapping `typesafe-sdk` (`Choice`, `Score`, `Noul`) |
| `living_hermes/decision/fallback_engine.py` | Pluggable fallback engine + 3-error / 5-min circuit breaker |
| `living_hermes/decision/policy_gate.py` | Configurable per-category autonomy & confidence policy gate |
| `living_hermes/investigator/runner.py` | System 2 bounded multi-step investigator using Hermes tools & memory |
| `living_hermes/investigator/formatter.py` | Dots-style synthesis contract & natural prose renderer |
| `living_hermes/investigator/executor.py` | Safe action executor + immutable `audit_log` writer |
| `living_hermes/delivery/router.py` | Omnichannel outbound router (last_active, urgency overrides, quiet hours, cooldown, shadow log) |
| `living_hermes/delivery/feedback.py` | Cross-channel reply/approval/mute/resolve interpreter |
| `living_hermes/scheduler.py` | Idempotent background tick orchestrator connecting Layers 0, 1, and 2 |
| `living_hermes/commands.py` | `/living` slash command handler and `hermes living` CLI subcommands |
| `README.md` | User & VPS installation/validation guide |

---

### Task 1: Project Packaging, Domain Models, Config & Profile-Scoped SQLite Storage

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `living_hermes/__init__.py`
- Create: `living_hermes/config.py`
- Create: `living_hermes/models.py`
- Create: `living_hermes/storage/__init__.py`
- Create: `living_hermes/storage/db.py`
- Create: `living_hermes/storage/repositories.py`
- Test: `tests/conftest.py`
- Test: `tests/test_storage_and_config.py`

**Interfaces:**
- Consumes: Python stdlib (`sqlite3`, `json`, `datetime`, `pathlib`), `pydantic>=2.7`, `pyyaml>=6.0`, optional `plugins.plugin_storage` (`plugin_data_dir`, `plugin_db`).
- Produces:
  - `LivingHermesConfig`, `AutonomyCategoryConfig`, `AutonomyConfig`, `DeliveryRoutingConfig`, `BudgetConfig`, `JevConfig`
  - `Signal`, `OpenLoop`, `ProbeRecipe`, `ProbeRecord`, `Gate1Decision`, `Gate2Decision`, `ActionProposal`, `InvestigationResult`, `PendingApproval`, `AuditRecord`, `PreferenceRule`, `ChannelActivity`
  - `DatabaseManager(db_path: Path | None = None, plugin_name: str = "living-hermes")` with `.connect()`, `.init_schema()`, `.acquire_lease(owner, ttl_seconds)`, `.release_lease(owner)`
  - `StorageRepository(db: DatabaseManager)` with typed CRUD methods for all 10 tables.

- [ ] **Step 1: Create `pyproject.toml`, `.gitignore`, and ensure `pytest` is available (`python -m pip install pytest` or `uv pip install --system pytest`)**

```toml
# pyproject.toml
[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = "living-hermes"
version = "0.1.0"
description = "Always-on proactivity and configurable autonomy plugin for Hermes Agent powered by Jev decision models and compiled deterministic probes."
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.7.0",
    "pyyaml>=6.0.1",
]

[project.optional-dependencies]
jev = ["typesafe-sdk>=0.1.0"]
dev = ["pytest>=8.0.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
```

```gitignore
# .gitignore
__pycache__/
*.py[cod]
.pytest_cache/
*.egg-info/
dist/
build/
.venv/
*.db
*.db-wal
*.db-shm
```

- [ ] **Step 2: Write the failing test `tests/conftest.py` and `tests/test_storage_and_config.py`**

```python
# tests/conftest.py
from __future__ import annotations

from pathlib import Path
import pytest

from living_hermes.config import LivingHermesConfig
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


@pytest.fixture
def tmp_db(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(db_path=tmp_path / "living_hermes.db")
    db.init_schema()
    return db


@pytest.fixture
def repo(tmp_db: DatabaseManager) -> StorageRepository:
    return StorageRepository(tmp_db)


@pytest.fixture
def default_config() -> LivingHermesConfig:
    return LivingHermesConfig()
```

```python
# tests/test_storage_and_config.py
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
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m pytest tests/test_storage_and_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes'`

- [ ] **Step 4: Implement `living_hermes/__init__.py`, `config.py`, `models.py`, `storage/db.py`, `storage/repositories.py`**

```python
# living_hermes/__init__.py
"""Living Hermes — Always-on proactivity and configurable autonomy for Hermes Agent."""

__version__ = "0.1.0"
```

```python
# living_hermes/config.py
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class AutonomyCategoryConfig(BaseModel):
    policy: Literal["auto", "ask", "deny"] = "ask"
    min_confidence: float = Field(default=0.90, ge=0.0, le=1.0)


def _default_categories() -> dict[str, AutonomyCategoryConfig]:
    return {
        "read_research": AutonomyCategoryConfig(policy="auto", min_confidence=0.60),
        "internal_notes": AutonomyCategoryConfig(policy="auto", min_confidence=0.85),
        "draft_reply": AutonomyCategoryConfig(policy="ask", min_confidence=0.90),
        "inbox_triage": AutonomyCategoryConfig(policy="ask", min_confidence=0.92),
        "git_issue_pr": AutonomyCategoryConfig(policy="ask", min_confidence=0.92),
        "external_send": AutonomyCategoryConfig(policy="ask", min_confidence=0.97),
        "destructive": AutonomyCategoryConfig(policy="deny", min_confidence=1.0),
    }


class AutonomyConfig(BaseModel):
    default_policy: Literal["auto", "ask", "deny"] = "ask"
    allow_irreversible_override: bool = False
    categories: dict[str, AutonomyCategoryConfig] = Field(default_factory=_default_categories)


class JevConfig(BaseModel):
    enabled: bool = True
    api_key_env: str = "TYPESAFE_API_KEY"
    max_state_chars: int = Field(default=1500, ge=400, le=8000)
    timeout_seconds: float = Field(default=8.0, gt=0.5, le=60.0)
    circuit_breaker_threshold: int = Field(default=3, ge=1)
    circuit_breaker_cooldown_seconds: int = Field(default=300, ge=30)


class BudgetConfig(BaseModel):
    max_jev_calls_per_day: int = Field(default=500, ge=1)
    max_investigations_per_day: int = Field(default=25, ge=1)
    max_notifications_per_day: int = Field(default=8, ge=1)
    urgent_reserved_quota: int = Field(default=2, ge=0)
    max_investigation_steps: int = Field(default=6, ge=1, le=20)
    investigation_timeout_seconds: float = Field(default=90.0, ge=5.0)


class DeliveryRoutingConfig(BaseModel):
    routing_strategy: Literal["last_active", "pinned", "broadcast"] = "last_active"
    pinned_channel: str | None = None
    urgent_channels: list[str] = Field(default_factory=list)
    broadcast_channels: list[str] = Field(default_factory=list)
    timezone: str = "America/Sao_Paulo"
    quiet_hours_start: str = "22:30"
    quiet_hours_end: str = "07:30"
    urgent_bypasses_quiet_hours: bool = True
    min_hours_between_topic_messages: float = Field(default=12.0, ge=0.0)


class LivingHermesConfig(BaseModel):
    mode: Literal["shadow", "live"] = "shadow"
    paused: bool = False
    tick_interval_seconds: int = Field(default=60, ge=10)
    capability_scan_interval_seconds: int = Field(default=900, ge=60)
    whitelisted_probe_tools: list[str] = Field(default_factory=list)
    jev: JevConfig = Field(default_factory=JevConfig)
    budgets: BudgetConfig = Field(default_factory=BudgetConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    delivery: DeliveryRoutingConfig = Field(default_factory=DeliveryRoutingConfig)
```

```python
# living_hermes/models.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


SourceKind = Literal["email", "calendar", "repo", "tasks", "feed", "conversation", "loop_due", "custom"]
LoopKind = Literal["none", "web_watch", "deadline", "event_prep", "follow_up", "price_watch", "custom"]
LoopStatus = Literal["open", "snoozed", "resolved", "expired"]
UrgencyLevel = Literal["ignore", "defer", "investigate_now", "urgent_interrupt"]
ActionRisk = Literal["read_only", "low_risk_internal", "external_reversible", "high_risk_irreversible"]
ProbeStatus = Literal["active", "paused_missing_tool", "paused_auth_error", "healing", "disabled_error"]


class ProbeFieldMap(BaseModel):
    id: str
    title: str
    body: str = ""
    actor: str = ""
    timestamp: str = ""
    url: str = ""


class ProbeRecipe(BaseModel):
    probe_id: str
    tool_name: str
    source_kind: SourceKind = "custom"
    args_template: dict[str, Any] = Field(default_factory=dict)
    items_path: str = ""
    field_map: ProbeFieldMap
    cursor_strategy: Literal["timestamp", "opaque_token", "id_set"] = "timestamp"
    cursor_response_path: str = ""
    poll_interval_seconds: int = Field(default=300, ge=60, le=86400)


class ProbeRecord(BaseModel):
    probe_id: str
    tool_name: str
    source_kind: SourceKind
    recipe: ProbeRecipe
    cursor_value: str | None = None
    status: ProbeStatus = "active"
    consecutive_failures: int = 0
    heal_attempts: int = 0
    last_error: str | None = None
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class Signal(BaseModel):
    signal_id: str
    source: str
    kind: SourceKind
    channel_id: str | None = None
    actor: str = ""
    title: str = ""
    body: str = ""
    url: str = ""
    entities: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class OpenLoop(BaseModel):
    loop_id: str
    topic: str
    kind: LoopKind = "follow_up"
    summary: str = ""
    entities: list[str] = Field(default_factory=list)
    origin_source: str = "conversation"
    origin_channel: str | None = None
    due_at: datetime | None = None
    next_check_at: datetime | None = None
    expires_at: datetime | None = None
    status: LoopStatus = "open"
    check_count: int = 0
    last_notified_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class Gate1Decision(BaseModel):
    creates_or_updates_loop: bool
    loop_kind: LoopKind = "none"
    worth_investigating: bool
    relevance: float = Field(ge=0.0, le=1.0)
    urgency: UrgencyLevel
    engine_used: str = "jev"
    raw_probabilities: dict[str, float] = Field(default_factory=dict)


class ActionProposal(BaseModel):
    category: str
    tool_name: str
    target: str
    args: dict[str, Any] = Field(default_factory=dict)
    reversible: bool = True
    summary: str = ""


class Gate2Decision(BaseModel):
    should_notify_now: bool
    notification_value: float = Field(ge=0.0, le=1.0)
    action_risk: ActionRisk = "read_only"
    auto_execute_safe: bool = False
    auto_execute_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    engine_used: str = "jev"


class InvestigationResult(BaseModel):
    signal_id: str
    loop_id: str | None = None
    topic: str
    summary: str
    facts: list[str] = Field(default_factory=list)
    links: list[dict[str, str]] = Field(default_factory=list)
    unconfirmed_gaps: list[str] = Field(default_factory=list)
    recommended_next_step: str = ""
    opt_out_hint: str = ""
    next_check_at: datetime | None = None
    proposed_action: ActionProposal | None = None
    has_deadline: bool = False
    steps_taken: int = 0


class PendingApproval(BaseModel):
    approval_id: str
    loop_id: str | None = None
    category: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    summary: str
    jev_confidence: float
    channel_id: str
    status: Literal["pending", "approved", "rejected", "expired"] = "pending"
    expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)


class AuditRecord(BaseModel):
    audit_id: str
    approval_id: str | None = None
    mode: Literal["shadow", "live"]
    category: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    jev_confidence: float
    outcome: Literal["executed", "failed", "shadow_logged", "rejected"]
    result_summary: str
    reversal_hint: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class PreferenceRule(BaseModel):
    pref_id: str
    scope: Literal["sender", "topic", "source", "category", "global"]
    match_pattern: str
    rule_type: Literal["mute", "prioritize", "autonomy_hint", "fact"]
    instruction: str
    origin_channel: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ChannelActivity(BaseModel):
    channel_id: str
    platform: str
    last_seen_at: datetime = Field(default_factory=utc_now)
    supports_buttons: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
```

```python
# living_hermes/storage/__init__.py
from living_hermes.storage.db import DatabaseManager, resolve_data_dir
from living_hermes.storage.repositories import StorageRepository

__all__ = ["DatabaseManager", "StorageRepository", "resolve_data_dir"]
```

```python
# living_hermes/storage/db.py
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
        with self.connect() as conn:
            row = conn.execute(
                "SELECT owner, expires_at FROM scheduler_leases WHERE lease_name = ?",
                (lease_name,),
            ).fetchone()
            if row is not None:
                existing_exp = datetime.fromisoformat(row["expires_at"])
                if row["owner"] != owner and existing_exp > current:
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
            return True

    def release_lease(self, owner: str, lease_name: str = "living_tick") -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM scheduler_leases WHERE lease_name = ? AND owner = ?",
                (lease_name, owner),
            )
```

```python
# living_hermes/storage/repositories.py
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

    def mark_item_seen(self, probe_id: str, item_hash: str, now: datetime | None = None) -> bool:
        """Returns True if item is newly seen (not previously recorded), False if duplicate."""
        ts = (now or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO seen_items (probe_id, item_hash, first_seen_at) VALUES (?, ?, ?)",
                (probe_id, item_hash, ts),
            )
            return cursor.rowcount > 0

    # --- Signals ---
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

    def list_pending_approvals(self) -> list[PendingApproval]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_approvals WHERE status = 'pending' ORDER BY created_at DESC"
            ).fetchall()
        return [self._row_to_approval(r) for r in rows]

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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_storage_and_config.py -v`
Expected: PASS (4 passed)

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .gitignore living_hermes/__init__.py living_hermes/config.py living_hermes/models.py living_hermes/storage tests/conftest.py tests/test_storage_and_config.py
git commit -m "feat: add core models, config schema, and profile-scoped SQLite storage"
```

---

### Task 2: Dynamic Capability Watcher (`capability_watcher/`)

**Files:**
- Create: `living_hermes/capability_watcher/__init__.py`
- Create: `living_hermes/capability_watcher/watcher.py`
- Test: `tests/test_capability_watcher.py`

**Interfaces:**
- Consumes: `StorageRepository`, `ProbeRecord`, `LivingHermesConfig`.
- Produces:
  - `ToolDescriptor(name: str, toolset: str, description: str, parameters: dict[str, Any])`
  - `CapabilityDiff(changed: bool, fingerprint: str, added_read_candidates: list[ToolDescriptor], removed_tools: list[str], paused_probes: list[str], resumed_probes: list[str])`
  - `CapabilityWatcher(repo: StorageRepository, config: LivingHermesConfig)` with `.scan(tools: list[ToolDescriptor]) -> CapabilityDiff` and `.is_read_candidate(tool: ToolDescriptor) -> bool`.

- [ ] **Step 1: Write the failing test `tests/test_capability_watcher.py`**

```python
# tests/test_capability_watcher.py
from __future__ import annotations

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.models import ProbeFieldMap, ProbeRecipe, ProbeRecord
from living_hermes.storage.repositories import StorageRepository


def _make_probe(tool_name: str, status: str = "active") -> ProbeRecord:
    recipe = ProbeRecipe(
        probe_id=f"probe-{tool_name}",
        tool_name=tool_name,
        source_kind="email",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    return ProbeRecord(
        probe_id=recipe.probe_id,
        tool_name=tool_name,
        source_kind="email",
        recipe=recipe,
        status=status,  # type: ignore[arg-type]
    )


def test_detects_new_read_tools_and_excludes_write_tools(repo: StorageRepository):
    watcher = CapabilityWatcher(repo, LivingHermesConfig())
    tools = [
        ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails", parameters={}),
        ToolDescriptor(name="gmail_send_message", toolset="gmail", description="Send an email", parameters={}),
        ToolDescriptor(name="calendar_get_events", toolset="gcal", description="Get calendar events", parameters={}),
        ToolDescriptor(name="shell_exec", toolset="terminal", description="Run shell command", parameters={}),
    ]

    diff = watcher.scan(tools)
    assert diff.changed is True
    added_names = {t.name for t in diff.added_read_candidates}
    assert added_names == {"gmail_list_messages", "calendar_get_events"}

    # Second identical scan produces no diff (0 work)
    diff2 = watcher.scan(tools)
    assert diff2.changed is False
    assert diff2.added_read_candidates == []


def test_dynamic_mcp_addition_removal_and_return(repo: StorageRepository):
    watcher = CapabilityWatcher(repo, LivingHermesConfig())
    gmail = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    notion = ToolDescriptor(name="notion_search_pages", toolset="notion", description="Search pages", parameters={})

    watcher.scan([gmail])
    repo.upsert_probe(_make_probe("gmail_list_messages"))

    # Add Notion MCP later
    diff_add = watcher.scan([gmail, notion])
    assert diff_add.changed is True
    assert [t.name for t in diff_add.added_read_candidates] == ["notion_search_pages"]

    # Remove Gmail MCP -> probe paused gracefully
    diff_remove = watcher.scan([notion])
    assert diff_remove.changed is True
    assert diff_remove.removed_tools == ["gmail_list_messages"]
    assert diff_remove.paused_probes == ["probe-gmail_list_messages"]
    assert repo.get_probe("probe-gmail_list_messages").status == "paused_missing_tool"

    # Gmail returns -> probe resumes automatically
    diff_return = watcher.scan([gmail, notion])
    assert diff_return.resumed_probes == ["probe-gmail_list_messages"]
    assert repo.get_probe("probe-gmail_list_messages").status == "active"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_capability_watcher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.capability_watcher'`

- [ ] **Step 3: Implement `living_hermes/capability_watcher/watcher.py` and `__init__.py`**

```python
# living_hermes/capability_watcher/__init__.py
from living_hermes.capability_watcher.watcher import CapabilityDiff, CapabilityWatcher, ToolDescriptor

__all__ = ["CapabilityDiff", "CapabilityWatcher", "ToolDescriptor"]
```

```python
# living_hermes/capability_watcher/watcher.py
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any

from living_hermes.config import LivingHermesConfig
from living_hermes.storage.repositories import StorageRepository


WRITE_VERBS = {
    "send", "delete", "remove", "drop", "create", "update", "patch", "post",
    "put", "write", "exec", "execute", "run", "kill", "modify", "edit", "archive",
    "trash", "approve", "merge", "push", "publish", "submit", "pay", "transfer",
}
READ_VERBS = {
    "list", "get", "search", "fetch", "read", "query", "find", "check",
    "watch", "poll", "recent", "inbox", "events", "issues", "notifications", "status",
}
OWN_TOOL_PREFIX = "living_"


@dataclass(frozen=True)
class ToolDescriptor:
    name: str
    toolset: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass
class CapabilityDiff:
    changed: bool
    fingerprint: str
    added_read_candidates: list[ToolDescriptor] = field(default_factory=list)
    removed_tools: list[str] = field(default_factory=list)
    paused_probes: list[str] = field(default_factory=list)
    resumed_probes: list[str] = field(default_factory=list)


def _tokenize_name(name: str) -> set[str]:
    return {tok.lower() for tok in re.split(r"[^a-zA-Z0-9]+", name) if tok}


class CapabilityWatcher:
    def __init__(self, repo: StorageRepository, config: LivingHermesConfig) -> None:
        self.repo = repo
        self.config = config

    def compute_fingerprint(self, tools: list[ToolDescriptor]) -> tuple[str, dict[str, str]]:
        canonical: dict[str, str] = {}
        for t in sorted(tools, key=lambda x: x.name):
            param_hash = hashlib.sha256(
                json.dumps(t.parameters, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:16]
            canonical[t.name] = f"{t.toolset}:{param_hash}"
        digest = hashlib.sha256(
            json.dumps(canonical, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return digest, canonical

    def is_read_candidate(self, tool: ToolDescriptor) -> bool:
        if tool.name.startswith(OWN_TOOL_PREFIX):
            return False
        if tool.name in self.config.whitelisted_probe_tools:
            return True
        tokens = _tokenize_name(tool.name)
        if tokens & WRITE_VERBS:
            return False
        if tokens & READ_VERBS:
            return True
        desc_tokens = _tokenize_name(tool.description)
        if desc_tokens & WRITE_VERBS:
            return False
        return bool(desc_tokens & READ_VERBS)

    def scan(self, tools: list[ToolDescriptor]) -> CapabilityDiff:
        fingerprint, current_map = self.compute_fingerprint(tools)
        previous = self.repo.get_latest_capability_snapshot()
        tool_by_name = {t.name: t for t in tools}

        if previous is not None and previous["fingerprint_sha256"] == fingerprint:
            return CapabilityDiff(changed=False, fingerprint=fingerprint)

        prev_names = set(previous["tools"].keys()) if previous else set()
        curr_names = set(current_map.keys())
        added_names = sorted(curr_names - prev_names)
        removed_names = sorted(prev_names - curr_names)

        # Pause probes whose tools vanished; resume probes whose tools returned
        paused_probes: list[str] = []
        resumed_probes: list[str] = []
        existing_probes = self.repo.list_probes()
        existing_probe_tools = {p.tool_name for p in existing_probes}

        for probe in existing_probes:
            if probe.tool_name not in curr_names and probe.status == "active":
                probe.status = "paused_missing_tool"
                self.repo.upsert_probe(probe)
                paused_probes.append(probe.probe_id)
            elif probe.tool_name in curr_names and probe.status == "paused_missing_tool":
                probe.status = "active"
                self.repo.upsert_probe(probe)
                resumed_probes.append(probe.probe_id)

        added_candidates = [
            tool_by_name[name]
            for name in added_names
            if name not in existing_probe_tools and self.is_read_candidate(tool_by_name[name])
        ]

        self.repo.save_capability_snapshot(fingerprint, current_map)
        return CapabilityDiff(
            changed=True,
            fingerprint=fingerprint,
            added_read_candidates=added_candidates,
            removed_tools=removed_names,
            paused_probes=paused_probes,
            resumed_probes=resumed_probes,
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_capability_watcher.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/capability_watcher tests/test_capability_watcher.py
git commit -m "feat: add dynamic CapabilityWatcher for MCP and tool drift detection"
```

---

### Task 3: Deterministic Probes — Schema Validator, Entity Extractor, Compiler & Zero-LLM Runner (`probes/`)

**Files:**
- Create: `living_hermes/probes/__init__.py`
- Create: `living_hermes/probes/schema.py`
- Create: `living_hermes/probes/entities.py`
- Create: `living_hermes/probes/compiler.py`
- Create: `living_hermes/probes/runner.py`
- Test: `tests/test_probes.py`

**Interfaces:**
- Consumes: `StorageRepository`, `ProbeRecipe`, `ProbeRecord`, `Signal`, `ToolDescriptor`.
- Produces:
  - `extract_entities(text: str) -> list[str]`
  - `validate_probe_recipe(recipe: ProbeRecipe, allowed_tools: set[str]) -> ProbeRecipe`
  - `extract_by_path(data: Any, path: str) -> Any`
  - `ProbeCompiler(repo, llm_complete_fn, tool_invoker_fn)` with `.compile_for_tool(tool: ToolDescriptor) -> ProbeRecord | None` and `.heal_probe(probe: ProbeRecord, tool: ToolDescriptor) -> bool`
  - `ProbeRunner(repo, tool_invoker_fn, compiler: ProbeCompiler | None = None)` with `.run_due_probes(now: datetime | None = None, tools_by_name: dict[str, ToolDescriptor] | None = None) -> list[Signal]`

- [ ] **Step 1: Write the failing test `tests/test_probes.py`**

```python
# tests/test_probes.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import pytest

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeFieldMap, ProbeRecipe, ProbeRecord
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.entities import extract_entities
from living_hermes.probes.runner import ProbeRunner
from living_hermes.probes.schema import UnsafeProbeError, validate_probe_recipe
from living_hermes.storage.repositories import StorageRepository


def test_deterministic_entity_extractor_catches_dates_money_and_domains():
    text = "Seu domínio hjsolucoes.cloud vence em 02/01. Renovação R$ 136,08 vs US$ 20,20 na Cloudflare. Cinema 16/12 às 18h30."
    entities = extract_entities(text)
    assert "hjsolucoes.cloud" in entities
    assert "02/01" in entities
    assert "16/12" in entities
    assert any("136,08" in e for e in entities)
    assert any("20,20" in e for e in entities)


def test_validate_probe_rejects_disallowed_or_write_tools():
    recipe = ProbeRecipe(
        probe_id="bad",
        tool_name="gmail_delete_all",
        source_kind="email",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    with pytest.raises(UnsafeProbeError):
        validate_probe_recipe(recipe, allowed_tools={"gmail_list_messages"})


def test_compiler_compiles_validates_dry_run_and_runner_polls_zero_llm(repo: StorageRepository):
    llm_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return json.dumps({
            "probe_id": "probe-gmail",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {"after": "{{cursor}}", "limit": 20},
            "items_path": "messages",
            "field_map": {
                "id": "id",
                "title": "subject",
                "body": "snippet",
                "actor": "from",
                "timestamp": "date",
            },
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    mailbox = [
        {"id": "m1", "subject": "Ingresso Cinema 16/12", "snippet": "Sessão 18h30 em São José de Ribamar", "from": "ingresso@cine.com", "date": "2026-12-06T10:00:00Z"}
    ]

    def fake_tool(tool_name: str, args: dict):
        assert tool_name == "gmail_list_messages"
        return {"messages": list(mailbox)}

    tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=fake_tool)
    record = compiler.compile_for_tool(tool)
    assert record is not None
    assert record.status == "active"
    assert llm_calls == 1

    # Poll 1: picks up m1 with ZERO LLM calls
    runner = ProbeRunner(repo=repo, tool_invoker_fn=fake_tool, compiler=compiler)
    t0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    signals1 = runner.run_due_probes(now=t0)
    assert len(signals1) == 1
    assert signals1[0].title == "Ingresso Cinema 16/12"
    assert "16/12" in signals1[0].entities
    assert llm_calls == 1

    # Poll 2 after interval with same mailbox: deduped -> 0 signals, 0 LLM calls
    signals2 = runner.run_due_probes(now=t0 + timedelta(seconds=301))
    assert signals2 == []
    assert llm_calls == 1


def test_auth_error_pauses_immediately_without_auto_heal(repo: StorageRepository):
    heal_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal heal_calls
        heal_calls += 1
        return "{}"

    def failing_auth_tool(tool_name: str, args: dict):
        raise RuntimeError("HTTP 401 Unauthorized: token expired")

    recipe = ProbeRecipe(
        probe_id="p-auth",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    repo.upsert_probe(ProbeRecord(probe_id="p-auth", tool_name="gmail_list_messages", source_kind="email", recipe=recipe))

    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=failing_auth_tool)
    runner = ProbeRunner(repo=repo, tool_invoker_fn=failing_auth_tool, compiler=compiler)
    signals = runner.run_due_probes(now=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc))

    probe = repo.get_probe("p-auth")
    assert probe.status == "paused_auth_error"
    assert heal_calls == 0
    assert len(signals) == 1
    assert "auth" in signals[0].metadata.get("alert_type", "")


def test_schema_drift_triggers_single_shot_auto_heal_after_3_failures(repo: StorageRepository):
    healed = False

    def fake_llm(prompt: str) -> str:
        nonlocal healed
        healed = True
        return json.dumps({
            "probe_id": "p-drift",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {},
            "items_path": "data.items",
            "field_map": {"id": "uid", "title": "header"},
            "cursor_strategy": "id_set",
            "poll_interval_seconds": 60,
        })

    def drifted_tool(tool_name: str, args: dict):
        return {"data": {"items": [{"uid": "x1", "header": "New schema item"}]}}

    old_recipe = ProbeRecipe(
        probe_id="p-drift",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
        poll_interval_seconds=60,
    )
    repo.upsert_probe(ProbeRecord(probe_id="p-drift", tool_name="gmail_list_messages", source_kind="email", recipe=old_recipe))

    tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=drifted_tool)
    runner = ProbeRunner(repo=repo, tool_invoker_fn=drifted_tool, compiler=compiler)

    t = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    for step in range(3):
        runner.run_due_probes(now=t + timedelta(minutes=step * 20), tools_by_name={"gmail_list_messages": tool})

    assert healed is True
    updated = repo.get_probe("p-drift")
    assert updated.status == "active"
    assert updated.recipe.items_path == "data.items"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_probes.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.probes'`

- [ ] **Step 3: Implement `probes/schema.py`, `probes/entities.py`, `probes/compiler.py`, `probes/runner.py`, `probes/__init__.py`**

```python
# living_hermes/probes/__init__.py
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.entities import extract_entities
from living_hermes.probes.runner import ProbeRunner
from living_hermes.probes.schema import UnsafeProbeError, extract_by_path, validate_probe_recipe

__all__ = [
    "ProbeCompiler",
    "ProbeRunner",
    "UnsafeProbeError",
    "extract_by_path",
    "extract_entities",
    "validate_probe_recipe",
]
```

```python
# living_hermes/probes/schema.py
from __future__ import annotations

import re
from typing import Any

from living_hermes.capability_watcher.watcher import WRITE_VERBS
from living_hermes.models import ProbeRecipe


class UnsafeProbeError(ValueError):
    """Raised when a compiled probe violates read-only or declarative safety rules."""


def validate_probe_recipe(recipe: ProbeRecipe, allowed_tools: set[str] | None = None) -> ProbeRecipe:
    if allowed_tools is not None and recipe.tool_name not in allowed_tools:
        raise UnsafeProbeError(f"Tool '{recipe.tool_name}' is not in allowed read-only tools.")
    tokens = {t.lower() for t in re.split(r"[^a-zA-Z0-9]+", recipe.tool_name) if t}
    if tokens & WRITE_VERBS and (allowed_tools is None or recipe.tool_name not in allowed_tools):
        raise UnsafeProbeError(f"Tool '{recipe.tool_name}' appears to have write/destructive semantics.")
    if not recipe.field_map.id or not recipe.field_map.title:
        raise UnsafeProbeError("ProbeRecipe must map at least 'id' and 'title'.")
    return recipe


def extract_by_path(data: Any, path: str) -> Any:
    """Safely traverse a dot-separated path into nested dicts/lists (no eval)."""
    if not path:
        return data
    current = data
    for part in path.split("."):
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            idx = int(part)
            current = current[idx] if 0 <= idx < len(current) else None
        else:
            return None
    return current
```

```python
# living_hermes/probes/entities.py
from __future__ import annotations

import re

_DATE_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
]
_CURRENCY_PATTERN = re.compile(r"(?:R\$|US\$|\$|€)\s?\d[\d.,]*")
_DOMAIN_PATTERN = re.compile(r"\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.(?:com|net|org|io|cloud|dev|app|gov|br|ai)\b")
_ACRONYM_PATTERN = re.compile(r"\b[A-Z]{2,}(?:-[A-Z]{2,})?\b")


def extract_entities(text: str, max_items: int = 12) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        cleaned = val.strip()
        if cleaned and cleaned not in seen and len(found) < max_items:
            seen.add(cleaned)
            found.append(cleaned)

    for pat in _DATE_PATTERNS:
        for m in pat.findall(text):
            _add(m)
    for m in _CURRENCY_PATTERN.findall(text):
        _add(m)
    for m in _DOMAIN_PATTERN.findall(text):
        _add(m.lower())
    for m in _ACRONYM_PATTERN.findall(text):
        if m not in {"HTTP", "HTTPS", "UTF", "JSON", "YAML", "HTML", "BRL", "USD"}:
            _add(m)
    return found
```

```python
# living_hermes/probes/compiler.py
from __future__ import annotations

import json
import re
from typing import Any, Callable

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeRecipe, ProbeRecord, utc_now
from living_hermes.probes.schema import extract_by_path, validate_probe_recipe
from living_hermes.storage.repositories import StorageRepository

LLMCompleteFn = Callable[[str], str]
ToolInvokerFn = Callable[[str, dict[str, Any]], Any]


def _extract_json_block(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    payload = fence.group(1) if fence else raw
    return json.loads(payload)


def _render_args(template: dict[str, Any], cursor: str | None) -> dict[str, Any]:
    now_iso = utc_now().isoformat()
    rendered: dict[str, Any] = {}
    for k, v in template.items():
        if isinstance(v, str):
            val = (
                v.replace("{{cursor}}", cursor or "")
                .replace("{{since_iso}}", cursor or now_iso)
                .replace("{{now_iso}}", now_iso)
            )
            if val == "" and k in {"after", "since", "cursor", "page_token"}:
                continue
            rendered[k] = val
        else:
            rendered[k] = v
    return rendered


class ProbeCompiler:
    def __init__(
        self,
        repo: StorageRepository,
        llm_complete_fn: LLMCompleteFn,
        tool_invoker_fn: ToolInvokerFn,
    ) -> None:
        self.repo = repo
        self.llm_complete_fn = llm_complete_fn
        self.tool_invoker_fn = tool_invoker_fn

    def _build_prompt(self, tool: ToolDescriptor, last_error: str | None = None) -> str:
        err_note = f"\nPrevious recipe failed with: {last_error}\nFix items_path/field_map." if last_error else ""
        return (
            "Compile a declarative JSON ProbeRecipe for this read-only Hermes tool.\n"
            f"Tool name: {tool.name}\n"
            f"Toolset: {tool.toolset}\n"
            f"Description: {tool.description}\n"
            f"Parameters schema: {json.dumps(tool.parameters)}\n"
            f"{err_note}\n"
            "Return ONLY valid JSON matching fields: probe_id, tool_name, source_kind, "
            "args_template, items_path, field_map{id,title,body,actor,timestamp,url}, "
            "cursor_strategy, poll_interval_seconds."
        )

    def _dry_run_validate(self, recipe: ProbeRecipe) -> bool:
        raw = self.tool_invoker_fn(recipe.tool_name, _render_args(recipe.args_template, None))
        items = extract_by_path(raw, recipe.items_path)
        if not isinstance(items, list):
            return False
        if not items:
            return True
        sample = items[0]
        if not isinstance(sample, dict):
            return False
        return extract_by_path(sample, recipe.field_map.id) is not None and extract_by_path(sample, recipe.field_map.title) is not None

    def compile_for_tool(self, tool: ToolDescriptor, last_error: str | None = None) -> ProbeRecord | None:
        raw_response = self.llm_complete_fn(self._build_prompt(tool, last_error=last_error))
        data = _extract_json_block(raw_response)
        recipe = ProbeRecipe.model_validate(data)
        validate_probe_recipe(recipe, allowed_tools={tool.name})
        if not self._dry_run_validate(recipe):
            return None
        record = ProbeRecord(
            probe_id=recipe.probe_id,
            tool_name=recipe.tool_name,
            source_kind=recipe.source_kind,
            recipe=recipe,
            status="active",
            updated_at=utc_now(),
        )
        self.repo.upsert_probe(record)
        return record

    def heal_probe(self, probe: ProbeRecord, tool: ToolDescriptor) -> bool:
        if probe.heal_attempts >= 2:
            probe.status = "disabled_error"
            self.repo.upsert_probe(probe)
            return False
        probe.status = "healing"
        probe.heal_attempts += 1
        self.repo.upsert_probe(probe)
        try:
            recompiled = self.compile_for_tool(tool, last_error=probe.last_error)
        except Exception as exc:
            probe.last_error = str(exc)
            probe.status = "disabled_error" if probe.heal_attempts >= 2 else "active"
            self.repo.upsert_probe(probe)
            return False
        if recompiled is None:
            probe.status = "disabled_error" if probe.heal_attempts >= 2 else "active"
            self.repo.upsert_probe(probe)
            return False
        recompiled.probe_id = probe.probe_id
        recompiled.recipe.probe_id = probe.probe_id
        recompiled.cursor_value = probe.cursor_value
        recompiled.consecutive_failures = 0
        recompiled.heal_attempts = probe.heal_attempts
        recompiled.last_error = None
        recompiled.status = "active"
        self.repo.upsert_probe(recompiled)
        return True
```

```python
# living_hermes/probes/runner.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeRecord, Signal
from living_hermes.probes.compiler import ProbeCompiler, ToolInvokerFn, _render_args
from living_hermes.probes.entities import extract_entities
from living_hermes.probes.schema import extract_by_path
from living_hermes.storage.repositories import StorageRepository

_AUTH_MARKERS = ("401", "403", "unauthorized", "forbidden", "token expired", "invalid_grant", "auth")


def _is_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _AUTH_MARKERS)


class ProbeRunner:
    def __init__(
        self,
        repo: StorageRepository,
        tool_invoker_fn: ToolInvokerFn,
        compiler: ProbeCompiler | None = None,
    ) -> None:
        self.repo = repo
        self.tool_invoker_fn = tool_invoker_fn
        self.compiler = compiler

    def run_due_probes(
        self,
        now: datetime | None = None,
        tools_by_name: dict[str, ToolDescriptor] | None = None,
    ) -> list[Signal]:
        current = now or datetime.now(timezone.utc)
        emitted: list[Signal] = []

        for probe in self.repo.list_probes(status="active"):
            if probe.next_run_at is not None and probe.next_run_at > current:
                continue
            emitted.extend(self._run_single(probe, current, tools_by_name or {}))
        return emitted

    def _run_single(
        self,
        probe: ProbeRecord,
        now: datetime,
        tools_by_name: dict[str, ToolDescriptor],
    ) -> list[Signal]:
        recipe = probe.recipe
        try:
            args = _render_args(recipe.args_template, probe.cursor_value)
            raw = self.tool_invoker_fn(recipe.tool_name, args)
            items = extract_by_path(raw, recipe.items_path)
            if not isinstance(items, list):
                raise ValueError(f"Expected list at items_path='{recipe.items_path}', got {type(items).__name__}")

            signals: list[Signal] = []
            latest_cursor = probe.cursor_value
            if recipe.cursor_strategy == "opaque_token" and recipe.cursor_response_path:
                tok = extract_by_path(raw, recipe.cursor_response_path)
                if tok:
                    latest_cursor = str(tok)

            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("Probe item is not a JSON object")
                item_id = extract_by_path(item, recipe.field_map.id)
                title = extract_by_path(item, recipe.field_map.title)
                if item_id is None or title is None:
                    raise ValueError("Missing required id/title fields in probe output")

                body = str(extract_by_path(item, recipe.field_map.body) or "") if recipe.field_map.body else ""
                actor = str(extract_by_path(item, recipe.field_map.actor) or "") if recipe.field_map.actor else ""
                ts = str(extract_by_path(item, recipe.field_map.timestamp) or "") if recipe.field_map.timestamp else ""
                url = str(extract_by_path(item, recipe.field_map.url) or "") if recipe.field_map.url else ""

                item_hash = hashlib.sha256(f"{probe.probe_id}:{item_id}".encode("utf-8")).hexdigest()
                if not self.repo.mark_item_seen(probe.probe_id, item_hash, now=now):
                    continue

                if recipe.cursor_strategy == "timestamp" and ts:
                    if latest_cursor is None or ts > latest_cursor:
                        latest_cursor = ts

                entities = extract_entities(f"{title} {body} {actor}")
                sig = Signal(
                    signal_id=f"sig-{item_hash[:16]}",
                    source=f"probe:{probe.probe_id}",
                    kind=probe.source_kind,
                    actor=actor,
                    title=str(title),
                    body=body,
                    url=url,
                    entities=entities,
                    metadata={"probe_id": probe.probe_id, "item_id": str(item_id), "item_ts": ts},
                    created_at=now,
                )
                self.repo.save_signal(sig)
                signals.append(sig)

            probe.cursor_value = latest_cursor
            probe.consecutive_failures = 0
            probe.last_error = None
            probe.last_run_at = now
            probe.next_run_at = now + timedelta(seconds=recipe.poll_interval_seconds)
            probe.updated_at = now
            self.repo.upsert_probe(probe)
            return signals

        except Exception as exc:
            probe.last_error = str(exc)
            probe.last_run_at = now
            probe.updated_at = now

            if _is_auth_error(exc):
                probe.status = "paused_auth_error"
                self.repo.upsert_probe(probe)
                alert = Signal(
                    signal_id=f"auth-{probe.probe_id}-{int(now.timestamp())}",
                    source=f"probe:{probe.probe_id}",
                    kind="custom",
                    title=f"Authentication expired for {probe.tool_name}",
                    body=str(exc),
                    entities=[probe.tool_name],
                    metadata={"alert_type": "auth_error", "probe_id": probe.probe_id},
                    created_at=now,
                )
                self.repo.save_signal(alert)
                return [alert]

            probe.consecutive_failures += 1
            backoff_seconds = min(3600, recipe.poll_interval_seconds * (2 ** min(probe.consecutive_failures, 4)))
            probe.next_run_at = now + timedelta(seconds=backoff_seconds)
            self.repo.upsert_probe(probe)

            if probe.consecutive_failures >= 3 and self.compiler is not None:
                tool_desc = tools_by_name.get(probe.tool_name)
                if tool_desc is not None:
                    self.compiler.heal_probe(probe, tool_desc)
            return []
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_probes.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/probes tests/test_probes.py
git commit -m "feat: add declarative probe compiler, deterministic runner, entity extractor, and auto-heal"
```

---

### Task 4: Unified SignalBus, Cross-Source Open Loops & Native Memory Bridge (`signals/`, `loops/`, `memory_bridge/`)

**Files:**
- Create: `living_hermes/signals/__init__.py`
- Create: `living_hermes/signals/bus.py`
- Create: `living_hermes/loops/__init__.py`
- Create: `living_hermes/loops/manager.py`
- Create: `living_hermes/memory_bridge/__init__.py`
- Create: `living_hermes/memory_bridge/bridge.py`
- Test: `tests/test_loops_and_signals.py`

**Interfaces:**
- Consumes: `StorageRepository`, `Signal`, `OpenLoop`, `Gate1Decision`, `extract_entities`.
- Produces:
  - `SignalBus(repo: StorageRepository)` with `.from_conversation_turn(channel_id, platform, user_text, assistant_text, now=None) -> Signal` and `.from_due_loop(loop: OpenLoop, now=None) -> Signal`
  - `OpenLoopManager(repo: StorageRepository)` with `.create_or_update_from_signal(signal: Signal, decision: Gate1Decision, due_at=None, next_check_at=None) -> OpenLoop`, `.match_top_k(signal: Signal, k: int = 5) -> list[OpenLoop]`, `.get_due_loops(now=None) -> list[OpenLoop]`, `.resolve_loop(loop_id: str) -> bool`, `.snooze_loop(loop_id: str, until: datetime) -> bool`
  - `MemoryBridge(repo: StorageRepository, memory_reader_fn, summarizer_fn=None)` with `.get_user_card(max_chars: int = 250, now=None) -> str` and `.query_context(query: str) -> str`

- [ ] **Step 1: Write the failing test `tests/test_loops_and_signals.py`**

```python
# tests/test_loops_and_signals.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import Gate1Decision, Signal
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.repositories import StorageRepository


def test_open_loop_can_spawn_from_email_signal_and_match_top_k(repo: StorageRepository):
    now = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)
    loops = OpenLoopManager(repo)

    cinema_email = Signal(
        signal_id="sig-cine-1",
        source="probe:gmail",
        kind="email",
        actor="ingresso@cinema.com",
        title="Confirmação Ingresso 16/12 - São José de Ribamar",
        body="Sessão às 18h30 no Shopping Pátio Norte.",
        entities=["16/12", "São José de Ribamar"],
        created_at=now,
    )
    dec = Gate1Decision(
        creates_or_updates_loop=True,
        loop_kind="event_prep",
        worth_investigating=True,
        relevance=0.92,
        urgency="investigate_now",
    )
    created = loops.create_or_update_from_signal(
        cinema_email, dec, due_at=now + timedelta(days=10), next_check_at=now + timedelta(days=7)
    )
    assert created.origin_source == "probe:gmail"
    assert created.kind == "event_prep"

    # Unrelated loop
    other_sig = Signal(
        signal_id="sig-detran",
        source="conversation",
        kind="conversation",
        channel_id="telegram:1",
        title="Concurso DETRAN-MA",
        body="Aguardando sair edital do DETRAN-MA",
        entities=["DETRAN-MA"],
        created_at=now,
    )
    loops.create_or_update_from_signal(
        other_sig,
        Gate1Decision(
            creates_or_updates_loop=True,
            loop_kind="web_watch",
            worth_investigating=False,
            relevance=0.7,
            urgency="defer",
        ),
        next_check_at=now - timedelta(minutes=5),
    )

    # Top-K matching prioritizes DETRAN-MA for a DETRAN signal
    query_sig = Signal(
        signal_id="sig-q",
        source="conversation",
        kind="conversation",
        title="Saiu algo do DETRAN-MA?",
        entities=["DETRAN-MA"],
    )
    matched = loops.match_top_k(query_sig, k=1)
    assert len(matched) == 1
    assert "DETRAN-MA" in matched[0].topic

    # Due loops detection
    due = loops.get_due_loops(now=now)
    assert len(due) == 1
    assert "DETRAN-MA" in due[0].topic


def test_signal_bus_normalizes_conversation_across_channels(repo: StorageRepository):
    bus = SignalBus(repo)
    sig = bus.from_conversation_turn(
        channel_id="discord:999",
        platform="discord",
        user_text="Estou esperando o dólar baixar pra renovar hjsolucoes.cloud",
        assistant_text="Anotado, vamos acompanhar.",
    )
    assert sig.kind == "conversation"
    assert sig.channel_id == "discord:999"
    assert "hjsolucoes.cloud" in sig.entities


def test_memory_bridge_caches_user_card_within_250_chars(repo: StorageRepository):
    reads = 0
    memory_blob = "Usuário Henoc mora em São Bento-MA. Trabalha com HJ Soluções e produto PAES. Estudando para concursos no Maranhão."

    def reader(query: str = "") -> str:
        nonlocal reads
        reads += 1
        return memory_blob * 5  # intentionally huge to test strict truncation

    bridge = MemoryBridge(repo=repo, memory_reader_fn=reader)
    card1 = bridge.get_user_card(max_chars=250)
    card2 = bridge.get_user_card(max_chars=250)
    assert len(card1) <= 250
    assert card1 == card2
    assert "São Bento-MA" in card1
    # Reader still checked for hash drift, summarizer/card stays cached
    assert reads == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_loops_and_signals.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.loops'`

- [ ] **Step 3: Implement `signals/bus.py`, `loops/manager.py`, `memory_bridge/bridge.py` and `__init__.py` files**

```python
# living_hermes/signals/__init__.py
from living_hermes.signals.bus import SignalBus

__all__ = ["SignalBus"]
```

```python
# living_hermes/signals/bus.py
from __future__ import annotations

from datetime import datetime, timezone
import hashlib

from living_hermes.models import OpenLoop, Signal
from living_hermes.probes.entities import extract_entities
from living_hermes.storage.repositories import StorageRepository


class SignalBus:
    def __init__(self, repo: StorageRepository) -> None:
        self.repo = repo

    def from_conversation_turn(
        self,
        channel_id: str,
        platform: str,
        user_text: str,
        assistant_text: str = "",
        now: datetime | None = None,
    ) -> Signal:
        ts = now or datetime.now(timezone.utc)
        combined = f"{user_text}\n{assistant_text}".strip()
        digest = hashlib.sha256(f"{channel_id}:{ts.isoformat()}:{combined}".encode("utf-8")).hexdigest()[:16]
        title = user_text.strip().splitlines()[0][:100] if user_text.strip() else "Conversation turn"
        sig = Signal(
            signal_id=f"conv-{digest}",
            source=f"channel:{platform}",
            kind="conversation",
            channel_id=channel_id,
            actor="user",
            title=title,
            body=combined[:1200],
            entities=extract_entities(combined),
            metadata={"platform": platform},
            created_at=ts,
        )
        self.repo.save_signal(sig)
        return sig

    def from_due_loop(self, loop: OpenLoop, now: datetime | None = None) -> Signal:
        ts = now or datetime.now(timezone.utc)
        sig = Signal(
            signal_id=f"due-{loop.loop_id}-{int(ts.timestamp())}",
            source=f"loop:{loop.loop_id}",
            kind="loop_due",
            channel_id=loop.origin_channel,
            actor="scheduler",
            title=loop.topic,
            body=loop.summary,
            entities=list(loop.entities),
            metadata={"loop_id": loop.loop_id, "loop_kind": loop.kind},
            created_at=ts,
        )
        self.repo.save_signal(sig)
        return sig
```

```python
# living_hermes/loops/__init__.py
from living_hermes.loops.manager import OpenLoopManager

__all__ = ["OpenLoopManager"]
```

```python
# living_hermes/loops/manager.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import re

from living_hermes.models import Gate1Decision, OpenLoop, Signal
from living_hermes.storage.repositories import StorageRepository


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[a-zA-Z0-9À-ÿ-]{3,}", text)}


class OpenLoopManager:
    def __init__(self, repo: StorageRepository) -> None:
        self.repo = repo

    def match_top_k(self, signal: Signal, k: int = 5, now: datetime | None = None) -> list[OpenLoop]:
        current = now or datetime.now(timezone.utc)
        open_loops = self.repo.list_loops(status="open")
        if not open_loops:
            return []

        sig_entities = {e.lower() for e in signal.entities}
        sig_tokens = _tokens(f"{signal.title} {signal.body}")

        scored: list[tuple[float, OpenLoop]] = []
        for loop in open_loops:
            loop_entities = {e.lower() for e in loop.entities}
            loop_tokens = _tokens(f"{loop.topic} {loop.summary}")
            entity_overlap = len(sig_entities & loop_entities) * 3.0
            token_overlap = len(sig_tokens & loop_tokens) * 1.0
            urgency_bonus = 0.0
            if loop.due_at is not None:
                days_left = (loop.due_at - current).total_seconds() / 86400.0
                if -1 <= days_left <= 7:
                    urgency_bonus = max(0.2, 2.0 - max(0.0, days_left) * 0.25)
            score = entity_overlap + token_overlap + urgency_bonus
            scored.append((score, loop))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [loop for _, loop in scored[:k]]

    def create_or_update_from_signal(
        self,
        signal: Signal,
        decision: Gate1Decision,
        due_at: datetime | None = None,
        next_check_at: datetime | None = None,
        now: datetime | None = None,
    ) -> OpenLoop:
        current = now or datetime.now(timezone.utc)
        existing_top = self.match_top_k(signal, k=1, now=current)
        if existing_top:
            candidate = existing_top[0]
            sig_ents = {e.lower() for e in signal.entities}
            cand_ents = {e.lower() for e in candidate.entities}
            sig_toks = _tokens(signal.title)
            cand_toks = _tokens(candidate.topic)
            if (sig_ents and sig_ents & cand_ents) or (len(sig_toks & cand_toks) >= 2):
                merged_entities = list(dict.fromkeys([*candidate.entities, *signal.entities]))[:12]
                candidate.entities = merged_entities
                if signal.body:
                    candidate.summary = f"{candidate.summary} | {signal.body[:180]}".strip(" |")[:500]
                if due_at is not None:
                    candidate.due_at = due_at
                if next_check_at is not None:
                    candidate.next_check_at = next_check_at
                candidate.updated_at = current
                self.repo.upsert_loop(candidate)
                return candidate

        loop_hash = hashlib.sha256(f"{signal.source}:{signal.title}:{current.isoformat()}".encode("utf-8")).hexdigest()[:10]
        kind = decision.loop_kind if decision.loop_kind != "none" else "follow_up"
        default_next = next_check_at or (current + timedelta(hours=24))
        loop = OpenLoop(
            loop_id=f"loop-{loop_hash}",
            topic=(signal.title or signal.body[:80] or "Open loop")[:120],
            kind=kind,
            summary=(signal.body or signal.title)[:500],
            entities=list(signal.entities),
            origin_source=signal.source,
            origin_channel=signal.channel_id,
            due_at=due_at,
            next_check_at=default_next,
            expires_at=current + timedelta(days=90),
            status="open",
            updated_at=current,
        )
        self.repo.upsert_loop(loop)
        return loop

    def get_due_loops(self, now: datetime | None = None) -> list[OpenLoop]:
        current = now or datetime.now(timezone.utc)
        due: list[OpenLoop] = []
        for loop in self.repo.list_loops(status="open"):
            if loop.expires_at is not None and loop.expires_at <= current:
                loop.status = "expired"
                loop.updated_at = current
                self.repo.upsert_loop(loop)
                continue
            if loop.next_check_at is not None and loop.next_check_at <= current:
                due.append(loop)
        return due

    def resolve_loop(self, loop_id: str, now: datetime | None = None) -> bool:
        loop = self.repo.get_loop(loop_id)
        if loop is None:
            return False
        loop.status = "resolved"
        loop.updated_at = now or datetime.now(timezone.utc)
        self.repo.upsert_loop(loop)
        return True

    def snooze_loop(self, loop_id: str, until: datetime, now: datetime | None = None) -> bool:
        loop = self.repo.get_loop(loop_id)
        if loop is None:
            return False
        loop.status = "open"
        loop.next_check_at = until
        loop.updated_at = now or datetime.now(timezone.utc)
        self.repo.upsert_loop(loop)
        return True
```

```python
# living_hermes/memory_bridge/__init__.py
from living_hermes.memory_bridge.bridge import MemoryBridge

__all__ = ["MemoryBridge"]
```

```python
# living_hermes/memory_bridge/bridge.py
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Callable

from living_hermes.storage.repositories import StorageRepository

MemoryReaderFn = Callable[[str], str]
CardSummarizerFn = Callable[[str, int], str]


def _compact_truncate(text: str, max_chars: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 1)].rstrip() + "…"


class MemoryBridge:
    """Reads directly from Hermes's active memory provider (e.g., Holographic or default)."""

    def __init__(
        self,
        repo: StorageRepository,
        memory_reader_fn: MemoryReaderFn,
        summarizer_fn: CardSummarizerFn | None = None,
    ) -> None:
        self.repo = repo
        self.memory_reader_fn = memory_reader_fn
        self.summarizer_fn = summarizer_fn

    def query_context(self, query: str) -> str:
        try:
            return (self.memory_reader_fn(query) or "").strip()
        except Exception:
            return ""

    def get_user_card(self, max_chars: int = 250, now: datetime | None = None) -> str:
        raw = self.query_context("user profile location active projects preferences priorities")
        if not raw:
            cached = self.repo.get_memory_card()
            return cached["card_text"][:max_chars] if cached else ""

        content_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        cached = self.repo.get_memory_card()
        if cached is not None and cached["content_hash"] == content_hash:
            return cached["card_text"][:max_chars]

        if self.summarizer_fn is not None:
            card = _compact_truncate(self.summarizer_fn(raw, max_chars), max_chars)
        else:
            card = _compact_truncate(raw, max_chars)

        self.repo.save_memory_card(content_hash=content_hash, card_text=card, updated_at=now or datetime.now(timezone.utc))
        return card
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_loops_and_signals.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/signals living_hermes/loops living_hermes/memory_bridge tests/test_loops_and_signals.py
git commit -m "feat: add unified SignalBus, cross-source OpenLoopManager, and native MemoryBridge"
```

---

### Task 5: Strict `ContextPacker`, Jev System One Engine, Fallback & Autonomy Policy Gate (`decision/`)

**Files:**
- Create: `living_hermes/decision/__init__.py`
- Create: `living_hermes/decision/engine.py`
- Create: `living_hermes/decision/context_packer.py`
- Create: `living_hermes/decision/jev_engine.py`
- Create: `living_hermes/decision/fallback_engine.py`
- Create: `living_hermes/decision/policy_gate.py`
- Test: `tests/test_context_packer.py`
- Test: `tests/test_decision_and_policy.py`

**Interfaces:**
- Consumes: `LivingHermesConfig`, `Signal`, `OpenLoop`, `PreferenceRule`, `InvestigationResult`, `Gate1Decision`, `Gate2Decision`, `ActionProposal`.
- Produces:
  - `ContextPacker(max_state_chars: int = 1500)` with `.pack_gate1(signal, matched_loops, user_card, preferences, now=None) -> dict[str, Any]` and `.pack_gate2(finding, delivery_ctx, preferences) -> dict[str, Any]`
  - `DecisionEngine` protocol with `.evaluate_gate1(state: dict[str, Any]) -> Gate1Decision` and `.evaluate_gate2(state: dict[str, Any]) -> Gate2Decision`
  - `JevDecisionEngine(config: JevConfig, client_factory=None)`
  - `FallbackDecisionEngine(llm_complete_fn=None)`
  - `ResilientDecisionEngine(primary: DecisionEngine, fallback: DecisionEngine, failure_threshold: int = 3, cooldown_seconds: int = 300)`
  - `PolicyOutcome(decision: Literal["auto_execute", "ask_approval", "deny", "no_action"], reason: str, category: str, confidence: float)`
  - `PolicyGate(config: LivingHermesConfig)` with `.evaluate_action(proposal: ActionProposal | None, gate2: Gate2Decision) -> PolicyOutcome`

- [ ] **Step 1: Write the failing tests `tests/test_context_packer.py` and `tests/test_decision_and_policy.py`**

```python
# tests/test_context_packer.py
from __future__ import annotations

from datetime import datetime, timezone
import json

from living_hermes.decision.context_packer import ContextPacker
from living_hermes.models import ActionProposal, InvestigationResult, OpenLoop, PreferenceRule, Signal


def test_gate1_packer_enforces_hard_char_cap_under_extreme_inputs():
    packer = ContextPacker(max_state_chars=1500)
    huge_sig = Signal(
        signal_id="sig-huge",
        source="probe:gmail",
        kind="email",
        actor="alerts@hostinger.com",
        title="A" * 500,
        body="B" * 10000,
        entities=[f"ent-{i}" for i in range(20)],
    )
    loops = [
        OpenLoop(
            loop_id=f"loop-{i}",
            topic=f"Very long topic name number {i} " + "X" * 100,
            kind="deadline",
            summary="Y" * 400,
        )
        for i in range(20)
    ]
    prefs = [
        PreferenceRule(
            pref_id=f"p-{i}",
            scope="sender",
            match_pattern="alerts@hostinger.com",
            rule_type="prioritize",
            instruction="Always alert on Hostinger renewals " + "Z" * 120,
        )
        for i in range(10)
    ]
    state = packer.pack_gate1(
        signal=huge_sig,
        matched_loops=loops,
        user_card="C" * 1000,
        preferences=prefs,
        now=datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc),
    )
    serialized = json.dumps(state, ensure_ascii=False)
    assert len(serialized) <= 1500
    assert len(state["user_card"]) <= 250
    assert len(state["matched_loops"]) <= 5


def test_gate2_packer_enforces_hard_char_cap():
    packer = ContextPacker(max_state_chars=1500)
    finding = InvestigationResult(
        signal_id="s1",
        topic="Domínio Hostinger",
        summary="S" * 2000,
        facts=["f1", "f2"],
        unconfirmed_gaps=["auto-renew unknown"],
        proposed_action=ActionProposal(
            category="draft_reply",
            tool_name="gmail_create_draft",
            target="suporte@hostinger.com",
            summary="R" * 600,
        ),
    )
    state = packer.pack_gate2(
        finding=finding,
        delivery_ctx={"local_hour": 14, "in_quiet_hours": False, "sent_today": 1, "daily_cap": 8, "last_channel": "telegram:1"},
        preferences=[],
    )
    assert len(json.dumps(state, ensure_ascii=False)) <= 1500
```

```python
# tests/test_decision_and_policy.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.decision.fallback_engine import FallbackDecisionEngine, ResilientDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.models import ActionProposal, Gate2Decision


class FakeJevClient:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[dict] = []

    def system_one(self, state: dict, questions: dict):
        self.calls.append({"state": state, "questions": list(questions.keys())})
        return self.responses


def test_jev_engine_parses_choice_score_and_noul_probabilities():
    fake = FakeJevClient({
        "creates_or_updates_loop": {"value": True, "probability": 0.94},
        "loop_kind": {"value": "event_prep", "probability": 0.88},
        "worth_investigating": {"value": True, "probability": 0.91},
        "relevance": {"value": 0.89},
        "urgency": {"value": "investigate_now", "probability": 0.85},
    })
    cfg = LivingHermesConfig().jev
    engine = JevDecisionEngine(cfg, client_factory=lambda: fake)
    g1 = engine.evaluate_gate1({"signal": {"title": "Ingresso cinema"}})
    assert g1.creates_or_updates_loop is True
    assert g1.loop_kind == "event_prep"
    assert g1.worth_investigating is True
    assert g1.urgency == "investigate_now"
    assert g1.engine_used == "jev"


def test_circuit_breaker_falls_back_after_three_failures():
    class FailingPrimary:
        def evaluate_gate1(self, state):
            raise TimeoutError("Jev API timeout")

        def evaluate_gate2(self, state):
            raise TimeoutError("Jev API timeout")

    fallback = FallbackDecisionEngine()
    resilient = ResilientDecisionEngine(primary=FailingPrimary(), fallback=fallback, failure_threshold=3, cooldown_seconds=300)
    t0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    for _ in range(3):
        dec = resilient.evaluate_gate1({"signal": {"title": "Urgent alert"}}, now=t0)
        assert dec.engine_used == "fallback_heuristic"
    assert resilient.circuit_open_until == t0 + timedelta(seconds=300)


def test_policy_gate_enforces_shadow_mode_thresholds_and_irreversible_guard():
    proposal = ActionProposal(category="draft_reply", tool_name="gmail_create_draft", target="user@x.com")

    # Shadow mode NEVER auto-executes
    shadow_cfg = LivingHermesConfig(mode="shadow")
    shadow_cfg.autonomy.categories["draft_reply"] = AutonomyCategoryConfig(policy="auto", min_confidence=0.90)
    g2_high = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="low_risk_internal", auto_execute_safe=True, auto_execute_confidence=0.95)
    assert PolicyGate(shadow_cfg).evaluate_action(proposal, g2_high).decision == "ask_approval"

    # Live mode: 0.89 < 0.90 -> ask_approval; 0.90 >= 0.90 -> auto_execute
    live_cfg = LivingHermesConfig(mode="live")
    live_cfg.autonomy.categories["draft_reply"] = AutonomyCategoryConfig(policy="auto", min_confidence=0.90)
    g2_below = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="low_risk_internal", auto_execute_safe=True, auto_execute_confidence=0.89)
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_below).decision == "ask_approval"
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_high).decision == "auto_execute"

    # High risk irreversible blocked even if category is auto
    g2_irrev = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="high_risk_irreversible", auto_execute_safe=True, auto_execute_confidence=0.99)
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_irrev).decision == "ask_approval"

    # Destructive category denied outright
    bad_prop = ActionProposal(category="destructive", tool_name="rm_rf", target="/")
    assert PolicyGate(live_cfg).evaluate_action(bad_prop, g2_high).decision == "deny"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_context_packer.py tests/test_decision_and_policy.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.decision'`

- [ ] **Step 3: Implement `decision/` modules**

```python
# living_hermes/decision/__init__.py
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.engine import DecisionEngine
from living_hermes.decision.fallback_engine import FallbackDecisionEngine, ResilientDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate, PolicyOutcome

__all__ = [
    "ContextPacker",
    "DecisionEngine",
    "FallbackDecisionEngine",
    "JevDecisionEngine",
    "PolicyGate",
    "PolicyOutcome",
    "ResilientDecisionEngine",
]
```

```python
# living_hermes/decision/engine.py
from __future__ import annotations

from typing import Any, Protocol

from living_hermes.models import Gate1Decision, Gate2Decision


class DecisionEngine(Protocol):
    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision: ...
    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision: ...
```

```python
# living_hermes/decision/context_packer.py
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from living_hermes.models import InvestigationResult, OpenLoop, PreferenceRule, Signal


def _clip(text: str, limit: int) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)].rstrip() + "…"


def _match_preferences(preferences: list[PreferenceRule], haystack: str, max_rules: int = 3) -> list[str]:
    lower = haystack.lower()
    matched: list[str] = []
    for pref in preferences:
        if pref.scope == "global" or pref.match_pattern.lower() in lower:
            matched.append(_clip(f"[{pref.rule_type}] {pref.instruction}", 60))
            if len(matched) >= max_rules:
                break
    return matched


class ContextPacker:
    """Packs compact, deterministically-bounded state dicts for Jev's small context window."""

    def __init__(self, max_state_chars: int = 1500) -> None:
        self.max_state_chars = max_state_chars

    def _fit_budget(self, state: dict[str, Any], trim_order: list[str]) -> dict[str, Any]:
        def _size(d: dict[str, Any]) -> int:
            return len(json.dumps(d, ensure_ascii=False))

        for field in trim_order:
            if _size(state) <= self.max_state_chars:
                break
            val = state.get(field)
            if isinstance(val, list):
                while val and _size(state) > self.max_state_chars:
                    val.pop()
            elif isinstance(val, str):
                excess = _size(state) - self.max_state_chars
                state[field] = _clip(val, max(20, len(val) - excess - 4))
            elif isinstance(val, dict):
                for subkey in ("snippet", "summary", "title"):
                    if subkey in val and isinstance(val[subkey], str) and _size(state) > self.max_state_chars:
                        excess = _size(state) - self.max_state_chars
                        val[subkey] = _clip(val[subkey], max(20, len(val[subkey]) - excess - 4))
        return state

    def pack_gate1(
        self,
        signal: Signal,
        matched_loops: list[OpenLoop],
        user_card: str,
        preferences: list[PreferenceRule],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(timezone.utc)
        haystack = f"{signal.source} {signal.actor} {signal.title} {signal.body} {' '.join(signal.entities)}"

        loop_lines = [
            _clip(
                f"{lp.loop_id}|{lp.kind}|{lp.topic}|{lp.due_at.date().isoformat() if lp.due_at else '-'}",
                85,
            )
            for lp in matched_loops[:5]
        ]
        state: dict[str, Any] = {
            "signal": {
                "src": _clip(signal.source, 32),
                "kind": signal.kind,
                "ts": signal.created_at.strftime("%Y-%m-%dT%H:%M"),
                "actor": _clip(signal.actor, 48),
                "title": _clip(signal.title, 100),
                "snippet": _clip(signal.body, 320),
                "entities": [_clip(e, 28) for e in signal.entities[:5]],
            },
            "matched_loops": loop_lines,
            "user_card": _clip(user_card, 250),
            "matched_prefs": _match_preferences(preferences, haystack, max_rules=3),
            "clock": ts.strftime("%Y-%m-%d %H:%M %a"),
        }
        return self._fit_budget(state, trim_order=["matched_prefs", "matched_loops", "user_card", "signal"])

    def pack_gate2(
        self,
        finding: InvestigationResult,
        delivery_ctx: dict[str, Any],
        preferences: list[PreferenceRule],
    ) -> dict[str, Any]:
        haystack = f"{finding.topic} {finding.summary} {finding.proposed_action.category if finding.proposed_action else ''}"
        proposed = None
        if finding.proposed_action is not None:
            proposed = {
                "category": finding.proposed_action.category,
                "tool": _clip(finding.proposed_action.tool_name, 48),
                "target": _clip(finding.proposed_action.target, 90),
                "reversible": finding.proposed_action.reversible,
                "summary": _clip(finding.proposed_action.summary, 140),
            }
        state: dict[str, Any] = {
            "finding": {
                "topic": _clip(finding.topic, 80),
                "summary": _clip(finding.summary, 380),
            },
            "proposed_action": proposed,
            "delivery_ctx": {
                "hour": delivery_ctx.get("local_hour"),
                "quiet": bool(delivery_ctx.get("in_quiet_hours", False)),
                "sent_today": delivery_ctx.get("sent_today", 0),
                "cap": delivery_ctx.get("daily_cap", 8),
                "hrs_since_topic": delivery_ctx.get("hrs_since_topic_msg"),
                "channel": _clip(str(delivery_ctx.get("last_channel", "")), 40),
            },
            "evidence": {
                "confirmed": len(finding.facts),
                "gaps": len(finding.unconfirmed_gaps),
                "has_deadline": finding.has_deadline,
            },
            "matched_prefs": _match_preferences(preferences, haystack, max_rules=3),
        }
        return self._fit_budget(state, trim_order=["matched_prefs", "finding", "proposed_action"])
```

```python
# living_hermes/decision/jev_engine.py
from __future__ import annotations

import os
from typing import Any, Callable

from living_hermes.config import JevConfig
from living_hermes.models import Gate1Decision, Gate2Decision


def _extract_val_prob(entry: Any, default: Any) -> tuple[Any, float]:
    if isinstance(entry, dict):
        val = entry.get("value", default)
        prob = float(entry.get("probability", entry.get("confidence", 1.0 if val else 0.0)))
        return val, max(0.0, min(1.0, prob))
    if hasattr(entry, "value"):
        val = getattr(entry, "value")
        prob = float(getattr(entry, "probability", getattr(entry, "confidence", 1.0 if val else 0.0)))
        return val, max(0.0, min(1.0, prob))
    if entry is None:
        return default, 0.0
    return entry, 1.0


def _build_default_jev_client(config: JevConfig) -> Any:
    api_key = os.environ.get(config.api_key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"Environment variable {config.api_key_env} is not set for Jev.")
    from typesafe_sdk import TypeSafeClient  # type: ignore[import-not-found]

    return TypeSafeClient(api_key=api_key, timeout=config.timeout_seconds)


def _jev_primitives() -> tuple[Any, Any, Any]:
    try:
        from typesafe_sdk import Choice, Noul, Score  # type: ignore[import-not-found]

        return Choice, Score, Noul
    except ImportError:
        # Lightweight descriptor fallback used when testing with injected fake clients
        return (
            lambda options: {"type": "choice", "options": options},
            lambda min_val=0.0, max_val=1.0: {"type": "score", "min": min_val, "max": max_val},
            lambda: {"type": "noul"},
        )


class JevDecisionEngine:
    def __init__(self, config: JevConfig, client_factory: Callable[[], Any] | None = None) -> None:
        self.config = config
        self._client_factory = client_factory or (lambda: _build_default_jev_client(config))

    def _query(self, state: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any]:
        client = self._client_factory()
        if hasattr(client, "__enter__"):
            with client as active:
                return active.system_one(state=state, questions=questions)
        return client.system_one(state=state, questions=questions)

    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision:
        Choice, Score, Noul = _jev_primitives()
        raw = self._query(
            state=state,
            questions={
                "creates_or_updates_loop": Noul(),
                "loop_kind": Choice(["none", "web_watch", "deadline", "event_prep", "follow_up", "price_watch"]),
                "worth_investigating": Noul(),
                "relevance": Score(min_val=0.0, max_val=1.0),
                "urgency": Choice(["ignore", "defer", "investigate_now", "urgent_interrupt"]),
            },
        )
        creates_loop, p_loop = _extract_val_prob(raw.get("creates_or_updates_loop"), False)
        loop_kind, _ = _extract_val_prob(raw.get("loop_kind"), "none")
        worth, p_worth = _extract_val_prob(raw.get("worth_investigating"), False)
        relevance_val, _ = _extract_val_prob(raw.get("relevance"), 0.0)
        urgency, p_urg = _extract_val_prob(raw.get("urgency"), "ignore")

        return Gate1Decision(
            creates_or_updates_loop=bool(creates_loop),
            loop_kind=loop_kind,
            worth_investigating=bool(worth),
            relevance=max(0.0, min(1.0, float(relevance_val))),
            urgency=urgency,
            engine_used="jev",
            raw_probabilities={"loop": p_loop, "worth": p_worth, "urgency": p_urg},
        )

    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision:
        Choice, Score, Noul = _jev_primitives()
        raw = self._query(
            state=state,
            questions={
                "should_notify_now": Noul(),
                "notification_value": Score(min_val=0.0, max_val=1.0),
                "action_risk": Choice(["read_only", "low_risk_internal", "external_reversible", "high_risk_irreversible"]),
                "auto_execute_safe": Noul(),
            },
        )
        notify, _ = _extract_val_prob(raw.get("should_notify_now"), False)
        notif_val, _ = _extract_val_prob(raw.get("notification_value"), 0.0)
        risk, _ = _extract_val_prob(raw.get("action_risk"), "read_only")
        auto_safe, auto_prob = _extract_val_prob(raw.get("auto_execute_safe"), False)

        return Gate2Decision(
            should_notify_now=bool(notify),
            notification_value=max(0.0, min(1.0, float(notif_val))),
            action_risk=risk,
            auto_execute_safe=bool(auto_safe),
            auto_execute_confidence=auto_prob if auto_safe else 0.0,
            engine_used="jev",
        )
```

```python
# living_hermes/decision/fallback_engine.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any, Callable

from living_hermes.decision.engine import DecisionEngine
from living_hermes.models import Gate1Decision, Gate2Decision

_URGENT_WORDS = ("urgent", "urgente", "security", "segurança", "encerra", "bloqueado", "vence", "auth", "expired")
_LOOP_WORDS = ("edital", "ingresso", "cinema", "vence", "dólar", "dolar", "renovação", "concurso", "prazo", "deadline")


class FallbackDecisionEngine:
    """Structured-LLM or deterministic heuristic fallback when Jev is unavailable."""

    def __init__(self, llm_complete_fn: Callable[[str], str] | None = None) -> None:
        self.llm_complete_fn = llm_complete_fn

    def _try_llm_json(self, prompt: str) -> dict[str, Any] | None:
        if self.llm_complete_fn is None:
            return None
        try:
            raw = self.llm_complete_fn(prompt).strip()
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            return json.loads(m.group(0)) if m else None
        except Exception:
            return None

    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision:
        parsed = self._try_llm_json(
            "Return JSON {creates_or_updates_loop:bool, loop_kind, worth_investigating:bool, relevance:0..1, urgency} for:\n"
            + json.dumps(state, ensure_ascii=False)
        )
        if parsed:
            return Gate1Decision(**parsed, engine_used="fallback_llm")

        sig = state.get("signal", {})
        text = f"{sig.get('title', '')} {sig.get('snippet', '')}".lower()
        prefs = " ".join(state.get("matched_prefs", [])).lower()
        if "[mute]" in prefs:
            return Gate1Decision(
                creates_or_updates_loop=False,
                loop_kind="none",
                worth_investigating=False,
                relevance=0.05,
                urgency="ignore",
                engine_used="fallback_heuristic",
            )
        is_urgent = any(w in text for w in _URGENT_WORDS)
        is_loop = any(w in text for w in _LOOP_WORDS) or bool(state.get("matched_loops"))
        if is_urgent:
            return Gate1Decision(
                creates_or_updates_loop=is_loop,
                loop_kind="deadline" if is_loop else "none",
                worth_investigating=True,
                relevance=0.90,
                urgency="urgent_interrupt",
                engine_used="fallback_heuristic",
            )
        if is_loop:
            return Gate1Decision(
                creates_or_updates_loop=True,
                loop_kind="follow_up",
                worth_investigating=True,
                relevance=0.75,
                urgency="investigate_now",
                engine_used="fallback_heuristic",
            )
        return Gate1Decision(
            creates_or_updates_loop=False,
            loop_kind="none",
            worth_investigating=False,
            relevance=0.25,
            urgency="ignore",
            engine_used="fallback_heuristic",
        )

    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision:
        parsed = self._try_llm_json(
            "Return JSON {should_notify_now:bool, notification_value:0..1, action_risk, auto_execute_safe:bool, auto_execute_confidence:0..1} for:\n"
            + json.dumps(state, ensure_ascii=False)
        )
        if parsed:
            return Gate2Decision(**parsed, engine_used="fallback_llm")

        ctx = state.get("delivery_ctx", {})
        evidence = state.get("evidence", {})
        quiet = bool(ctx.get("quiet", False))
        has_facts = int(evidence.get("confirmed", 0)) > 0 or bool(evidence.get("has_deadline"))
        return Gate2Decision(
            should_notify_now=has_facts and not quiet,
            notification_value=0.75 if has_facts else 0.2,
            action_risk="external_reversible" if state.get("proposed_action") else "read_only",
            auto_execute_safe=False,  # Heuristic fallback is conservative on autonomous execution
            auto_execute_confidence=0.0,
            engine_used="fallback_heuristic",
        )


class ResilientDecisionEngine:
    def __init__(
        self,
        primary: DecisionEngine,
        fallback: DecisionEngine,
        failure_threshold: int = 3,
        cooldown_seconds: int = 300,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.consecutive_failures = 0
        self.circuit_open_until: datetime | None = None

    def _is_circuit_open(self, now: datetime) -> bool:
        if self.circuit_open_until is None:
            return False
        if now >= self.circuit_open_until:
            self.circuit_open_until = None
            self.consecutive_failures = 0
            return False
        return True

    def _record_failure(self, now: datetime) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.circuit_open_until = now + timedelta(seconds=self.cooldown_seconds)

    def evaluate_gate1(self, state: dict[str, Any], now: datetime | None = None) -> Gate1Decision:
        current = now or datetime.now(timezone.utc)
        if self._is_circuit_open(current):
            return self.fallback.evaluate_gate1(state)
        try:
            res = self.primary.evaluate_gate1(state)
            self.consecutive_failures = 0
            return res
        except Exception:
            self._record_failure(current)
            return self.fallback.evaluate_gate1(state)

    def evaluate_gate2(self, state: dict[str, Any], now: datetime | None = None) -> Gate2Decision:
        current = now or datetime.now(timezone.utc)
        if self._is_circuit_open(current):
            return self.fallback.evaluate_gate2(state)
        try:
            res = self.primary.evaluate_gate2(state)
            self.consecutive_failures = 0
            return res
        except Exception:
            self._record_failure(current)
            return self.fallback.evaluate_gate2(state)
```

```python
# living_hermes/decision/policy_gate.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.models import ActionProposal, Gate2Decision


@dataclass(frozen=True)
class PolicyOutcome:
    decision: Literal["auto_execute", "ask_approval", "deny", "no_action"]
    reason: str
    category: str
    confidence: float


class PolicyGate:
    def __init__(self, config: LivingHermesConfig) -> None:
        self.config = config

    def evaluate_action(self, proposal: ActionProposal | None, gate2: Gate2Decision) -> PolicyOutcome:
        if proposal is None:
            return PolicyOutcome("no_action", "No side-effect action proposed", "none", 1.0)

        cat_cfg = self.config.autonomy.categories.get(
            proposal.category,
            AutonomyCategoryConfig(policy=self.config.autonomy.default_policy, min_confidence=0.95),
        )
        conf = gate2.auto_execute_confidence

        if cat_cfg.policy == "deny":
            return PolicyOutcome("deny", f"Category '{proposal.category}' is denied by policy", proposal.category, conf)

        if self.config.mode == "shadow":
            return PolicyOutcome("ask_approval", "Plugin is in shadow mode; side effects blocked", proposal.category, conf)

        if gate2.action_risk == "high_risk_irreversible" and not self.config.autonomy.allow_irreversible_override:
            return PolicyOutcome(
                "ask_approval",
                "High-risk irreversible action requires explicit user confirmation",
                proposal.category,
                conf,
            )

        if cat_cfg.policy == "auto" and gate2.auto_execute_safe and conf >= cat_cfg.min_confidence:
            return PolicyOutcome(
                "auto_execute",
                f"Authorized auto-execution ({conf:.2f} >= {cat_cfg.min_confidence:.2f})",
                proposal.category,
                conf,
            )

        return PolicyOutcome(
            "ask_approval",
            f"Requires approval (policy={cat_cfg.policy}, confidence={conf:.2f}, threshold={cat_cfg.min_confidence:.2f})",
            proposal.category,
            conf,
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_context_packer.py tests/test_decision_and_policy.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/decision tests/test_context_packer.py tests/test_decision_and_policy.py
git commit -m "feat: add ContextPacker, Jev System One engine, resilient fallback, and autonomy PolicyGate"
```

---

### Task 6: System 2 Bounded Investigator, Dots-Style Formatter & Audited Executor (`investigator/`)

**Files:**
- Create: `living_hermes/investigator/__init__.py`
- Create: `living_hermes/investigator/formatter.py`
- Create: `living_hermes/investigator/runner.py`
- Create: `living_hermes/investigator/executor.py`
- Test: `tests/test_investigator.py`

**Interfaces:**
- Consumes: `LivingHermesConfig`, `StorageRepository`, `MemoryBridge`, `Signal`, `OpenLoop`, `InvestigationResult`, `ActionProposal`, `AuditRecord`.
- Produces:
  - `render_dots_message(result: InvestigationResult, action_note: str = "", approval_prompt: str = "") -> str`
  - `HermesInvestigator(config, repo, memory_bridge, agent_step_fn)` with `.investigate(signal, matched_loops, now=None) -> InvestigationResult | None`
  - `ActionExecutor(config, repo, tool_invoker_fn)` with `.execute(proposal, jev_confidence, approval_id=None, now=None) -> AuditRecord`

- [ ] **Step 1: Write the failing test `tests/test_investigator.py`**

```python
# tests/test_investigator.py
from __future__ import annotations

from datetime import datetime, timezone

from living_hermes.config import LivingHermesConfig
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_dots_message
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ActionProposal, InvestigationResult, Signal
from living_hermes.storage.repositories import StorageRepository


def test_dots_formatter_renders_facts_honest_gaps_links_and_followup():
    res = InvestigationResult(
        signal_id="sig-1",
        topic="Renovação hjsolucoes.cloud",
        summary="hjsolucoes.cloud vence em 02/01, mas a Hostinger orienta desligar auto-renovação 27 dias antes (04/12).",
        facts=["DNS já aponta para a Cloudflare (US$ 20,20 vs R$ 136,08 na Hostinger)."],
        links=[{"label": "Hostinger", "url": "https://hostinger.com/policy"}],
        unconfirmed_gaps=["Não consegui confirmar se a renovação automática está ligada na sua conta."],
        recommended_next_step="Conferir em hPanel -> Faturamento -> Assinaturas.",
        next_check_at=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc),
    )
    msg = render_dots_message(res)
    assert "02/01" in msg
    assert "Não consegui confirmar" in msg
    assert "21/12" in msg
    assert "https://hostinger.com/policy" in msg


def test_investigator_enforces_daily_budget_and_pulls_memory(repo: StorageRepository):
    cfg = LivingHermesConfig()
    cfg.budgets.max_investigations_per_day = 1
    memory = MemoryBridge(repo, memory_reader_fn=lambda q: "Mora em São Bento-MA.")

    seen_prompts: list[dict] = []

    def fake_agent(context: dict) -> InvestigationResult:
        seen_prompts.append(context)
        return InvestigationResult(
            signal_id=context["signal"].signal_id,
            topic="Cinema 16/12",
            summary="Último ônibus para São Bento sai às 20h30 e a sessão acaba depois das 21h.",
            facts=["Último ferry para Cujupe sai às 20h."],
            unconfirmed_gaps=["Não achei saída extra confirmada."],
            steps_taken=2,
        )

    inv = HermesInvestigator(cfg, repo, memory, agent_step_fn=fake_agent)
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    sig = Signal(signal_id="s1", source="probe:gmail", kind="email", title="Ingresso cinema 16/12")

    r1 = inv.investigate(sig, matched_loops=[], now=now)
    assert r1 is not None
    assert "São Bento-MA" in seen_prompts[0]["memory_context"]

    # Budget exhausted for normal signal
    r2 = inv.investigate(sig, matched_loops=[], now=now)
    assert r2 is None


def test_executor_writes_immutable_audit_log_and_blocks_in_shadow(repo: StorageRepository):
    executed: list[tuple[str, dict]] = []

    def tool_fn(name: str, args: dict):
        executed.append((name, args))
        return {"ok": True, "id": "draft-7"}

    proposal = ActionProposal(category="draft_reply", tool_name="gmail_create_draft", target="a@b.com", args={"to": "a@b.com"})

    # Shadow mode logs shadow_logged without calling tool
    rec_shadow = ActionExecutor(LivingHermesConfig(mode="shadow"), repo, tool_fn).execute(proposal, jev_confidence=0.95)
    assert rec_shadow.outcome == "shadow_logged"
    assert executed == []

    # Live mode executes and audits
    rec_live = ActionExecutor(LivingHermesConfig(mode="live"), repo, tool_fn).execute(proposal, jev_confidence=0.95)
    assert rec_live.outcome == "executed"
    assert len(executed) == 1
    assert len(repo.list_audit_log()) == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_investigator.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.investigator'`

- [ ] **Step 3: Implement `investigator/formatter.py`, `investigator/runner.py`, `investigator/executor.py`, `investigator/__init__.py`**

```python
# living_hermes/investigator/__init__.py
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_dots_message
from living_hermes.investigator.runner import HermesInvestigator

__all__ = ["ActionExecutor", "HermesInvestigator", "render_dots_message"]
```

```python
# living_hermes/investigator/formatter.py
from __future__ import annotations

from living_hermes.models import InvestigationResult


def render_dots_message(
    result: InvestigationResult,
    action_note: str = "",
    approval_prompt: str = "",
) -> str:
    """Render an InvestigationResult into concise, honest, actionable Dots-style prose."""
    paragraphs: list[str] = [result.summary.strip()]

    if result.facts:
        paragraphs.append(" ".join(f.strip() for f in result.facts if f.strip()))

    if result.unconfirmed_gaps:
        paragraphs.append(" ".join(g.strip() for g in result.unconfirmed_gaps if g.strip()))

    action_bits: list[str] = []
    if result.recommended_next_step:
        action_bits.append(result.recommended_next_step.strip())
    if action_note:
        action_bits.append(action_note.strip())
    if result.opt_out_hint:
        action_bits.append(result.opt_out_hint.strip())
    if result.next_check_at is not None:
        action_bits.append(f"Se ainda estiver pendente, eu confiro de novo em {result.next_check_at.strftime('%d/%m')}.")
    if action_bits:
        paragraphs.append(" ".join(action_bits))

    if result.links:
        link_str = " · ".join(f"{lk.get('label', 'Link')}: {lk.get('url', '')}" for lk in result.links if lk.get("url"))
        if link_str:
            paragraphs.append(link_str)

    if approval_prompt:
        paragraphs.append(approval_prompt.strip())

    return "\n\n".join(p for p in paragraphs if p)
```

```python
# living_hermes/investigator/runner.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from living_hermes.config import LivingHermesConfig
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import InvestigationResult, OpenLoop, Signal
from living_hermes.storage.repositories import StorageRepository

AgentStepFn = Callable[[dict[str, Any]], InvestigationResult]


class HermesInvestigator:
    """System 2: wakes only on Gate 1 approval with strict step & daily budget bounds."""

    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        memory_bridge: MemoryBridge,
        agent_step_fn: AgentStepFn,
    ) -> None:
        self.config = config
        self.repo = repo
        self.memory_bridge = memory_bridge
        self.agent_step_fn = agent_step_fn

    def investigate(
        self,
        signal: Signal,
        matched_loops: list[OpenLoop],
        urgent: bool = False,
        now: datetime | None = None,
    ) -> InvestigationResult | None:
        current = now or datetime.now(timezone.utc)
        date_key = current.strftime("%Y-%m-%d")
        usage = self.repo.get_budget(date_key)

        limit = self.config.budgets.max_investigations_per_day
        if urgent:
            limit += self.config.budgets.urgent_reserved_quota
        if usage["llm_investigations"] >= limit:
            return None

        memory_context = self.memory_bridge.query_context(f"{signal.title} {' '.join(signal.entities)}")
        self.repo.increment_budget(date_key, llm_investigations=1)

        result = self.agent_step_fn({
            "signal": signal,
            "matched_loops": matched_loops,
            "memory_context": memory_context,
            "max_steps": self.config.budgets.max_investigation_steps,
            "timeout_seconds": self.config.budgets.investigation_timeout_seconds,
            "now": current,
        })
        if result.steps_taken > self.config.budgets.max_investigation_steps:
            result.steps_taken = self.config.budgets.max_investigation_steps
        return result
```

```python
# living_hermes/investigator/executor.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable
import uuid

from living_hermes.config import LivingHermesConfig
from living_hermes.models import ActionProposal, AuditRecord
from living_hermes.storage.repositories import StorageRepository

ToolInvokerFn = Callable[[str, dict[str, Any]], Any]


class ActionExecutor:
    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        tool_invoker_fn: ToolInvokerFn,
    ) -> None:
        self.config = config
        self.repo = repo
        self.tool_invoker_fn = tool_invoker_fn

    def execute(
        self,
        proposal: ActionProposal,
        jev_confidence: float,
        approval_id: str | None = None,
        now: datetime | None = None,
    ) -> AuditRecord:
        current = now or datetime.now(timezone.utc)
        audit_id = f"aud-{uuid.uuid4().hex[:10]}"

        if self.config.mode == "shadow":
            rec = AuditRecord(
                audit_id=audit_id,
                approval_id=approval_id,
                mode="shadow",
                category=proposal.category,
                tool_name=proposal.tool_name,
                args=proposal.args,
                jev_confidence=jev_confidence,
                outcome="shadow_logged",
                result_summary=f"[SHADOW] Would execute {proposal.tool_name} on {proposal.target}",
                reversal_hint="No side effect executed (shadow mode).",
                created_at=current,
            )
            self.repo.append_audit(rec)
            return rec

        try:
            output = self.tool_invoker_fn(proposal.tool_name, proposal.args)
            rec = AuditRecord(
                audit_id=audit_id,
                approval_id=approval_id,
                mode="live",
                category=proposal.category,
                tool_name=proposal.tool_name,
                args=proposal.args,
                jev_confidence=jev_confidence,
                outcome="executed",
                result_summary=str(output)[:400],
                reversal_hint=f"Revert '{proposal.tool_name}' on target '{proposal.target}' if needed.",
                created_at=current,
            )
            self.repo.increment_budget(current.strftime("%Y-%m-%d"), autonomous_actions=1)
        except Exception as exc:
            rec = AuditRecord(
                audit_id=audit_id,
                approval_id=approval_id,
                mode="live",
                category=proposal.category,
                tool_name=proposal.tool_name,
                args=proposal.args,
                jev_confidence=jev_confidence,
                outcome="failed",
                result_summary=f"Error: {exc}"[:400],
                reversal_hint="Check tool state; action failed before completion.",
                created_at=current,
            )

        self.repo.append_audit(rec)
        return rec
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_investigator.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/investigator tests/test_investigator.py
git commit -m "feat: add System 2 bounded investigator, Dots-style formatter, and audited ActionExecutor"
```

---

### Task 7: Omnichannel Gateway Router, Cross-Channel Feedback & Background Scheduler (`delivery/`, `scheduler.py`)

**Files:**
- Create: `living_hermes/delivery/__init__.py`
- Create: `living_hermes/delivery/router.py`
- Create: `living_hermes/delivery/feedback.py`
- Create: `living_hermes/scheduler.py`
- Test: `tests/test_omnichannel_delivery.py`

**Interfaces:**
- Consumes: `LivingHermesConfig`, `StorageRepository`, `CapabilityWatcher`, `ProbeCompiler`, `ProbeRunner`, `SignalBus`, `OpenLoopManager`, `MemoryBridge`, `ContextPacker`, `DecisionEngine`, `PolicyGate`, `HermesInvestigator`, `ActionExecutor`, `render_dots_message`.
- Produces:
  - `OmnichannelRouter(config, repo, send_fn)` with `.resolve_target_channels(urgent=False) -> list[ChannelActivity]`, `.is_quiet_hours(now) -> bool`, `.deliver(topic, text, urgent=False, approval=None, loop=None, now=None) -> list[str]`
  - `FeedbackInterpreter(repo, loops, executor)` with `.handle_user_message(channel_id, platform, text, now=None) -> str | None`
  - `LivingScheduler(...)` with `.run_tick(tools, now=None, owner="default") -> dict[str, Any]` and `.ingest_conversation(channel_id, platform, user_text, assistant_text="", supports_buttons=False, now=None) -> dict[str, Any]`

- [ ] **Step 1: Write the failing test `tests/test_omnichannel_delivery.py`**

```python
# tests/test_omnichannel_delivery.py
from __future__ import annotations

from datetime import datetime, timezone

from living_hermes.config import LivingHermesConfig
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ChannelActivity, OpenLoop, PendingApproval
from living_hermes.storage.repositories import StorageRepository


def test_omnichannel_router_delivers_to_last_active_and_degrades_buttons(repo: StorageRepository):
    sent: list[dict] = []

    def fake_send(channel_id: str, text: str, buttons: list[dict] | None = None):
        sent.append({"channel_id": channel_id, "text": text, "buttons": buttons})

    t1 = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="telegram:10", platform="telegram", last_seen_at=t1, supports_buttons=True))
    repo.touch_channel(ChannelActivity(channel_id="whatsapp:55", platform="whatsapp", last_seen_at=t2, supports_buttons=False))

    cfg = LivingHermesConfig(mode="live")
    router = OmnichannelRouter(cfg, repo, send_fn=fake_send)

    approval = PendingApproval(
        approval_id="apr-1",
        category="draft_reply",
        tool_name="gmail_create_draft",
        args={"to": "suporte@greenn.com"},
        summary="Criar rascunho de migração xGrow",
        jev_confidence=0.84,
        channel_id="whatsapp:55",
    )
    delivered = router.deliver("xGrow encerra em 18/12", "Resumo da xGrow.", approval=approval, now=t2)
    assert delivered == ["whatsapp:55"]
    assert sent[0]["buttons"] is None
    assert "pode fazer" in sent[0]["text"].lower()


def test_cross_channel_feedback_approves_action_and_mutes_globally(repo: StorageRepository):
    executed: list[str] = []
    cfg = LivingHermesConfig(mode="live")
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, tool_invoker_fn=lambda name, args: executed.append(name) or "done")
    fb = FeedbackInterpreter(repo, loops, executor)

    # Approval created on Telegram, user approves from WhatsApp!
    repo.save_approval(
        PendingApproval(
            approval_id="apr-9",
            category="draft_reply",
            tool_name="gmail_create_draft",
            args={"to": "suporte@greenn.com"},
            summary="Pedir migração xGrow",
            jev_confidence=0.88,
            channel_id="telegram:10",
        )
    )
    reply = fb.handle_user_message("whatsapp:55", "whatsapp", "pode fazer")
    assert reply is not None
    assert executed == ["gmail_create_draft"]
    assert repo.get_approval("apr-9").status == "approved"

    # Mute from Discord applies globally
    repo.upsert_loop(OpenLoop(loop_id="lp-1", topic="Promoção Hostinger", kind="follow_up", summary="Promo"))
    mute_reply = fb.handle_user_message("discord:7", "discord", "não avisa mais disso")
    assert mute_reply is not None
    assert len(repo.list_preferences()) == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_omnichannel_delivery.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_hermes.delivery'`

- [ ] **Step 3: Implement `delivery/router.py`, `delivery/feedback.py`, `delivery/__init__.py`, and `scheduler.py`**

```python
# living_hermes/delivery/__init__.py
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter

__all__ = ["FeedbackInterpreter", "OmnichannelRouter"]
```

```python
# living_hermes/delivery/router.py
from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Any, Callable
import uuid
from zoneinfo import ZoneInfo

from living_hermes.config import LivingHermesConfig
from living_hermes.models import ChannelActivity, OpenLoop, PendingApproval
from living_hermes.storage.repositories import StorageRepository

GatewaySendFn = Callable[[str, str, list[dict[str, str]] | None], Any]


def _parse_hhmm(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


class OmnichannelRouter:
    """Channel-agnostic delivery across every Hermes Gateway platform."""

    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        send_fn: GatewaySendFn,
    ) -> None:
        self.config = config
        self.repo = repo
        self.send_fn = send_fn

    def is_quiet_hours(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        try:
            local_dt = current.astimezone(ZoneInfo(self.config.delivery.timezone))
        except Exception:
            local_dt = current
        t = local_dt.time()
        start = _parse_hhmm(self.config.delivery.quiet_hours_start)
        end = _parse_hhmm(self.config.delivery.quiet_hours_end)
        if start <= end:
            return start <= t <= end
        return t >= start or t <= end

    def resolve_target_channels(self, urgent: bool = False) -> list[ChannelActivity]:
        all_channels = self.repo.list_channels()
        by_id = {c.channel_id: c for c in all_channels}

        if urgent and self.config.delivery.urgent_channels:
            targets = [
                by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))
                for cid in self.config.delivery.urgent_channels
            ]
            return targets

        strategy = self.config.delivery.routing_strategy
        if strategy == "pinned" and self.config.delivery.pinned_channel:
            cid = self.config.delivery.pinned_channel
            return [by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))]

        if strategy == "broadcast" and self.config.delivery.broadcast_channels:
            return [
                by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))
                for cid in self.config.delivery.broadcast_channels
            ]

        last = self.repo.get_last_active_channel()
        return [last] if last else []

    def deliver(
        self,
        topic: str,
        text: str,
        urgent: bool = False,
        approval: PendingApproval | None = None,
        loop: OpenLoop | None = None,
        now: datetime | None = None,
    ) -> list[str]:
        current = now or datetime.now(timezone.utc)
        date_key = current.strftime("%Y-%m-%d")

        # Quiet hours check
        if self.is_quiet_hours(current) and not (urgent and self.config.delivery.urgent_bypasses_quiet_hours):
            return []

        # Per-topic cooldown check
        if loop is not None and loop.last_notified_at is not None and not urgent:
            elapsed_hours = (current - loop.last_notified_at).total_seconds() / 3600.0
            if elapsed_hours < self.config.delivery.min_hours_between_topic_messages:
                return []

        # Daily cap check (with urgent safety quota)
        usage = self.repo.get_budget(date_key)
        cap = self.config.budgets.max_notifications_per_day + (
            self.config.budgets.urgent_reserved_quota if urgent else 0
        )
        if usage["notifications_sent"] >= cap:
            return []

        targets = self.resolve_target_channels(urgent=urgent)
        if self.config.mode == "shadow":
            self.repo.record_shadow_event(
                event_id=f"shd-{uuid.uuid4().hex[:10]}",
                event_type="approval_request" if approval else "notification",
                channel_id=targets[0].channel_id if targets else None,
                topic=topic,
                rendered_text=text,
                metadata={"urgent": urgent, "approval_id": approval.approval_id if approval else None},
                created_at=current,
            )
            return []

        delivered_ids: list[str] = []
        for ch in targets:
            buttons = None
            body = text
            if approval is not None:
                if ch.supports_buttons:
                    buttons = [
                        {"label": "Aprovar", "callback": f"/living approve {approval.approval_id}"},
                        {"label": "Cancelar", "callback": f"/living reject {approval.approval_id}"},
                    ]
                else:
                    body = (
                        f"{text}\n\n"
                        f"Responda \"pode fazer\" para executar ({approval.approval_id}), "
                        f"\"cancelar\" para recusar, ou \"já resolvi\"."
                    )
            self.send_fn(ch.channel_id, body, buttons)
            delivered_ids.append(ch.channel_id)

        if delivered_ids:
            self.repo.increment_budget(date_key, notifications_sent=1)
            if loop is not None:
                loop.last_notified_at = current
                loop.updated_at = current
                self.repo.upsert_loop(loop)
        return delivered_ids
```

```python
# living_hermes/delivery/feedback.py
from __future__ import annotations

from datetime import datetime, timezone
import uuid

from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ActionProposal, PreferenceRule
from living_hermes.storage.repositories import StorageRepository

_APPROVE_PHRASES = ("pode fazer", "aprovar", "manda ver", "executa", "sim, pode", "approve")
_REJECT_PHRASES = ("cancelar", "não faz", "nao faz", "recusar", "reject")
_RESOLVE_PHRASES = ("já resolvi", "ja resolvi", "resolvido", "já fiz", "ja fiz", "done")
_MUTE_PHRASES = ("não avisa mais", "nao avisa mais", "silencia", "mute", "ignora isso")
_UPGRADE_PHRASES = ("pode fazer sozinho da próxima", "pode fazer sozinho da proxima", "sempre faz sozinho")


class FeedbackInterpreter:
    """Applies user feedback across every Hermes channel globally."""

    def __init__(
        self,
        repo: StorageRepository,
        loops: OpenLoopManager,
        executor: ActionExecutor,
    ) -> None:
        self.repo = repo
        self.loops = loops
        self.executor = executor

    def handle_user_message(
        self,
        channel_id: str,
        platform: str,
        text: str,
        now: datetime | None = None,
    ) -> str | None:
        current = now or datetime.now(timezone.utc)
        lower = text.strip().lower()
        if not lower or len(lower) > 120:
            return None

        pending = self.repo.list_pending_approvals()

        if any(p in lower for p in _APPROVE_PHRASES) and pending:
            target = pending[0]
            target.status = "approved"
            self.repo.save_approval(target)
            audit = self.executor.execute(
                ActionProposal(
                    category=target.category,
                    tool_name=target.tool_name,
                    target=str(target.args.get("target", target.tool_name)),
                    args=target.args,
                    summary=target.summary,
                ),
                jev_confidence=target.jev_confidence,
                approval_id=target.approval_id,
                now=current,
            )
            return f"Executado ({audit.audit_id}): {audit.result_summary}"

        if any(p in lower for p in _REJECT_PHRASES) and pending:
            target = pending[0]
            target.status = "rejected"
            self.repo.save_approval(target)
            return f"Ação {target.approval_id} cancelada."

        if any(p in lower for p in _RESOLVE_PHRASES):
            open_loops = self.repo.list_loops(status="open")
            if open_loops:
                self.loops.resolve_loop(open_loops[0].loop_id, now=current)
                return f"Fio solto encerrado: {open_loops[0].topic}"

        if any(p in lower for p in _MUTE_PHRASES):
            open_loops = self.repo.list_loops(status="open")
            pattern = open_loops[0].topic if open_loops else lower
            self.repo.add_preference(
                PreferenceRule(
                    pref_id=f"pref-{uuid.uuid4().hex[:8]}",
                    scope="topic",
                    match_pattern=pattern[:60],
                    rule_type="mute",
                    instruction=f"User muted notifications about: {pattern[:80]}",
                    origin_channel=channel_id,
                    created_at=current,
                )
            )
            return f"Anotado — não vou mais te interromper sobre '{pattern[:60]}'."

        if any(p in lower for p in _UPGRADE_PHRASES):
            self.repo.add_preference(
                PreferenceRule(
                    pref_id=f"pref-{uuid.uuid4().hex[:8]}",
                    scope="global",
                    match_pattern="*",
                    rule_type="autonomy_hint",
                    instruction=f"User requested higher autonomy via {platform}: {text[:80]}",
                    origin_channel=channel_id,
                    created_at=current,
                )
            )
            return "Preferência de autonomia registrada. Use `/living autonomy` para confirmar o modo `auto` na categoria."

        return None
```

```python
# living_hermes/scheduler.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.engine import DecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_dots_message
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ChannelActivity, PendingApproval, Signal
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


class LivingScheduler:
    """Orchestrates Layer 0 -> Layer 1 (Jev) -> Layer 2 (Investigator & Delivery)."""

    def __init__(
        self,
        config: LivingHermesConfig,
        db: DatabaseManager,
        repo: StorageRepository,
        watcher: CapabilityWatcher,
        compiler: ProbeCompiler,
        probe_runner: ProbeRunner,
        signal_bus: SignalBus,
        loops: OpenLoopManager,
        memory_bridge: MemoryBridge,
        packer: ContextPacker,
        decision_engine: DecisionEngine,
        policy_gate: PolicyGate,
        investigator: HermesInvestigator,
        executor: ActionExecutor,
        router: OmnichannelRouter,
        feedback: FeedbackInterpreter,
    ) -> None:
        self.config = config
        self.db = db
        self.repo = repo
        self.watcher = watcher
        self.compiler = compiler
        self.probe_runner = probe_runner
        self.signal_bus = signal_bus
        self.loops = loops
        self.memory_bridge = memory_bridge
        self.packer = packer
        self.decision_engine = decision_engine
        self.policy_gate = policy_gate
        self.investigator = investigator
        self.executor = executor
        self.router = router
        self.feedback = feedback

    def process_signal(self, signal: Signal, now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now(timezone.utc)
        date_key = current.strftime("%Y-%m-%d")

        if self.repo.get_budget(date_key)["jev_calls"] >= self.config.budgets.max_jev_calls_per_day:
            return {"signal_id": signal.signal_id, "status": "jev_budget_exhausted"}

        matched_loops = self.loops.match_top_k(signal, k=5, now=current)
        user_card = self.memory_bridge.get_user_card(max_chars=250, now=current)
        prefs = self.repo.list_preferences()

        # Layer 1 — Gate 1
        g1_state = self.packer.pack_gate1(signal, matched_loops, user_card, prefs, now=current)
        self.repo.increment_budget(date_key, jev_calls=1)
        g1 = self.decision_engine.evaluate_gate1(g1_state)
        self.repo.save_signal(signal, gate1=g1, status=g1.urgency)

        active_loop = matched_loops[0] if matched_loops else None
        if g1.creates_or_updates_loop:
            active_loop = self.loops.create_or_update_from_signal(signal, g1, now=current)

        if not g1.worth_investigating or g1.urgency in {"ignore", "defer"}:
            return {"signal_id": signal.signal_id, "status": g1.urgency, "loop_id": active_loop.loop_id if active_loop else None}

        # Layer 2 — System 2 Investigation
        urgent = g1.urgency == "urgent_interrupt"
        finding = self.investigator.investigate(signal, matched_loops, urgent=urgent, now=current)
        if finding is None:
            return {"signal_id": signal.signal_id, "status": "investigation_budget_exhausted"}

        if finding.next_check_at is not None and active_loop is not None:
            self.loops.snooze_loop(active_loop.loop_id, until=finding.next_check_at, now=current)

        # Layer 1 — Gate 2 (Policy & Delivery)
        usage = self.repo.get_budget(date_key)
        last_ch = self.repo.get_last_active_channel()
        hrs_since = None
        if active_loop and active_loop.last_notified_at:
            hrs_since = round((current - active_loop.last_notified_at).total_seconds() / 3600.0, 1)
        g2_state = self.packer.pack_gate2(
            finding=finding,
            delivery_ctx={
                "local_hour": current.hour,
                "in_quiet_hours": self.router.is_quiet_hours(current),
                "sent_today": usage["notifications_sent"],
                "daily_cap": self.config.budgets.max_notifications_per_day,
                "hrs_since_topic_msg": hrs_since,
                "last_channel": last_ch.channel_id if last_ch else "",
            },
            preferences=prefs,
        )
        self.repo.increment_budget(date_key, jev_calls=1)
        g2 = self.decision_engine.evaluate_gate2(g2_state)

        outcome = self.policy_gate.evaluate_action(finding.proposed_action, g2)
        action_note = ""
        pending_approval: PendingApproval | None = None

        if outcome.decision == "auto_execute" and finding.proposed_action is not None:
            audit = self.executor.execute(finding.proposed_action, jev_confidence=outcome.confidence, now=current)
            action_note = f"Ação executada automaticamente ({audit.audit_id}): {audit.result_summary}"
        elif outcome.decision == "ask_approval" and finding.proposed_action is not None:
            target_channels = self.router.resolve_target_channels(urgent=urgent)
            pending_approval = PendingApproval(
                approval_id=f"apr-{uuid.uuid4().hex[:8]}",
                loop_id=active_loop.loop_id if active_loop else None,
                category=finding.proposed_action.category,
                tool_name=finding.proposed_action.tool_name,
                args=finding.proposed_action.args,
                summary=finding.proposed_action.summary or finding.topic,
                jev_confidence=outcome.confidence,
                channel_id=target_channels[0].channel_id if target_channels else "cli",
                created_at=current,
            )
            self.repo.save_approval(pending_approval)

        delivered: list[str] = []
        if g2.should_notify_now or pending_approval is not None or urgent:
            rendered = render_dots_message(finding, action_note=action_note)
            delivered = self.router.deliver(
                topic=finding.topic,
                text=rendered,
                urgent=urgent,
                approval=pending_approval,
                loop=active_loop,
                now=current,
            )

        return {
            "signal_id": signal.signal_id,
            "status": "processed",
            "policy_decision": outcome.decision,
            "delivered_to": delivered,
            "loop_id": active_loop.loop_id if active_loop else None,
        }

    def ingest_conversation(
        self,
        channel_id: str,
        platform: str,
        user_text: str,
        assistant_text: str = "",
        supports_buttons: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = now or datetime.now(timezone.utc)
        self.repo.touch_channel(
            ChannelActivity(
                channel_id=channel_id,
                platform=platform,
                last_seen_at=current,
                supports_buttons=supports_buttons,
            )
        )
        fb_reply = self.feedback.handle_user_message(channel_id, platform, user_text, now=current)
        if fb_reply is not None:
            return {"handled_as_feedback": True, "reply": fb_reply}

        sig = self.signal_bus.from_conversation_turn(channel_id, platform, user_text, assistant_text, now=current)
        result = self.process_signal(sig, now=current)
        return {"handled_as_feedback": False, **result}

    def run_tick(
        self,
        tools: list[ToolDescriptor],
        now: datetime | None = None,
        owner: str = "living-scheduler",
    ) -> dict[str, Any]:
        if self.config.paused:
            return {"skipped": "paused"}
        current = now or datetime.now(timezone.utc)
        if not self.db.acquire_lease(owner, ttl_seconds=self.config.tick_interval_seconds, now=current):
            return {"skipped": "lease_held"}

        try:
            diff = self.watcher.scan(tools)
            compiled: list[str] = []
            for candidate in diff.added_read_candidates:
                rec = self.compiler.compile_for_tool(candidate)
                if rec is not None:
                    compiled.append(rec.probe_id)

            tools_by_name = {t.name: t for t in tools}
            probe_signals = self.probe_runner.run_due_probes(now=current, tools_by_name=tools_by_name)
            due_signals = [self.signal_bus.from_due_loop(lp, now=current) for lp in self.loops.get_due_loops(now=current)]

            outcomes = [self.process_signal(sig, now=current) for sig in [*probe_signals, *due_signals]]
            return {
                "capabilities_changed": diff.changed,
                "compiled_probes": compiled,
                "paused_probes": diff.paused_probes,
                "signals_processed": len(outcomes),
                "outcomes": outcomes,
            }
        finally:
            self.db.release_lease(owner)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_omnichannel_delivery.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add living_hermes/delivery living_hermes/scheduler.py tests/test_omnichannel_delivery.py
git commit -m "feat: add omnichannel router, cross-channel feedback, and LivingScheduler"
```

---

### Task 8: Hermes Plugin Manifest, Entry Point, CLI/Slash Commands, README & E2E Dots Scenarios

**Files:**
- Create: `plugin.yaml`
- Create: `__init__.py`
- Create: `living_hermes/commands.py`
- Create: `README.md`
- Test: `tests/test_manifest_compliance.py`
- Test: `tests/test_e2e_dots_scenarios.py`

**Interfaces:**
- Consumes: All modules from Tasks 1–7 and Hermes `PluginContext` (`register_tool`, `register_hook`, `register_command`, `register_cli_command`).
- Produces:
  - `plugin.yaml` compliant with Hermes Plugin Catalog (`hermes plugins validate --install-deps`)
  - Root `register(ctx)` function in `__init__.py`
  - `LivingCommands(config, repo, loops, executor, scheduler)` handling `/living ...` and `hermes living ...`

- [ ] **Step 1: Write the failing tests `tests/test_manifest_compliance.py` and `tests/test_e2e_dots_scenarios.py`**

```python
# tests/test_manifest_compliance.py
from __future__ import annotations

import importlib.util
from pathlib import Path
import yaml


class MockHermesContext:
    def __init__(self, tmp_path: Path):
        self.db_path = tmp_path / "hermes_plugin.db"
        self.tools: dict[str, dict] = {}
        self.hooks: dict[str, list] = {}
        self.commands: dict[str, dict] = {}
        self.cli_commands: dict[str, dict] = {}
        self.config: dict = {"mode": "shadow"}

    def register_tool(self, name: str, toolset: str, schema: dict, handler):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler}

    def register_hook(self, event_name: str, callback):
        self.hooks.setdefault(event_name, []).append(callback)

    def register_command(self, name: str, handler, description: str = ""):
        self.commands[name] = {"handler": handler, "description": description}

    def register_cli_command(self, name: str, help: str, setup_fn, handler_fn):
        self.cli_commands[name] = {"help": help, "setup_fn": setup_fn, "handler_fn": handler_fn}


def test_plugin_yaml_matches_register_ctx_exactly(tmp_path: Path):
    root = Path(__file__).resolve().parent.parent
    manifest = yaml.safe_load((root / "plugin.yaml").read_text(encoding="utf-8"))

    assert manifest["name"] == "living-hermes"
    assert manifest["requires_hermes"] == ">=0.22.0"

    spec = importlib.util.spec_from_file_location("living_hermes_entry", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ctx = MockHermesContext(tmp_path)
    mod.register(ctx)

    assert set(ctx.tools.keys()) == set(manifest["provides_tools"])
    assert set(ctx.hooks.keys()) == set(manifest["provides_hooks"])
    assert set(ctx.commands.keys()) == set(manifest["provides_commands"])
    assert "living" in ctx.cli_commands

    # Verify slash command works
    out = ctx.commands["living"]["handler"]("status")
    assert "living-hermes" in out.lower()
```

```python
# tests/test_e2e_dots_scenarios.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ChannelActivity, InvestigationResult
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


class ScenarioJevClient:
    def system_one(self, state: dict, questions: dict):
        if "creates_or_updates_loop" in questions:
            return {
                "creates_or_updates_loop": {"value": True, "probability": 0.95},
                "loop_kind": {"value": "event_prep", "probability": 0.93},
                "worth_investigating": {"value": True, "probability": 0.96},
                "relevance": {"value": 0.95},
                "urgency": {"value": "investigate_now", "probability": 0.92},
            }
        return {
            "should_notify_now": {"value": True, "probability": 0.94},
            "notification_value": {"value": 0.95},
            "action_risk": {"value": "read_only", "probability": 0.99},
            "auto_execute_safe": {"value": False, "probability": 0.0},
        }


def test_dots_cinema_and_detran_end_to_end(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    delivered: list[dict] = []

    repo.touch_channel(ChannelActivity(channel_id="telegram:henoc", platform="telegram", last_seen_at=now, supports_buttons=True))

    def fake_probe_llm(prompt: str) -> str:
        return json.dumps({
            "probe_id": "probe-gmail",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {},
            "items_path": "messages",
            "field_map": {"id": "id", "title": "subject", "body": "snippet", "actor": "from", "timestamp": "date"},
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    def fake_tool(name: str, args: dict):
        return {
            "messages": [
                {
                    "id": "cine-1",
                    "subject": "Ingresso confirmado 16/12 - São José de Ribamar",
                    "snippet": "Sessão 18h30 no Shopping Pátio Norte.",
                    "from": "ingressos@cine.com.br",
                    "date": "2026-12-06T14:50:00Z",
                }
            ]
        }

    def fake_investigator(ctx: dict) -> InvestigationResult:
        sig = ctx["signal"]
        assert "São Bento-MA" in ctx["memory_context"]
        return InvestigationResult(
            signal_id=sig.signal_id,
            topic=sig.title,
            summary="Henoc, se você ainda não combinou a volta do cinema no dia 16/12, a sessão das 18h30 termina depois das 21h e o último ônibus para São Bento sai às 20h30.",
            facts=["Último ferry sentido Cujupe sai às 20h; o das 22h30 é no sentido contrário."],
            unconfirmed_gaps=["Não achei saída extra confirmada."],
            recommended_next_step="Combinar carona pela estrada ou ônibus da manhã do dia 17 (a partir de R$ 82).",
            next_check_at=now + timedelta(days=5),
        )

    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, fake_probe_llm, fake_tool)
    probe_runner = ProbeRunner(repo, fake_tool, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, memory_reader_fn=lambda q: "Henoc mora em São Bento-MA. Projetos: HJ Soluções e PAES.")
    packer = ContextPacker(cfg.jev.max_state_chars)
    jev = JevDecisionEngine(cfg.jev, client_factory=lambda: ScenarioJevClient())
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, fake_investigator)
    executor = ActionExecutor(cfg, repo, fake_tool)
    router = OmnichannelRouter(cfg, repo, send_fn=lambda cid, txt, btns: delivered.append({"cid": cid, "txt": txt}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, jev, gate, investigator, executor, router, feedback,
    )

    # Tick 1: discovers gmail tool, compiles probe, reads cinema email (zero-LLM after compile),
    # cross-references São Bento-MA from Hermes memory, delivers Dots-style alert to Telegram!
    gmail_tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails")
    res = scheduler.run_tick([gmail_tool], now=now)

    assert res["compiled_probes"] == ["probe-gmail"]
    assert res["signals_processed"] == 1
    assert len(delivered) == 1
    assert delivered[0]["cid"] == "telegram:henoc"
    assert "20h30" in delivered[0]["txt"]
    assert "Não achei saída extra confirmada" in delivered[0]["txt"]
    assert "11/12" in delivered[0]["txt"]  # self-follow-up scheduled 5 days later
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_manifest_compliance.py tests/test_e2e_dots_scenarios.py -v`
Expected: FAIL with `FileNotFoundError` for `plugin.yaml`

- [ ] **Step 3: Create `plugin.yaml`, `living_hermes/commands.py`, `__init__.py`, and `README.md`**

```yaml
# plugin.yaml
name: living-hermes
version: "0.1.0"
description: "Always-on proactivity and configurable autonomy for Hermes Agent powered by compiled deterministic probes and Jev System One decision models."
requires_hermes: ">=0.22.0"

requires_env:
  - name: TYPESAFE_API_KEY
    required: false
    description: "TypeSafe AI API key for Jev System One decision model (falls back gracefully when unset)."

provides_tools:
  - living_status
  - living_manage_loops
  - living_manage_autonomy

provides_hooks:
  - on_session_start
  - on_session_end
  - pre_llm_call
  - post_llm_call
  - post_tool_call

provides_commands:
  - living

config_schema:
  type: object
  properties:
    mode:
      type: string
      enum: ["shadow", "live"]
      default: "shadow"
    tick_interval_seconds:
      type: integer
      default: 60
    jev:
      type: object
      properties:
        max_state_chars:
          type: integer
          default: 1500
    delivery:
      type: object
      properties:
        routing_strategy:
          type: string
          enum: ["last_active", "pinned", "broadcast"]
          default: "last_active"
        timezone:
          type: string
          default: "America/Sao_Paulo"
    autonomy:
      type: object
      properties:
        default_policy:
          type: string
          enum: ["auto", "ask", "deny"]
          default: "ask"
```

```python
# living_hermes/commands.py
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ActionProposal
from living_hermes.storage.repositories import StorageRepository


class LivingCommands:
    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        loops: OpenLoopManager,
        executor: ActionExecutor,
    ) -> None:
        self.config = config
        self.repo = repo
        self.loops = loops
        self.executor = executor

    def handle_slash(self, raw_args: str = "") -> str:
        parts = raw_args.strip().split()
        sub = parts[0].lower() if parts else "status"

        if sub == "status":
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            budget = self.repo.get_budget(today)
            probes = self.repo.list_probes()
            open_loops = self.repo.list_loops(status="open")
            last_ch = self.repo.get_last_active_channel()
            return (
                f"Living Hermes (`living-hermes`)\n"
                f"- Mode: {self.config.mode} ({'paused' if self.config.paused else 'running'})\n"
                f"- Probes: {len(probes)} total ({sum(1 for p in probes if p.status == 'active')} active)\n"
                f"- Open Loops: {len(open_loops)}\n"
                f"- Last active channel: {last_ch.channel_id if last_ch else 'none'}\n"
                f"- Today budget: Jev={budget['jev_calls']}/{self.config.budgets.max_jev_calls_per_day}, "
                f"Investigations={budget['llm_investigations']}/{self.config.budgets.max_investigations_per_day}, "
                f"Notifications={budget['notifications_sent']}/{self.config.budgets.max_notifications_per_day}"
            )

        if sub == "loops":
            items = self.repo.list_loops(status="open")
            if not items:
                return "Nenhum fio solto (Open Loop) ativo no momento."
            lines = [f"- [{lp.loop_id}] ({lp.kind}) {lp.topic}" for lp in items[:20]]
            return "Open Loops ativos:\n" + "\n".join(lines)

        if sub == "probes":
            probes = self.repo.list_probes()
            if not probes:
                return "Nenhum probe compilado ainda. Rode `hermes living setup`."
            return "\n".join(f"- {p.probe_id} ({p.tool_name}): {p.status}" for p in probes)

        if sub == "shadow":
            events = self.repo.list_shadow_events(limit=15)
            if not events:
                return "Nenhum evento registrado em Shadow Mode ainda."
            return "\n".join(f"- [{e['event_type']}] {e['topic']}: {e['rendered_text'][:120]}" for e in events)

        if sub == "audit":
            logs = self.repo.list_audit_log(limit=15)
            if not logs:
                return "Audit log vazio."
            return "\n".join(f"- [{r.audit_id}] {r.outcome} {r.category}/{r.tool_name} (conf={r.jev_confidence:.2f})" for r in logs)

        if sub == "mode" and len(parts) >= 2 and parts[1] in {"shadow", "live"}:
            self.config.mode = parts[1]  # type: ignore[assignment]
            return f"Living Hermes agora está em modo `{self.config.mode}`."

        if sub == "pause":
            self.config.paused = True
            return "Living Hermes pausado."

        if sub == "resume":
            self.config.paused = False
            return "Living Hermes retomado."

        if sub == "autonomy":
            if len(parts) >= 3:
                cat = parts[1]
                pol = parts[2]
                if pol in {"auto", "ask", "deny"}:
                    thresh = float(parts[3]) if len(parts) >= 4 else 0.90
                    self.config.autonomy.categories[cat] = AutonomyCategoryConfig(policy=pol, min_confidence=thresh)
                    return f"Autonomia atualizada: `{cat}` -> `{pol}` (min_confidence={thresh:.2f})."
            lines = [
                f"- {k}: {v.policy} (min_conf={v.min_confidence:.2f})"
                for k, v in self.config.autonomy.categories.items()
            ]
            return "Políticas de autonomia:\n" + "\n".join(lines)

        if sub == "approve" and len(parts) >= 2:
            apr = self.repo.get_approval(parts[1])
            if apr is None or apr.status != "pending":
                return f"Aprovação `{parts[1]}` não encontrada ou já processada."
            apr.status = "approved"
            self.repo.save_approval(apr)
            audit = self.executor.execute(
                ActionProposal(category=apr.category, tool_name=apr.tool_name, target=apr.tool_name, args=apr.args, summary=apr.summary),
                jev_confidence=apr.jev_confidence,
                approval_id=apr.approval_id,
            )
            return f"Aprovado e executado ({audit.audit_id}): {audit.result_summary}"

        if sub == "reject" and len(parts) >= 2:
            apr = self.repo.get_approval(parts[1])
            if apr is None or apr.status != "pending":
                return f"Aprovação `{parts[1]}` não encontrada ou já processada."
            apr.status = "rejected"
            self.repo.save_approval(apr)
            return f"Aprovação `{parts[1]}` cancelada."

        return "Uso: `/living <status|loops|probes|shadow|audit|mode shadow|live|autonomy|approve ID|reject ID|pause|resume>`"

    def handle_tool_status(self, params: dict[str, Any], **kwargs: Any) -> str:
        return json.dumps({"status": self.handle_slash("status")})

    def handle_tool_loops(self, params: dict[str, Any], **kwargs: Any) -> str:
        action = params.get("action", "list")
        if action == "resolve" and params.get("loop_id"):
            ok = self.loops.resolve_loop(params["loop_id"])
            return json.dumps({"resolved": ok})
        return json.dumps({"loops": [lp.model_dump(mode="json") for lp in self.repo.list_loops(status="open")]})

    def handle_tool_autonomy(self, params: dict[str, Any], **kwargs: Any) -> str:
        cat = params.get("category")
        pol = params.get("policy")
        if cat and pol in {"auto", "ask", "deny"}:
            thresh = float(params.get("min_confidence", 0.90))
            self.config.autonomy.categories[cat] = AutonomyCategoryConfig(policy=pol, min_confidence=thresh)
        return json.dumps({k: v.model_dump() for k, v in self.config.autonomy.categories.items()})
```

```python
# __init__.py (Hermes Plugin Entry Point)
from __future__ import annotations

import atexit
import json
from pathlib import Path
from typing import Any

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.commands import LivingCommands
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.fallback_engine import FallbackDecisionEngine, ResilientDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ChannelActivity, InvestigationResult
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def _load_config(ctx: Any) -> LivingHermesConfig:
    raw = getattr(ctx, "config", None)
    if isinstance(raw, dict):
        return LivingHermesConfig.model_validate(raw)
    return LivingHermesConfig()


def _discover_hermes_tools(ctx: Any) -> list[ToolDescriptor]:
    getter = getattr(ctx, "list_tools", None)
    if not callable(getter):
        return []
    descriptors: list[ToolDescriptor] = []
    for item in getter() or []:
        if isinstance(item, dict):
            descriptors.append(
                ToolDescriptor(
                    name=str(item.get("name", "")),
                    toolset=str(item.get("toolset", "default")),
                    description=str(item.get("description", "")),
                    parameters=dict(item.get("parameters", {})),
                )
            )
    return [d for d in descriptors if d.name]


def register(ctx: Any) -> None:
    """Official Hermes Agent plugin registration entry point."""
    config = _load_config(ctx)
    db_path = getattr(ctx, "db_path", None)
    db = DatabaseManager(db_path=Path(db_path) if db_path else None, plugin_name="living-hermes")
    db.init_schema()
    repo = StorageRepository(db)

    def _invoke_tool(tool_name: str, args: dict[str, Any]) -> Any:
        invoker = getattr(ctx, "invoke_tool", None)
        if callable(invoker):
            return invoker(tool_name, args)
        raise RuntimeError(f"Hermes runtime did not expose invoke_tool for '{tool_name}'.")

    def _llm_complete(prompt: str) -> str:
        fn = getattr(ctx, "llm_complete", None)
        if callable(fn):
            return str(fn(prompt))
        return "{}"

    def _read_memory(query: str) -> str:
        reader = getattr(ctx, "read_memory", None)
        if callable(reader):
            return str(reader(query) or "")
        return ""

    def _send_gateway(channel_id: str, text: str, buttons: list[dict[str, str]] | None = None) -> None:
        sender = getattr(ctx, "send_message", None)
        if callable(sender):
            sender(channel_id=channel_id, text=text, buttons=buttons)

    def _default_agent_step(payload: dict[str, Any]) -> InvestigationResult:
        sig = payload["signal"]
        return InvestigationResult(
            signal_id=sig.signal_id,
            topic=sig.title or "Atualização",
            summary=f"{sig.title}: {sig.body[:240]}".strip(": "),
            facts=[f"Fonte: {sig.source}"],
            unconfirmed_gaps=[],
            steps_taken=1,
        )

    watcher = CapabilityWatcher(repo, config)
    compiler = ProbeCompiler(repo, _llm_complete, _invoke_tool)
    probe_runner = ProbeRunner(repo, _invoke_tool, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, _read_memory)
    packer = ContextPacker(config.jev.max_state_chars)
    decision_engine = ResilientDecisionEngine(
        primary=JevDecisionEngine(config.jev),
        fallback=FallbackDecisionEngine(_llm_complete if callable(getattr(ctx, "llm_complete", None)) else None),
        failure_threshold=config.jev.circuit_breaker_threshold,
        cooldown_seconds=config.jev.circuit_breaker_cooldown_seconds,
    )
    policy_gate = PolicyGate(config)
    investigator = HermesInvestigator(config, repo, memory, _default_agent_step)
    executor = ActionExecutor(config, repo, _invoke_tool)
    router = OmnichannelRouter(config, repo, _send_gateway)
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        config, db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, decision_engine, policy_gate, investigator, executor, router, feedback,
    )
    commands = LivingCommands(config, repo, loops, executor)

    # 1. Register tools (must match plugin.yaml provides_tools)
    ctx.register_tool(
        name="living_status",
        toolset="living_hermes",
        schema={"name": "living_status", "description": "Get Living Hermes status, active probes, loops, and budgets.", "parameters": {"type": "object", "properties": {}}},
        handler=commands.handle_tool_status,
    )
    ctx.register_tool(
        name="living_manage_loops",
        toolset="living_hermes",
        schema={"name": "living_manage_loops", "description": "List or resolve Living Hermes Open Loops.", "parameters": {"type": "object", "properties": {"action": {"type": "string"}, "loop_id": {"type": "string"}}}},
        handler=commands.handle_tool_loops,
    )
    ctx.register_tool(
        name="living_manage_autonomy",
        toolset="living_hermes",
        schema={"name": "living_manage_autonomy", "description": "Inspect or update Living Hermes per-category autonomy policies.", "parameters": {"type": "object", "properties": {"category": {"type": "string"}, "policy": {"type": "string"}, "min_confidence": {"type": "number"}}}},
        handler=commands.handle_tool_autonomy,
    )

    # 2. Register official Hermes hooks (must match plugin.yaml provides_hooks)
    def on_session_start(**kwargs: Any) -> None:
        cid = str(kwargs.get("channel_id") or kwargs.get("session_id") or "cli")
        platform = str(kwargs.get("platform") or cid.split(":")[0])
        scheduler.repo.touch_channel(
            ChannelActivity(
                channel_id=cid,
                platform=platform,
                supports_buttons=platform in {"telegram", "discord", "slack"},
            )
        )

    def on_session_end(**kwargs: Any) -> None:
        tools = _discover_hermes_tools(ctx)
        if tools:
            watcher.scan(tools)

    def pre_llm_call(**kwargs: Any) -> None:
        return None

    def post_llm_call(**kwargs: Any) -> None:
        user_text = str(kwargs.get("user_message") or kwargs.get("prompt") or "").strip()
        assistant_text = str(kwargs.get("response") or kwargs.get("assistant_message") or "").strip()
        if not user_text:
            return
        cid = str(kwargs.get("channel_id") or kwargs.get("session_id") or "cli")
        platform = str(kwargs.get("platform") or cid.split(":")[0])
        scheduler.ingest_conversation(
            channel_id=cid,
            platform=platform,
            user_text=user_text,
            assistant_text=assistant_text,
            supports_buttons=platform in {"telegram", "discord", "slack"},
        )

    def post_tool_call(**kwargs: Any) -> None:
        return None

    ctx.register_hook("on_session_start", on_session_start)
    ctx.register_hook("on_session_end", on_session_end)
    ctx.register_hook("pre_llm_call", pre_llm_call)
    ctx.register_hook("post_llm_call", post_llm_call)
    ctx.register_hook("post_tool_call", post_tool_call)

    # 3. Register omnichannel slash command (/living) and CLI subcommand (hermes living)
    ctx.register_command(
        name="living",
        handler=lambda args="", **kw: commands.handle_slash(args),
        description="Manage Living Hermes proactivity, loops, probes, shadow mode, and autonomy.",
    )

    def _setup_cli(parser: Any) -> None:
        parser.add_argument("action", nargs="?", default="status")
        parser.add_argument("rest", nargs="*")

    def _handle_cli(args: Any) -> int:
        action = getattr(args, "action", "status")
        rest = getattr(args, "rest", []) or []
        if action == "setup":
            result = scheduler.run_tick(_discover_hermes_tools(ctx))
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        print(commands.handle_slash(" ".join([action, *rest])))
        return 0

    ctx.register_cli_command(
        name="living",
        help="Living Hermes always-on proactivity and autonomy commands",
        setup_fn=_setup_cli,
        handler_fn=_handle_cli,
    )

    atexit.register(lambda: db.release_lease("living-scheduler"))
```

```markdown
# README.md
# Living Hermes (`living-hermes`)

Always-on proactivity and configurable autonomy plugin for **Hermes Agent v0.22+**.

## Architecture ("Compile-Once, Decide-Fast, Act-Deep")
1. **Layer 0 — Zero-LLM Universal Ingestion:** Dynamically detects added/removed MCPs & tools in Hermes (`CapabilityWatcher`), compiles read-only declarative probes once (`ProbeCompiler`), polls deltas with 0 LLM tokens (`ProbeRunner`), and merges them with omnichannel conversation hooks into a unified `SignalBus` and `OpenLoopManager` backed by Hermes's native memory (including Holographic).
2. **Layer 1 — System 1 Decision Layer (Jev):** Uses `ContextPacker` (strict `<= 1500` char budget) to send compact, high-signal context to **Jev (`typesafe-sdk`)** for fast calibrated `Choice`/`Score`/`Noul` triage and per-category autonomy policy gating (with resilient fallback).
3. **Layer 2 — System 2 Investigator & Omnichannel Delivery:** Wakes Hermes's full tools only when Jev approves, synthesizes Dots-style findings with explicit uncertainty and self-follow-ups, executes authorized actions with immutable audit logging, and delivers/learns across all connected Hermes Gateway channels.

## VPS Installation & Validation

```bash
# 1. Install into Hermes Agent (v0.22+)
hermes plugins install /path/to/living-hermes
hermes plugins enable living-hermes

# 2. Validate catalog compliance & health
hermes plugins validate /path/to/living-hermes --install-deps
hermes plugins doctor

# 3. Configure Jev (optional; falls back gracefully if unset)
export TYPESAFE_API_KEY="your-typesafe-api-key"

# 4. One-step setup (starts safely in Shadow Mode)
hermes living setup
hermes living shadow

# 5. Go live when ready
hermes living mode live
```

## Local Testing

```bash
python -m pytest -v
```
```

- [ ] **Step 4: Run the full test suite to verify everything passes**

Run: `python -m pytest -v`
Expected: PASS (all tests across all 8 test files pass!)

- [ ] **Step 5: Commit**

```bash
git add plugin.yaml __init__.py living_hermes/commands.py README.md tests/test_manifest_compliance.py tests/test_e2e_dots_scenarios.py
git commit -m "feat: add Hermes plugin entry point, catalog manifest, CLI/slash commands, README, and E2E Dots tests"
```
