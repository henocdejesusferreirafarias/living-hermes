from __future__ import annotations

from datetime import datetime, timezone
import re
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


def _compile_phrases(phrases: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(rf"\b{re.escape(p)}\b", re.IGNORECASE) for p in phrases]


_UPGRADE_PATTERNS = _compile_phrases(_UPGRADE_PHRASES)
_APPROVE_PATTERNS = _compile_phrases(_APPROVE_PHRASES)
_REJECT_PATTERNS = _compile_phrases(_REJECT_PHRASES)
_RESOLVE_PATTERNS = _compile_phrases(_RESOLVE_PHRASES)
_MUTE_PATTERNS = _compile_phrases(_MUTE_PHRASES)


def _matches_any(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) is not None for p in patterns)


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

        # Check autonomy upgrade phrases BEFORE approval phrases so
        # "pode fazer sozinho da próxima" never triggers "pode fazer" execution.
        if _matches_any(_UPGRADE_PATTERNS, lower):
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

        pending = self.repo.list_pending_approvals(now=current)

        if _matches_any(_APPROVE_PATTERNS, lower) and pending:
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

        if _matches_any(_REJECT_PATTERNS, lower) and pending:
            target = pending[0]
            target.status = "rejected"
            self.repo.save_approval(target)
            return f"Ação {target.approval_id} cancelada."

        if _matches_any(_RESOLVE_PATTERNS, lower):
            open_loops = self.repo.list_loops(status="open")
            if open_loops:
                self.loops.resolve_loop(open_loops[0].loop_id, now=current)
                return f"Fio solto encerrado: {open_loops[0].topic}"

        if _matches_any(_MUTE_PATTERNS, lower):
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

        return None
