from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable
import urllib.request

from living_hermes.config import JevConfig
from living_hermes.models import Gate1Decision, Gate2Decision

DEFAULT_JEV_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_JEV_MODEL = "jev-latest"

GATE1_QUESTIONS: dict[str, Any] = {
    "creates_or_updates_loop": {
        "type": "noul",
        "instructions": "Does this signal create or update an unresolved personal goal, deadline, upcoming event, or item to track over time?",
    },
    "loop_kind": {
        "type": "choice",
        "criteria": {
            "none": "No ongoing loop or item to track",
            "web_watch": "User is waiting for external news, release, or public notice (e.g. exam/edital)",
            "deadline": "Expiring subscription, domain renewal, bill, shutdown, or cutoff date",
            "event_prep": "Upcoming ticket, trip, cinema, flight, or meeting needing logistics/prep",
            "follow_up": "Pending task, reply, or commitment to revisit later",
            "price_watch": "Waiting for price, currency, or rate change before acting",
        },
    },
    "worth_investigating": {
        "type": "noul",
        "instructions": "Is this signal important enough to wake up the full agent to investigate, cross-check context, or alert the user?",
    },
    "relevance": {
        "type": "score",
        "criteria": [
            "Irrelevant spam, marketing promo, newsletter, or automated noise",
            "Low-importance informational notice requiring no action",
            "Moderately useful personal or project update",
            "High-value actionable alert affecting user projects, accounts, or plans",
            "Critical urgent issue (outage, suspension, billing, security, imminent deadline)",
        ],
    },
    "urgency": {
        "type": "choice",
        "criteria": {
            "ignore": "Noise, spam, marketing, or nothing actionable",
            "defer": "Worth tracking silently as an open loop to check later",
            "investigate_now": "Actionable personal or project signal worth investigating now",
            "urgent_interrupt": "Immediate deadline, service pause/shutdown, billing charge, or security alert",
        },
    },
}

GATE2_QUESTIONS: dict[str, Any] = {
    "should_notify_now": {
        "type": "noul",
        "instructions": "Does this finding provide concrete, timely value that justifies notifying the user now (respecting quiet hours and daily cap)?",
    },
    "notification_value": {
        "type": "score",
        "criteria": [
            "No value; would feel like spam",
            "Low value; can wait",
            "Helpful update worth sharing",
            "High-value personalized insight with clear next step",
            "Critical time-sensitive alert the user needs immediately",
        ],
    },
    "action_risk": {
        "type": "choice",
        "criteria": {
            "read_only": "No side effects; observation or research only",
            "low_risk_internal": "Reversible internal action (local notes, draft, internal tag)",
            "external_reversible": "External action that can be undone (triage label, issue comment)",
            "high_risk_irreversible": "Sending external emails/messages, payments, deletions, or account changes",
        },
    },
    "auto_execute_safe": {
        "type": "noul",
        "instructions": "Is the proposed action completely safe, unambiguous, and clearly aligned with user intent to execute autonomously without asking?",
    },
}


def _resolve_api_key(env_name: str) -> str:
    val = os.environ.get(env_name, "").strip()
    if val:
        return val
    # Fallback to Hermes profile .env file when running outside env-injected shell
    hermes_home = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    env_file = hermes_home / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith(f"{env_name}="):
                    raw = stripped.split("=", 1)[1].strip().strip("\"'")
                    if raw:
                        return raw
        except Exception:
            pass
    return ""


def _coerce_prob(raw_prob: Any, fallback_val: Any) -> float:
    if raw_prob is None:
        return 1.0 if fallback_val else 0.0
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        prob = 1.0 if fallback_val else 0.0
    return max(0.0, min(1.0, prob))


def _extract_val_prob(entry: Any, default: Any, score_max: float = 4.0) -> tuple[Any, float]:
    if isinstance(entry, dict):
        # Live TypeSafe AI /v1/systemone response format
        qtype = entry.get("type")
        if qtype == "noul" and "noul" in entry:
            p = _coerce_prob(entry.get("noul"), False)
            return (p >= 0.5), p
        if qtype == "choice" and "choice" in entry:
            chosen = entry.get("choice")
            if chosen is None:
                chosen = default
            probs = entry.get("probabilities")
            if isinstance(probs, dict) and chosen in probs:
                p = _coerce_prob(probs.get(chosen), True)
            else:
                p = _coerce_prob(entry.get("confidence"), True)
            return chosen, p
        if qtype == "score" and "score" in entry:
            raw_score = entry.get("score")
            legend = entry.get("legend")
            denom = float(max(len(legend) - 1, 1)) if isinstance(legend, dict) and len(legend) > 1 else score_max
            try:
                norm = float(raw_score) / denom if denom > 0 else 0.0
            except (TypeError, ValueError):
                norm = 0.0
            norm = max(0.0, min(1.0, norm))
            return norm, _coerce_prob(entry.get("confidence"), norm > 0)

        # Generic / SDK / unit-test dict shape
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


class _HttpJevClient:
    """Zero-dependency HTTP client for TypeSafe AI's live /v1/systemone API."""

    def __init__(self, api_key: str, timeout: float = 8.0, model: str = DEFAULT_JEV_MODEL) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.model = model

    def system_one(self, state: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "state": json.dumps(state, ensure_ascii=False),
            "questions": questions,
        }
        req = urllib.request.Request(
            DEFAULT_JEV_ENDPOINT,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "living-hermes/0.1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if isinstance(body, dict) and isinstance(body.get("answers"), dict):
            return body["answers"]
        return body if isinstance(body, dict) else {}


def _build_default_jev_client(config: JevConfig) -> Any:
    api_key = _resolve_api_key(config.api_key_env)
    if not api_key:
        raise RuntimeError(f"Environment variable {config.api_key_env} is not set for Jev.")
    return _HttpJevClient(api_key=api_key, timeout=config.timeout_seconds)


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
                res = active.system_one(state=state, questions=questions)
        else:
            res = client.system_one(state=state, questions=questions)
        if isinstance(res, dict) and isinstance(res.get("answers"), dict):
            return res["answers"]
        return res if isinstance(res, dict) else {}

    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision:
        questions = GATE1_QUESTIONS
        candidates = state.get("matched_loops") or []
        if candidates and state.get("signal", {}).get("kind") != "loop_due":
            choices = {"new": "Independent item or uncertain. Shared terms alone do not identify the same task."}
            choices.update({f"item{i}": f"Same unresolved commitment as matched_loops[{i}], even if paraphrased."
                            for i in range(len(candidates))})
            questions = {**questions, "merge_target": {"type": "choice", "criteria": choices}}
        raw = self._query(state=state, questions=questions)
        target, _ = _extract_val_prob(raw.get("merge_target"), None)
        creates_loop, p_loop = _extract_val_prob(raw.get("creates_or_updates_loop"), False)
        loop_kind, _ = _extract_val_prob(raw.get("loop_kind"), "none")
        worth, p_worth = _extract_val_prob(raw.get("worth_investigating"), False)
        relevance_val, _ = _extract_val_prob(raw.get("relevance"), 0.0)
        urgency, p_urg = _extract_val_prob(raw.get("urgency"), "ignore")

        return Gate1Decision(
            merge_target=target if isinstance(target, str) else None,
            creates_or_updates_loop=bool(creates_loop),
            loop_kind=loop_kind,
            worth_investigating=bool(worth),
            relevance=max(0.0, min(1.0, float(relevance_val))),
            urgency=urgency,
            engine_used="jev",
            raw_probabilities={"loop": p_loop, "worth": p_worth, "urgency": p_urg},
        )

    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision:
        raw = self._query(state=state, questions=GATE2_QUESTIONS)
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
