from __future__ import annotations

from datetime import datetime, timedelta, timezone

from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.decision.fallback_engine import FallbackDecisionEngine, ResilientDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.models import ActionProposal, Gate2Decision


class FakeJevClient:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[dict] = []
        self.entered = False
        self.exited = False

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exited = True

    def system_one(self, state: dict, questions: dict):
        self.calls.append({"state": state, "questions": list(questions.keys())})
        return self.responses


def test_jev_engine_parses_choice_score_and_noul_probabilities():
    fake = FakeJevClient({
        "creates_or_updates_loop": {"value": True, "probability": 0.94},
        "loop_kind": {"value": "event_prep", "probability": 0.88},
        "worth_investigating": {"value": True, "probability": 0.91},
        "relevance": {"value": 0.89},
        "urgency": {"value": "investigate_now", "probability": 0.85},
    })
    cfg = LivingHermesConfig().jev
    engine = JevDecisionEngine(cfg, client_factory=lambda: fake)
    g1 = engine.evaluate_gate1({"signal": {"title": "Ingresso cinema"}})
    assert g1.creates_or_updates_loop is True
    assert g1.loop_kind == "event_prep"
    assert g1.worth_investigating is True
    assert g1.urgency == "investigate_now"
    assert g1.engine_used == "jev"


def test_jev_engine_parses_live_typesafe_v1_systemone_response_format():
    live_resp = {
        "model": "jev-1.14.0",
        "answers": {
            "creates_or_updates_loop": {"type": "noul", "noul": 0.88},
            "loop_kind": {"type": "choice", "choice": "deadline", "confidence": 0.72, "probabilities": {"deadline": 0.81}},
            "worth_investigating": {"type": "noul", "noul": 0.94},
            "relevance": {"type": "score", "score": 3.26, "confidence": 0.75, "legend": {"0": "a", "1": "b", "2": "c", "3": "d", "4": "e"}},
            "urgency": {"type": "choice", "choice": "urgent_interrupt", "confidence": 0.37, "probabilities": {"urgent_interrupt": 0.53}},
        },
    }
    engine = JevDecisionEngine(LivingHermesConfig().jev, client_factory=lambda: FakeJevClient(live_resp))
    g1 = engine.evaluate_gate1({"signal": {"title": "Supabase project going to be paused"}})
    assert g1.creates_or_updates_loop is True
    assert g1.loop_kind == "deadline"
    assert g1.worth_investigating is True
    assert g1.urgency == "urgent_interrupt"
    assert abs(g1.relevance - 0.815) < 0.01
    assert g1.raw_probabilities["worth"] == 0.94
    assert g1.raw_probabilities["urgency"] == 0.53
    assert fake.entered and fake.exited


def test_jev_engine_evaluate_gate2_handles_safe_and_unsafe_auto_execute():
    fake_safe = FakeJevClient({
        "should_notify_now": {"value": True, "probability": 0.92},
        "notification_value": {"value": 0.87},
        "action_risk": {"value": "low_risk_internal", "probability": 0.95},
        "auto_execute_safe": {"value": True, "probability": 0.93},
    })
    cfg = LivingHermesConfig().jev
    g2_safe = JevDecisionEngine(cfg, client_factory=lambda: fake_safe).evaluate_gate2({"finding": {"topic": "x"}})
    assert g2_safe.should_notify_now is True
    assert g2_safe.notification_value == 0.87
    assert g2_safe.action_risk == "low_risk_internal"
    assert g2_safe.auto_execute_safe is True
    assert g2_safe.auto_execute_confidence == 0.93
    assert g2_safe.engine_used == "jev"

    fake_unsafe = FakeJevClient({
        "should_notify_now": {"value": False, "probability": 0.8},
        "notification_value": {"value": 0.2},
        "action_risk": {"value": "external_reversible", "probability": 0.9},
        "auto_execute_safe": {"value": False, "probability": 0.91},
    })
    g2_unsafe = JevDecisionEngine(cfg, client_factory=lambda: fake_unsafe).evaluate_gate2({"finding": {"topic": "y"}})
    assert g2_unsafe.auto_execute_safe is False
    assert g2_unsafe.auto_execute_confidence == 0.0


def test_circuit_breaker_falls_back_after_three_failures():
    class FailingPrimary:
        def evaluate_gate1(self, state):
            raise TimeoutError("Jev API timeout")

        def evaluate_gate2(self, state):
            raise TimeoutError("Jev API timeout")

    fallback = FallbackDecisionEngine()
    resilient = ResilientDecisionEngine(primary=FailingPrimary(), fallback=fallback, failure_threshold=3, cooldown_seconds=300)
    t0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    for _ in range(3):
        dec = resilient.evaluate_gate1({"signal": {"title": "Urgent alert"}}, now=t0)
        assert dec.engine_used == "fallback_heuristic"
    assert resilient.circuit_open_until == t0 + timedelta(seconds=300)


def test_circuit_breaker_recovers_after_cooldown():
    class FlakyPrimary:
        def __init__(self):
            self.should_fail = True

        def evaluate_gate1(self, state):
            if self.should_fail:
                raise TimeoutError("down")
            return JevDecisionEngine(
                LivingHermesConfig().jev,
                client_factory=lambda: FakeJevClient({
                    "creates_or_updates_loop": {"value": False, "probability": 0.9},
                    "loop_kind": {"value": "none", "probability": 0.9},
                    "worth_investigating": {"value": False, "probability": 0.9},
                    "relevance": {"value": 0.1},
                    "urgency": {"value": "ignore", "probability": 0.9},
                }),
            ).evaluate_gate1(state)

        def evaluate_gate2(self, state):
            raise TimeoutError("down")

    primary = FlakyPrimary()
    resilient = ResilientDecisionEngine(primary=primary, fallback=FallbackDecisionEngine(), failure_threshold=2, cooldown_seconds=60)
    t0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    resilient.evaluate_gate1({"signal": {"title": "a"}}, now=t0)
    resilient.evaluate_gate1({"signal": {"title": "a"}}, now=t0)
    assert resilient.circuit_open_until == t0 + timedelta(seconds=60)

    # During cooldown, even if primary recovers, circuit stays open
    primary.should_fail = False
    during = resilient.evaluate_gate1({"signal": {"title": "Urgent"}}, now=t0 + timedelta(seconds=30))
    assert during.engine_used == "fallback_heuristic"

    # After cooldown expires, primary is called and succeeds
    after = resilient.evaluate_gate1({"signal": {"title": "Urgent"}}, now=t0 + timedelta(seconds=61))
    assert after.engine_used == "jev"
    assert resilient.circuit_open_until is None
    assert resilient.consecutive_failures == 0


def test_fallback_engine_llm_and_heuristic_paths():
    # Valid LLM JSON
    llm_engine = FallbackDecisionEngine(
        llm_complete_fn=lambda _p: '```json\n{"creates_or_updates_loop": true, "loop_kind": "deadline", "worth_investigating": true, "relevance": 0.88, "urgency": "investigate_now"}\n```'
    )
    g1 = llm_engine.evaluate_gate1({"signal": {"title": "Anything"}})
    assert g1.engine_used == "fallback_llm"
    assert g1.loop_kind == "deadline"

    # Invalid LLM output falls back cleanly to heuristic and respects [mute] + quiet hours
    bad_llm = FallbackDecisionEngine(llm_complete_fn=lambda _p: "not json at all")
    muted = bad_llm.evaluate_gate1({"signal": {"title": "Urgent promo"}, "matched_prefs": ["[mute] promo"]})
    assert muted.engine_used == "fallback_heuristic"
    assert muted.worth_investigating is False
    assert muted.urgency == "ignore"

    g2_quiet = bad_llm.evaluate_gate2({"delivery_ctx": {"quiet": True}, "evidence": {"confirmed": 2}})
    assert g2_quiet.should_notify_now is False
    assert g2_quiet.auto_execute_safe is False


def test_policy_gate_enforces_shadow_mode_thresholds_and_irreversible_guard():
    proposal = ActionProposal(category="draft_reply", tool_name="gmail_create_draft", target="user@x.com")

    # Shadow mode NEVER auto-executes
    shadow_cfg = LivingHermesConfig(mode="shadow")
    shadow_cfg.autonomy.categories["draft_reply"] = AutonomyCategoryConfig(policy="auto", min_confidence=0.90)
    g2_high = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="low_risk_internal", auto_execute_safe=True, auto_execute_confidence=0.95)
    assert PolicyGate(shadow_cfg).evaluate_action(proposal, g2_high).decision == "ask_approval"

    # Live mode: 0.89 < 0.90 -> ask_approval; 0.90 >= 0.90 -> auto_execute
    live_cfg = LivingHermesConfig(mode="live")
    live_cfg.autonomy.categories["draft_reply"] = AutonomyCategoryConfig(policy="auto", min_confidence=0.90)
    g2_below = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="low_risk_internal", auto_execute_safe=True, auto_execute_confidence=0.89)
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_below).decision == "ask_approval"
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_high).decision == "auto_execute"

    # High risk irreversible blocked even if category is auto
    g2_irrev = Gate2Decision(should_notify_now=True, notification_value=0.9, action_risk="high_risk_irreversible", auto_execute_safe=True, auto_execute_confidence=0.99)
    assert PolicyGate(live_cfg).evaluate_action(proposal, g2_irrev).decision == "ask_approval"

    # Destructive category denied outright
    bad_prop = ActionProposal(category="destructive", tool_name="rm_rf", target="/")
    assert PolicyGate(live_cfg).evaluate_action(bad_prop, g2_high).decision == "deny"

    # None proposal -> no_action; unknown category -> default_policy (ask)
    assert PolicyGate(live_cfg).evaluate_action(None, g2_high).decision == "no_action"
    unknown_prop = ActionProposal(category="unknown_cat", tool_name="some_tool", target="x")
    assert PolicyGate(live_cfg).evaluate_action(unknown_prop, g2_high).decision == "ask_approval"
