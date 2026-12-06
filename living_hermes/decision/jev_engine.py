from __future__ import annotations

import json
import os
from typing import Any, Callable

from living_hermes.config import JevConfig
from living_hermes.models import Gate1Decision, Gate2Decision


def _coerce_prob(raw_prob: Any, fallback_val: Any) -> float:
    if raw_prob is None:
        return 1.0 if fallback_val else 0.0
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        prob = 1.0 if fallback_val else 0.0
    return max(0.0, min(1.0, prob))


def _extract_val_prob(entry: Any, default: Any) -> tuple[Any, float]:
    if isinstance(entry, dict):
        val = entry.get("value")
        if val is None:
            val = default
        raw_prob = entry.get("probability")
        if raw_prob is None:
            raw_prob = entry.get("confidence")
        return val, _coerce_prob(raw_prob, val)
    if hasattr(entry, "value"):
        val = getattr(entry, "value")
        if val is None:
            val = default
        raw_prob = getattr(entry, "probability", None)
        if raw_prob is None:
            raw_prob = getattr(entry, "confidence", None)
        return val, _coerce_prob(raw_prob, val)
    if entry is None:
        return default, 0.0
    return entry, 1.0


def _build_default_jev_client(config: JevConfig) -> Any:
    api_key = os.environ.get(config.api_key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"Environment variable {config.api_key_env} is not set for Jev.")
    from typesafe_sdk import TypeSafeClient  # type: ignore[import-not-found]

    return TypeSafeClient(api_key=api_key, timeout=config.timeout_seconds)


def _jev_primitives() -> tuple[Any, Any, Any]:
    try:
        from typesafe_sdk import Choice, Noul, Score  # type: ignore[import-not-found]

        return Choice, Score, Noul
    except ImportError:
        # Lightweight descriptor fallback used when testing with injected fake clients
        return (
            lambda options: {"type": "choice", "options": options},
            lambda min_val=0.0, max_val=1.0: {"type": "score", "min": min_val, "max": max_val},
            lambda: {"type": "noul"},
        )


class JevDecisionEngine:
    def __init__(self, config: JevConfig, client_factory: Callable[[], Any] | None = None) -> None:
        self.config = config
        self._client_factory = client_factory or (lambda: _build_default_jev_client(config))

    def _query(self, state: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any]:
        payload_size = len(json.dumps(state, ensure_ascii=False))
        if payload_size > self.config.max_state_chars:
            raise ValueError(
                f"Jev state payload ({payload_size} chars) exceeds max_state_chars ({self.config.max_state_chars})."
            )
        client = self._client_factory()
        if hasattr(client, "__enter__"):
            with client as active:
                return active.system_one(state=state, questions=questions)
        return client.system_one(state=state, questions=questions)

    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision:
        Choice, Score, Noul = _jev_primitives()
        raw = self._query(
            state=state,
            questions={
                "creates_or_updates_loop": Noul(),
                "loop_kind": Choice(["none", "web_watch", "deadline", "event_prep", "follow_up", "price_watch"]),
                "worth_investigating": Noul(),
                "relevance": Score(min_val=0.0, max_val=1.0),
                "urgency": Choice(["ignore", "defer", "investigate_now", "urgent_interrupt"]),
            },
        )
        creates_loop, p_loop = _extract_val_prob(raw.get("creates_or_updates_loop"), False)
        loop_kind, _ = _extract_val_prob(raw.get("loop_kind"), "none")
        worth, p_worth = _extract_val_prob(raw.get("worth_investigating"), False)
        relevance_val, _ = _extract_val_prob(raw.get("relevance"), 0.0)
        urgency, p_urg = _extract_val_prob(raw.get("urgency"), "ignore")

        return Gate1Decision(
            creates_or_updates_loop=bool(creates_loop),
            loop_kind=loop_kind,
            worth_investigating=bool(worth),
            relevance=max(0.0, min(1.0, float(relevance_val))),
            urgency=urgency,
            engine_used="jev",
            raw_probabilities={"loop": p_loop, "worth": p_worth, "urgency": p_urg},
        )

    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision:
        Choice, Score, Noul = _jev_primitives()
        raw = self._query(
            state=state,
            questions={
                "should_notify_now": Noul(),
                "notification_value": Score(min_val=0.0, max_val=1.0),
                "action_risk": Choice(["read_only", "low_risk_internal", "external_reversible", "high_risk_irreversible"]),
                "auto_execute_safe": Noul(),
            },
        )
        notify, _ = _extract_val_prob(raw.get("should_notify_now"), False)
        notif_val, _ = _extract_val_prob(raw.get("notification_value"), 0.0)
        risk, _ = _extract_val_prob(raw.get("action_risk"), "read_only")
        auto_safe, auto_prob = _extract_val_prob(raw.get("auto_execute_safe"), False)

        return Gate2Decision(
            should_notify_now=bool(notify),
            notification_value=max(0.0, min(1.0, float(notif_val))),
            action_risk=risk,
            auto_execute_safe=bool(auto_safe),
            auto_execute_confidence=auto_prob if auto_safe else 0.0,
            engine_used="jev",
        )
