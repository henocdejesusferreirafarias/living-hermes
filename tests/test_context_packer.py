from __future__ import annotations

from datetime import datetime, timezone
import json

from living_hermes.decision.context_packer import ContextPacker
from living_hermes.models import ActionProposal, InvestigationResult, OpenLoop, PreferenceRule, Signal


def test_gate1_packer_enforces_hard_char_cap_under_extreme_inputs():
    packer = ContextPacker(max_state_chars=1500)
    huge_sig = Signal(
        signal_id="sig-huge",
        source="probe:gmail",
        kind="email",
        actor="alerts@hostinger.com",
        title="A" * 500,
        body="B" * 10000,
        entities=[f"ent-{i}" for i in range(20)],
    )
    loops = [
        OpenLoop(
            loop_id=f"loop-{i}",
            topic=f"Very long topic name number {i} " + "X" * 100,
            kind="deadline",
            summary="Y" * 400,
        )
        for i in range(20)
    ]
    prefs = [
        PreferenceRule(
            pref_id=f"p-{i}",
            scope="sender",
            match_pattern="alerts@hostinger.com",
            rule_type="prioritize",
            instruction="Always alert on Hostinger renewals " + "Z" * 120,
        )
        for i in range(10)
    ]
    state = packer.pack_gate1(
        signal=huge_sig,
        matched_loops=loops,
        user_card="C" * 1000,
        preferences=prefs,
        now=datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc),
    )
    serialized = json.dumps(state, ensure_ascii=False)
    assert len(serialized) <= 1500
    assert len(state["user_card"]) <= 250
    assert len(state["matched_loops"]) <= 5


def test_gate2_packer_enforces_hard_char_cap():
    packer = ContextPacker(max_state_chars=1500)
    finding = InvestigationResult(
        signal_id="s1",
        topic="Domínio Hostinger",
        summary="S" * 2000,
        facts=["f1", "f2"],
        unconfirmed_gaps=["auto-renew unknown"],
        proposed_action=ActionProposal(
            category="draft_reply",
            tool_name="gmail_create_draft",
            target="suporte@hostinger.com",
            summary="R" * 600,
        ),
    )
    state = packer.pack_gate2(
        finding=finding,
        delivery_ctx={"local_hour": 14, "in_quiet_hours": False, "sent_today": 1, "daily_cap": 8, "last_channel": "telegram:1"},
        preferences=[],
    )
    assert len(json.dumps(state, ensure_ascii=False)) <= 1500


def test_packers_enforce_tight_cap_with_json_escaped_characters():
    packer = ContextPacker(max_state_chars=400)
    quoted_sig = Signal(
        signal_id="sig-quotes",
        source='probe:"gmail"\\main',
        kind="email",
        actor='"admin"@example.com\\test',
        title='Alert: "Urgent" \\ "Action" ' * 10,
        body='Body with "quotes" and \\backslashes\\ ' * 50,
        entities=['"entity\\1"', '"entity\\2"', '"entity\\3"', '"entity\\4"', '"entity\\5"'],
    )
    loops = [
        OpenLoop(loop_id=f'l"{i}', topic='"Topic\\" ' * 10, kind="deadline")
        for i in range(5)
    ]
    prefs = [
        PreferenceRule(
            pref_id=f"p-{i}",
            scope="global",
            match_pattern="*",
            rule_type="prioritize",
            instruction='"Always" \\ prioritize ' * 5,
        )
        for i in range(3)
    ]
    g1_state = packer.pack_gate1(
        signal=quoted_sig,
        matched_loops=loops,
        user_card='"User" \\ card ' * 30,
        preferences=prefs,
        now=datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc),
    )
    assert len(json.dumps(g1_state, ensure_ascii=False)) <= 400

    finding = InvestigationResult(
        signal_id="s-q",
        topic='"Topic" \\ ' * 15,
        summary='"Summary" \\ ' * 60,
        facts=["f1"],
        unconfirmed_gaps=["gap1"],
        proposed_action=ActionProposal(
            category="draft_reply",
            tool_name='"gmail_create_draft"\\' * 3,
            target='"target@example.com"\\' * 6,
            summary='"Reply" \\ ' * 30,
        ),
    )
    g2_state = packer.pack_gate2(
        finding=finding,
        delivery_ctx={
            "local_hour": 14,
            "in_quiet_hours": False,
            "sent_today": 1,
            "daily_cap": 8,
            "last_channel": '"telegram:123456"\\channel',
        },
        preferences=prefs,
    )
    assert len(json.dumps(g2_state, ensure_ascii=False)) <= 400
