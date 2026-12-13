# living_hermes/signals/bus.py
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re

from living_hermes.models import OpenLoop, Signal
from living_hermes.probes.entities import extract_entities
from living_hermes.storage.repositories import StorageRepository

_REPLY_PREFIX_RE = re.compile(
    r'^\s*\[Replying to (?:your )?previous message:\s*"?(.*?)"?\]\s*',
    re.IGNORECASE | re.DOTALL,
)

_ACK_PHRASE_RE = re.compile(
    r"^(?:"
    r"ok|okay|certo|perfeito|beleza|blz|combinado|fechado|show|show de bola|ótimo|otimo|"
    r"excelente|massa|top|legal|sim|claro|com certeza|entendi|entendido|anotado|valeu|obrigado|obrigada|"
    r"pode fazer|pode deixar|pode acompanhar|pode mandar|manda ver|manda bala|vamos nessa|bora|"
    r"gostei(?: da ideia)?|faremos isso|faz sentido|por mim tudo bem|tudo bem|de acordo"
    r")(?:[\s,.!?;:\-]+(?:"
    r"ok|certo|perfeito|beleza|combinado|fechado|show|ótimo|otimo|sim|claro|faremos isso|"
    r"gostei(?: da ideia)?|pode fazer|pode deixar|vamos nessa|bora|obrigado|obrigada|valeu"
    r"))*[\s,.!?;:\-]*$",
    re.IGNORECASE,
)

_LEADING_FILLER_RE = re.compile(
    r"^(?:combinado|perfeito|fechado|certo|beleza|ótimo|otimo|excelente|entendido|anotado|show|claro|sim)"
    r"[\s,.!?:;\-–—]+",
    re.IGNORECASE,
)


def is_short_continuation(text: str) -> bool:
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return True
    if _ACK_PHRASE_RE.match(clean):
        return True
    words = re.findall(r"[a-zA-Z0-9À-ÿ]+", clean)
    return len(words) <= 2 and len(clean) <= 24


def _first_substantive_sentence(text: str) -> str:
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return ""
    # Strip markdown bold/italic markers and leading filler words
    clean = re.sub(r"[*_`#]+", "", clean).strip()
    clean = _LEADING_FILLER_RE.sub("", clean).strip()
    if not clean or is_short_continuation(clean):
        return ""
    # Split on sentence boundary if long
    parts = re.split(r"(?<=[.!?])\s+", clean)
    for part in parts:
        cand = _LEADING_FILLER_RE.sub("", part).strip()
        if cand and not is_short_continuation(cand) and len(cand) >= 12:
            return cand[:100]
    return clean[:100]


def _extract_topic_from_recent(recent_context: str) -> str:
    if not recent_context:
        return ""
    segments = [s.strip() for s in recent_context.split("|") if s.strip()]
    for seg in reversed(segments):
        cleaned = re.sub(r"^[UA]:\s*", "", seg).strip()
        sent = _first_substantive_sentence(cleaned)
        if sent:
            return sent
    return ""


def _clean_conversation_title(
    user_text: str,
    assistant_text: str = "",
    recent_context: str = "",
) -> tuple[str, bool]:
    raw = (user_text or "").strip()
    if not raw:
        fallback = _first_substantive_sentence(assistant_text) or _extract_topic_from_recent(recent_context)
        return (fallback or "Conversation turn")[:100], True

    match = _REPLY_PREFIX_RE.match(raw)
    if match:
        quoted = " ".join(match.group(1).split()).strip()
        rest = " ".join(raw[match.end():].split()).strip()
        short_cont = is_short_continuation(rest)
        if rest and not short_cont and len(rest) >= 12:
            return rest[:100], False
        if quoted:
            return quoted[:100], short_cont
        if rest:
            return rest[:100], short_cont

    first_line = " ".join(raw.splitlines()[0].split()).strip()
    short_cont = is_short_continuation(raw)
    if short_cont:
        derived = _first_substantive_sentence(assistant_text) or _extract_topic_from_recent(recent_context)
        if derived:
            return derived[:100], True
    return (first_line or "Conversation turn")[:100], short_cont


class SignalBus:
    def __init__(self, repo: StorageRepository) -> None:
        self.repo = repo

    def from_conversation_turn(
        self,
        channel_id: str,
        platform: str,
        user_text: str,
        assistant_text: str = "",
        recent_context: str = "",
        now: datetime | None = None,
    ) -> Signal:
        ts = now or datetime.now(timezone.utc)
        user_clean = user_text.strip()
        assistant_clean = assistant_text.strip()
        recent_clean = recent_context.strip()

        # Put the current turn (user + Hermes response) FIRST so recent context never
        # pushes Hermes's own answer or resolution out of Jev's context window.
        parts: list[str] = []
        if user_clean:
            parts.append(f"Usuário: {user_clean[:1200]}")
        if assistant_clean:
            parts.append(f"Hermes: {assistant_clean[:1200]}")
        if recent_clean:
            parts.append(f"[Contexto recente] {recent_clean[:1200]}")

        combined = "\n".join(parts).strip()
        digest = hashlib.sha256(f"{channel_id}:{ts.isoformat()}:{combined}".encode("utf-8")).hexdigest()[:16]
        title, short_cont = _clean_conversation_title(user_text, assistant_text, recent_context)
        sig = Signal(
            signal_id=f"conv-{digest}",
            source=f"channel:{platform}",
            kind="conversation",
            channel_id=channel_id,
            actor="user",
            title=title,
            body=combined[:3500],
            entities=extract_entities(combined),
            metadata={"platform": platform, "is_short_continuation": short_cont},
            created_at=ts,
        )
        return sig

    def from_due_loop(self, loop: OpenLoop, now: datetime | None = None) -> Signal:
        ts = now or datetime.now(timezone.utc)
        sig = Signal(
            signal_id=f"due-{loop.loop_id}-{int((loop.next_check_at or ts).timestamp()*1000000)}",
            source=f"loop:{loop.loop_id}",
            kind="loop_due",
            channel_id=loop.origin_channel,
            actor="scheduler",
            title=loop.topic,
            body=loop.summary,
            entities=list(loop.entities),
            metadata={"loop_id": loop.loop_id, "loop_kind": loop.kind, "scheduled": loop.next_check_at.isoformat() if loop.next_check_at else None},
            created_at=ts,
        )
        return sig
