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
        recent_context: str = "",
        now: datetime | None = None,
    ) -> Signal:
        ts = now or datetime.now(timezone.utc)
        parts = [p for p in (f"[Contexto recente] {recent_context}" if recent_context else "", user_text, assistant_text) if p]
        combined = "\n".join(parts).strip()
        digest = hashlib.sha256(f"{channel_id}:{ts.isoformat()}:{combined}".encode("utf-8")).hexdigest()[:16]
        title = user_text.strip().splitlines()[0][:100] if user_text.strip() else "Conversation turn"
        sig = Signal(
            signal_id=f"conv-{digest}",
            source=f"channel:{platform}",
            kind="conversation",
            channel_id=channel_id,
            actor="user",
            title=title,
            body=combined[:1500],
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
