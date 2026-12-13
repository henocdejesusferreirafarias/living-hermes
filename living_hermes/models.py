from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator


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

    @field_validator("body", "actor", "timestamp", "url", mode="before")
    @classmethod
    def _coerce_none_to_empty(cls, v: Any) -> str:
        return "" if v is None else str(v)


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

    @field_validator("items_path", "cursor_response_path", mode="before")
    @classmethod
    def _coerce_optional_paths(cls, v: Any) -> str:
        return "" if v is None else str(v)

    @field_validator("source_kind", mode="before")
    @classmethod
    def _normalize_source_kind(cls, v: Any) -> str:
        allowed = {"email", "calendar", "repo", "tasks", "feed", "conversation", "loop_due", "custom"}
        s = str(v or "custom").strip().lower()
        if s in allowed:
            return s
        if "mail" in s:
            return "email"
        if "cal" in s or "event" in s:
            return "calendar"
        if "git" in s or "repo" in s:
            return "repo"
        return "custom"

    @field_validator("cursor_strategy", mode="before")
    @classmethod
    def _normalize_cursor_strategy(cls, v: Any) -> str:
        if isinstance(v, dict):
            raw = " ".join(str(x).lower() for x in v.values())
        else:
            raw = str(v or "").strip().lower()
        if raw in {"timestamp", "opaque_token", "id_set"}:
            return raw
        if "token" in raw or "cursor" in raw or "page" in raw or "sync" in raw:
            return "opaque_token"
        if "time" in raw or "date" in raw or "window" in raw or "since" in raw:
            return "timestamp"
        return "id_set"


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
    merge_target: str | None = None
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
    has_new_info: bool = True
    resolve_loop: bool = False
    steps_taken: int = 0
    verified_delta: bool = False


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
