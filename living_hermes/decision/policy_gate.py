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
