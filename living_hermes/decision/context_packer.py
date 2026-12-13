from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Callable

from living_hermes.memory_bridge.sources import PROFILE_CHARS
from living_hermes.models import InvestigationResult, OpenLoop, PreferenceRule, Signal


def _clip(text: str, limit: int) -> str:
    clean = " ".join((text or "").split())
    if limit <= 0:
        return ""
    if len(clean) <= limit:
        return clean
    if limit == 1:
        return "…"
    return clean[: limit - 1].rstrip() + "…"


def _match_preferences(preferences: list[PreferenceRule], haystack: str, max_rules: int = 3) -> list[str]:
    lower = haystack.lower()
    matched: list[str] = []
    for pref in preferences:
        if pref.scope == "global" or pref.match_pattern.lower() in lower:
            matched.append(_clip(f"[{pref.rule_type}] {pref.instruction}", 60))
            if len(matched) >= max_rules:
                break
    return matched


class ContextPacker:
    """Packs compact, deterministically-bounded state dicts for Jev's small context window."""

    def __init__(self, max_state_chars: int = 4000) -> None:
        self.max_state_chars = max_state_chars

    def _size(self, state: dict[str, Any]) -> int:
        return len(json.dumps(state, ensure_ascii=False))

    def _shrink_string_field(
        self,
        state: dict[str, Any],
        getter: Callable[[], str],
        setter: Callable[[str], None],
        min_len: int,
    ) -> None:
        if self._size(state) <= self.max_state_chars:
            return
        orig = getter()
        if len(orig) <= min_len:
            return
        # Check if shrinking all the way to min_len fits; if not, set to min_len and let later fields trim.
        floor_val = _clip(orig, min_len)
        setter(floor_val)
        if self._size(state) > self.max_state_chars:
            return
        lo, hi = min_len, len(orig)
        best = floor_val
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate = _clip(orig, mid)
            setter(candidate)
            if self._size(state) <= self.max_state_chars:
                best = candidate
                lo = mid + 1
            else:
                hi = mid - 1
        setter(best)

    def _trim_dict(self, state: dict[str, Any], val: dict[str, Any], min_len: int) -> None:
        # 1. Primary text subkeys first
        for subkey in ("snippet", "summary", "title"):
            if subkey in val and isinstance(val[subkey], str) and self._size(state) > self.max_state_chars:
                self._shrink_string_field(
                    state,
                    getter=lambda k=subkey: val[k],
                    setter=lambda s, k=subkey: val.__setitem__(k, s),
                    min_len=min_len,
                )
        # 2. List subkeys (e.g., entities) if still over budget
        for subkey, subval in val.items():
            if isinstance(subval, list):
                while subval and self._size(state) > self.max_state_chars:
                    subval.pop()
        # 3. Remaining string subkeys (e.g., topic, target, actor, tool, src, channel)
        for subkey in list(val.keys()):
            if subkey in ("snippet", "summary", "title", "kind", "ts", "reversible"):
                continue
            if isinstance(val[subkey], str) and self._size(state) > self.max_state_chars:
                self._shrink_string_field(
                    state,
                    getter=lambda k=subkey: val[k],
                    setter=lambda s, k=subkey: val.__setitem__(k, s),
                    min_len=min_len,
                )

    def _fit_budget(self, state: dict[str, Any], trim_order: list[str]) -> dict[str, Any]:
        for min_len in (20, 0):
            fields = trim_order if min_len > 0 else list(dict.fromkeys([*trim_order, *state.keys()]))
            for field in fields:
                if self._size(state) <= self.max_state_chars:
                    return state
                val = state.get(field)
                if isinstance(val, list):
                    while val and self._size(state) > self.max_state_chars:
                        val.pop()
                elif isinstance(val, str):
                    self._shrink_string_field(
                        state,
                        getter=lambda f=field: state[f],
                        setter=lambda s, f=field: state.__setitem__(f, s),
                        min_len=min_len,
                    )
                elif isinstance(val, dict):
                    self._trim_dict(state, val, min_len=min_len)
        return state

    def pack_gate1(
        self,
        signal: Signal,
        matched_loops: list[OpenLoop],
        user_card: str,
        preferences: list[PreferenceRule],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(timezone.utc)
        haystack = f"{signal.source} {signal.actor} {signal.title} {signal.body} {' '.join(signal.entities)}"

        loop_lines = [
            _clip(
                f"{lp.loop_id}|{lp.kind}|{lp.topic}|{lp.due_at.date().isoformat() if lp.due_at else '-'}",
                85,
            )
            for lp in matched_loops[:5]
        ]
        snippet_cap = max(320, self.max_state_chars - 1200)
        state: dict[str, Any] = {
            "signal": {
                "src": _clip(signal.source, 32),
                "kind": signal.kind,
                "ts": signal.created_at.strftime("%Y-%m-%dT%H:%M"),
                "actor": _clip(signal.actor, 48),
                "title": _clip(signal.title, 100),
                "snippet": _clip(signal.body, snippet_cap),
                "entities": [_clip(e, 28) for e in signal.entities[:5]],
            },
            "matched_loops": loop_lines,
            "user_card": _clip(user_card, min(PROFILE_CHARS, max(250, self.max_state_chars - 1250))),
            "matched_prefs": _match_preferences(preferences, haystack, max_rules=3),
            "clock": ts.strftime("%Y-%m-%d %H:%M %a"),
        }
        return self._fit_budget(state, trim_order=["matched_prefs", "matched_loops", "user_card", "signal"])

    def pack_gate2(
        self,
        finding: InvestigationResult,
        delivery_ctx: dict[str, Any],
        preferences: list[PreferenceRule],
    ) -> dict[str, Any]:
        haystack = f"{finding.topic} {finding.summary} {finding.proposed_action.category if finding.proposed_action else ''}"
        proposed = None
        if finding.proposed_action is not None:
            proposed = {
                "category": finding.proposed_action.category,
                "tool": _clip(finding.proposed_action.tool_name, 48),
                "target": _clip(finding.proposed_action.target, 90),
                "reversible": finding.proposed_action.reversible,
                "summary": _clip(finding.proposed_action.summary, 140),
            }
        state: dict[str, Any] = {
            "finding": {
                "topic": _clip(finding.topic, 80),
                "summary": _clip(finding.summary, 380),
            },
            "proposed_action": proposed,
            "delivery_ctx": {
                "hour": delivery_ctx.get("local_hour"),
                "quiet": bool(delivery_ctx.get("in_quiet_hours", False)),
                "sent_today": delivery_ctx.get("sent_today", 0),
                "cap": delivery_ctx.get("daily_cap", 8),
                "hrs_since_topic": delivery_ctx.get("hrs_since_topic_msg"),
                "channel": _clip(str(delivery_ctx.get("last_channel", "")), 40),
            },
            "evidence": {
                "confirmed": len(finding.facts),
                "gaps": len(finding.unconfirmed_gaps),
                "has_deadline": finding.has_deadline,
            },
            "matched_prefs": _match_preferences(preferences, haystack, max_rules=3),
        }
        return self._fit_budget(state, trim_order=["matched_prefs", "finding", "proposed_action"])
