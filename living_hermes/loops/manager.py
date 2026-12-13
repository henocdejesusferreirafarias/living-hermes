# living_hermes/loops/manager.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import re

from living_hermes.models import Gate1Decision, OpenLoop, Signal
from living_hermes.storage.repositories import StorageRepository


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[a-zA-Z0-9À-ÿ-]{3,}", text)}


class OpenLoopManager:
    def __init__(self, repo: StorageRepository) -> None:
        self.repo = repo

    def match_top_k(self, signal: Signal, k: int = 5, now: datetime | None = None) -> list[OpenLoop]:
        current = now or datetime.now(timezone.utc)
        open_loops = self.repo.list_loops(status="open")
        if not open_loops:
            return []

        sig_entities = {e.lower() for e in signal.entities}
        sig_tokens = _tokens(f"{signal.title} {signal.body}")

        scored: list[tuple[float, OpenLoop]] = []
        for loop in open_loops:
            if loop.origin_source == "initiative" or (
                signal.channel_id and loop.origin_channel and signal.channel_id != loop.origin_channel
            ):
                continue
            loop_entities = {e.lower() for e in loop.entities}
            loop_tokens = _tokens(f"{loop.topic} {loop.summary}")
            entity_overlap = len(sig_entities & loop_entities) * 3.0
            token_overlap = len(sig_tokens & loop_tokens) * 1.0
            if entity_overlap == 0.0 and token_overlap == 0.0:
                continue
            urgency_bonus = 0.0
            if loop.due_at is not None:
                days_left = (loop.due_at - current).total_seconds() / 86400.0
                if -1 <= days_left <= 7:
                    urgency_bonus = max(0.2, 2.0 - max(0.0, days_left) * 0.25)
            score = entity_overlap + token_overlap + urgency_bonus
            scored.append((score, loop))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [loop for _, loop in scored[:k]]

    def _find_merge_candidate(
        self,
        signal: Signal,
        target_kind: str = "",
        now: datetime | None = None,
        temporal_window_seconds: int = 900,
    ) -> OpenLoop | None:
        sig_ents = {e.lower() for e in signal.entities}
        sig_toks = _tokens(signal.title)
        open_loops = self.repo.list_loops(status="open")
        best_score = 0
        best_loop: OpenLoop | None = None
        tied = False

        for loop in open_loops:
            if loop.origin_source == "initiative" or (
                signal.channel_id and loop.origin_channel and signal.channel_id != loop.origin_channel
            ):
                continue
            cand_ents = {e.lower() for e in loop.entities}
            cand_toks = _tokens(loop.topic)
            entity_matches = len(sig_ents & cand_ents) if sig_ents else 0
            title_matches = len(sig_toks & cand_toks)
            if entity_matches == 0 and title_matches < 2:
                continue
            score = entity_matches * 3 + title_matches
            if score > best_score:
                best_score = score
                best_loop = loop
                tied = False
            elif score == best_score:
                tied = True

        if best_loop is not None:
            return None if tied else best_loop

        # Temporal merge for sequential turns in the same active conversation thread (<= 15 min)
        if signal.kind == "conversation":
            current = now or signal.created_at or datetime.now(timezone.utc)
            is_short = bool(signal.metadata.get("is_short_continuation"))
            recent_matches: list[OpenLoop] = []
            for loop in open_loops:
                if loop.origin_source != signal.source:
                    continue
                if loop.origin_channel and signal.channel_id and loop.origin_channel != signal.channel_id:
                    continue
                age = abs((current - loop.updated_at).total_seconds())
                if age > temporal_window_seconds:
                    continue
                continuation = re.match(
                    r"(?i)^(sabe, |e se |também |além disso)", signal.body.removeprefix("Usuário: ")
                )
                if is_short or (target_kind and loop.kind == target_kind and continuation):
                    recent_matches.append(loop)
            if len(recent_matches) == 1:
                return recent_matches[0]

        return None

    def create_or_update_from_signal(
        self,
        signal: Signal,
        decision: Gate1Decision,
        due_at: datetime | None = None,
        next_check_at: datetime | None = None,
        now: datetime | None = None,
    ) -> OpenLoop:
        current = now or datetime.now(timezone.utc)
        kind = decision.loop_kind if decision.loop_kind != "none" else "follow_up"
        candidate = None
        if decision.merge_target and decision.merge_target != "new":
            candidate = self.repo.get_loop(decision.merge_target)
            if candidate and (candidate.status != "open" or candidate.origin_source == "initiative"
                              or candidate.origin_channel != signal.channel_id):
                candidate = None
        elif decision.merge_target is None and not signal.metadata.get("memory_sweep"):
            candidate = self._find_merge_candidate(signal, target_kind=kind, now=current)
        if candidate is not None:
            merged_entities = list(dict.fromkeys([*candidate.entities, *signal.entities]))[:12]
            candidate.entities = merged_entities
            snippet = signal.body.strip()[:180]
            if snippet:
                combined = f"{candidate.summary} | {snippet}".strip(" |")
                candidate.summary = combined[-500:].lstrip(" |") if len(combined) > 500 else combined
            if due_at is not None:
                candidate.due_at = due_at
            if next_check_at is not None:
                candidate.next_check_at = next_check_at
            candidate.updated_at = current
            self.repo.upsert_loop(candidate)
            return candidate

        loop_hash = hashlib.sha256(f"{signal.source}:{signal.title}:{current.isoformat()}".encode("utf-8")).hexdigest()[:10]
        default_next = next_check_at or (current + timedelta(hours=24))
        loop = OpenLoop(
            loop_id=f"loop-{loop_hash}",
            topic=(signal.title or signal.body[:80] or "Open loop")[:120],
            kind=kind,
            summary=(signal.body or signal.title)[:500],
            entities=list(signal.entities),
            origin_source=signal.source,
            origin_channel=signal.channel_id,
            due_at=due_at,
            next_check_at=default_next,
            expires_at=current + timedelta(days=90),
            status="open",
            updated_at=current,
        )
        self.repo.upsert_loop(loop)
        return loop

    def get_due_loops(self, now: datetime | None = None) -> list[OpenLoop]:
        current = now or datetime.now(timezone.utc)
        due: list[OpenLoop] = []
        for loop in self.repo.list_loops(status="open"):
            if loop.expires_at is not None and loop.expires_at <= current:
                loop.status = "expired"
                loop.updated_at = current
                self.repo.upsert_loop(loop)
                continue
            if loop.next_check_at is not None and loop.next_check_at <= current:
                due.append(loop)
        return due

    def resolve_loop(self, loop_id: str, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        with self.repo.db.connect() as conn:
            changed = conn.execute(
                "UPDATE open_loops SET status='resolved',updated_at=? WHERE loop_id=? AND status='open'",
                (current.isoformat(), loop_id),
            )
            conn.execute("UPDATE pending_approvals SET status='rejected' WHERE loop_id=? AND status='pending'",
                         (loop_id,))
            return changed.rowcount == 1

    def snooze_loop(self, loop_id: str, until: datetime, now: datetime | None = None) -> bool:
        loop = self.repo.get_loop(loop_id)
        if loop is None:
            return False
        loop.status = "open"
        loop.next_check_at = until
        loop.updated_at = now or datetime.now(timezone.utc)
        self.repo.upsert_loop(loop)
        return True
