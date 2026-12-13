from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, ValidationError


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
    max_state_chars: int = Field(default=4000, ge=400, le=16000)
    timeout_seconds: float = Field(default=8.0, gt=0.5, le=60.0)
    circuit_breaker_threshold: int = Field(default=3, ge=1)
    circuit_breaker_cooldown_seconds: int = Field(default=300, ge=30)


class BudgetConfig(BaseModel):
    max_spontaneous_per_day: int = Field(default=2, ge=1, le=2)
    max_curiosity_steps: int = Field(default=5, ge=2, le=6)
    max_reflections_per_day: int = Field(default=3, ge=0, le=3)
    max_planning_calls_per_day: int = Field(default=24, ge=0, le=500)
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
    goal_domains: dict[str, str] = Field(default_factory=dict)
    whitelisted_probe_tools: list[str] = Field(default_factory=list)
    jev: JevConfig = Field(default_factory=JevConfig)
    budgets: BudgetConfig = Field(default_factory=BudgetConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    delivery: DeliveryRoutingConfig = Field(default_factory=DeliveryRoutingConfig)

    def apply_runtime_settings(self, settings: dict[str, Any]) -> None:
        """Apply persisted runtime overrides (mode, paused, autonomy.categories) in place."""
        mode = settings.get("mode")
        if mode in {"shadow", "live"}:
            self.mode = mode  # type: ignore[assignment]
        paused = settings.get("paused")
        if isinstance(paused, bool):
            self.paused = paused
        domains = settings.get("goal_domains")
        if isinstance(domains, dict) and all(isinstance(k, str) and isinstance(v, str) for k,v in domains.items()):
            self.goal_domains = dict(domains)
        categories = settings.get("autonomy_categories")
        if isinstance(categories, dict):
            for cat_name, cat_val in categories.items():
                if not isinstance(cat_name, str) or not isinstance(cat_val, dict):
                    continue
                try:
                    self.autonomy.categories[cat_name] = AutonomyCategoryConfig.model_validate(cat_val)
                except ValidationError:
                    continue
