# living_hermes/memory_bridge/bridge.py
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from living_hermes.memory_bridge.sources import PROFILE_CHARS, PROFILE
from typing import Callable

from living_hermes.storage.repositories import StorageRepository

MemoryReaderFn = Callable[[str], str]
CardSummarizerFn = Callable[[str, int], str]


def _compact_truncate(text: str, max_chars: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 1)].rstrip() + "…"


class MemoryBridge:
    """Reads directly from Hermes's active memory provider (e.g., Holographic or default)."""

    def __init__(
        self,
        repo: StorageRepository,
        memory_reader_fn: MemoryReaderFn,
        summarizer_fn: CardSummarizerFn | None = None,
        bounded_reader_fn: Callable[..., str] | None = None,
    ) -> None:
        self.bounded_reader_fn = bounded_reader_fn
        self.repo = repo
        self.memory_reader_fn = memory_reader_fn
        self.summarizer_fn = summarizer_fn

    def query_context(self, query: str, *, limit: int | None = None) -> str:
        try:
            if limit and self.bounded_reader_fn:
                return self.bounded_reader_fn(query, limit=limit).strip()[:limit]
            return (self.memory_reader_fn(query) or "").strip()[:limit]
        except Exception:
            return ""

    def get_user_card(self, max_chars: int = PROFILE_CHARS, now: datetime | None = None) -> str:
        raw = self.query_context(PROFILE)
        if not raw:
            cached = self.repo.get_memory_card()
            return cached["card_text"][:max_chars] if cached else ""

        content_hash = hashlib.sha256(f"{max_chars}:{raw}".encode("utf-8")).hexdigest()
        cached = self.repo.get_memory_card()
        if cached is not None and cached["content_hash"] == content_hash:
            return cached["card_text"][:max_chars]

        if self.summarizer_fn is not None:
            card = _compact_truncate(self.summarizer_fn(raw, max_chars), max_chars)
        else:
            card = _compact_truncate(raw, max_chars)

        self.repo.save_memory_card(content_hash=content_hash, card_text=card, updated_at=now or datetime.now(timezone.utc))
        return card
