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


def _clean_conversation_title(user_text: str) -> str:
    raw = (user_text or "").strip()
    if not raw:
        return "Conversation turn"
    match = _REPLY_PREFIX_RE.match(raw)
    if match:
        quoted = " ".join(match.group(1).split()).strip()
        rest = " ".join(raw[match.end():].split()).strip()
        # Use user's actual message if substantive; otherwise fall back to cleaned quoted topic
        if len(rest) >= 12:
            return rest[:100]
        if quoted:
            return quoted[:100]
        if rest:
            return rest[:100]
    first_line = " ".join(raw.splitlines()[0].split()).strip()
    return (first_line or "Conversation turn")[:100]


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
        title = _clean_conversation_title(user_text)
        sig = Signal(
            signal_id=f"conv-{digest}",
            source=f"channel:{platform}",
            kind="conversation",
            channel_id=channel_id,
            actor="user",
            title=title,
            body=combined[:3500],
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
