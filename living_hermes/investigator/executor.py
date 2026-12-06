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
