from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from living_hermes.behavior import Behavior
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

        behavior = Behavior(self.repo, self.config)
        profile = {}
        if behavior.cid and not urgent and signal.channel_id in (None, "", behavior.cid):
            profile["style"] = behavior.profile(current)["style"]
        result = self.agent_step_fn({
            "communication": profile,
            "curiosity_steps": self.config.budgets.max_curiosity_steps,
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
