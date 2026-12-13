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
_MUTE_PHRASES = ("não avisa mais", "nao avisa mais", "silencia", "mute", "ignora isso", "não avisa mais disso")
_UPGRADE_PHRASES = ("pode fazer sozinho da próxima", "pode fazer sozinho da proxima", "sempre faz sozinho")


def _compile_phrases(phrases: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(rf"\b{re.escape(p)}\b", re.IGNORECASE) for p in phrases]


_UPGRADE_PATTERNS = _compile_phrases(_UPGRADE_PHRASES)
_APPROVE_PATTERNS = _compile_phrases(_APPROVE_PHRASES)
_REJECT_PATTERNS = _compile_phrases(_REJECT_PHRASES)
_RESOLVE_PATTERNS = _compile_phrases(_RESOLVE_PHRASES)
_MUTE_PATTERNS = _compile_phrases(_MUTE_PHRASES)


def _matches_any(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(p.fullmatch(text) is not None for p in patterns)


class FeedbackInterpreter:
    """Applies user feedback to an explicit action or an unambiguous channel topic."""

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
        lower = text.strip().lower().rstrip("!.").strip()
        if not channel_id or not lower or len(lower) > 120:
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

        match = re.fullmatch(r"(.+?)\s+((?:apr|loop|lp)-[a-z0-9-]+)", lower)
        phrase, ref = match.groups() if match else (lower, None)
        approve = _matches_any(_APPROVE_PATTERNS, phrase)
        if approve or _matches_any(_REJECT_PATTERNS, phrase):
            if ref:
                return self.decide(ref, channel_id, approve, current)
            pending = [p for p in self.repo.list_pending_approvals(now=current)
                       if p.channel_id == channel_id]
            if pending:
                examples = ", ".join(p.approval_id for p in pending[:5])
                return f"Indique o ID da ação ({examples}). Use /living approve ID ou /living reject ID."
            return None

        resolve = _matches_any(_RESOLVE_PATTERNS, phrase)
        if not resolve and not _matches_any(_MUTE_PATTERNS, phrase):
            return None
        items = [lp for lp in self.repo.list_loops() if self.repo.in_channel(lp, channel_id)
                 and (not ref or lp.loop_id == ref)]
        if not items:
            return None
        if len(items) != 1:
            return "Qual assunto? Consulte /living loops e repita a resposta com o ID."
        loop = items[0]
        self.loops.resolve_loop(loop.loop_id, now=current)
        if resolve:
            return f"Fio solto encerrado: {loop.topic}"
        self.repo.add_preference(PreferenceRule(
            pref_id=f"pref-{uuid.uuid4().hex[:8]}", scope="topic", match_pattern=loop.topic[:60],
            rule_type="mute", instruction="Silenciar este assunto", origin_channel=channel_id,
            created_at=current,
        ))
        return f"Silenciei {loop.topic}."

    def decide(self, ref, channel, approve, now):
        config = self.executor.config
        config.apply_runtime_settings(self.repo.list_runtime_settings())
        if approve and (config.paused or config.mode != "live"):
            return "Execução indisponível em pausa ou modo shadow."
        request = self.repo.get_approval(ref)
        if approve and request:
            rule = config.autonomy.categories.get(request.category)
            if (rule.policy if rule else config.autonomy.default_policy) == "deny":
                return "A política atual bloqueia esta ação."
        item = self.repo.decide_approval(ref, channel, approve, now)
        if not item:
            return "Ação indisponível neste canal ou já processada."
        if item.status == "expired":
            return "A aprovação expirou."
        if not approve:
            return f"Ação {ref} cancelada."
        audit = self.executor.execute(
            ActionProposal(category=item.category, tool_name=item.tool_name, args=item.args,
                           target=str(item.args.get("target", item.tool_name)), summary=item.summary),
            jev_confidence=item.jev_confidence, approval_id=ref, now=now,
        )
        label = "Executado" if audit.outcome == "executed" else "Falha na execução"
        return f"{label} ({audit.audit_id}): {audit.result_summary}"
