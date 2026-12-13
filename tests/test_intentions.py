from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import pytest
from test_hardening_regressions import _build_scheduler

from living_hermes.commands import LivingCommands
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.fallback_engine import FallbackDecisionEngine
from living_hermes.loops.intentions import Planner
from living_hermes.models import InvestigationResult, OpenLoop, PendingApproval

NOW = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)
CID = "telegram:1"


def build(tmp_db, repo, responses, sent, mode="live", investigator=None):
    cfg = LivingHermesConfig(mode=mode)
    scheduler = _build_scheduler(tmp_db, repo, cfg, FallbackDecisionEngine(),
                                 investigator or (lambda _: pytest.fail("unexpected investigation")), sent=sent)
    scheduler.planner = Planner(repo, cfg, lambda _: json.dumps(responses.pop(0)))
    return scheduler


def plan(**kw):
    return {"schedule": [dict({"topic": "Seminário", "reason": "Perguntar como foi",
                               "cancel_if": "Já falou do resultado", "kind": "social",
                               "check_at": "2026-12-14T14:00:00-03:00",
                               "expires_at": "2026-12-16T17:00:00Z"}, **kw)]}


def seed(tmp_db, repo, responses, sent, **kw):
    s = build(tmp_db, repo, responses, sent, **kw)
    s.ingest_conversation(CID, "telegram", "Hoje apresento o seminário às 13h", now=NOW)
    s.run_tick([], now=NOW + timedelta(minutes=2))
    return s


def intentions(repo):
    return [lp for lp in repo.list_loops() if lp.origin_source == "initiative"]


def test_restart_and_social_once(tmp_db, repo):
    sent = []
    seed(tmp_db, repo, [plan()], sent)
    assert intentions(repo)[0].next_check_at == NOW + timedelta(hours=2)
    s = build(tmp_db, repo, [{"decision": "ask", "message": "Como foi o seminário?"}], sent)
    s.run_tick([], now=NOW + timedelta(hours=1))
    assert not sent
    s.run_tick([], now=NOW + timedelta(hours=2))
    s.run_tick([], now=NOW + timedelta(hours=3))
    assert [x["txt"] for x in sent] == ["Como foi o seminário?"]
    assert not intentions(repo)


@pytest.mark.parametrize("value", ["2026-12-14T14:00:00", "2026-12-12T14:00:00Z",
                                   "2026-12-17T10:00:00Z", "bad"])
def test_invalid_time(tmp_db, repo, value):
    seed(tmp_db, repo, [plan(check_at=value)], [])
    assert not intentions(repo)


def test_cancel_by_later_turn_before_delivery(tmp_db, repo):
    sent, responses = [], [plan()]
    s = seed(tmp_db, repo, responses, sent)
    responses.append({"cancel": [intentions(repo)[0].loop_id], "schedule": []})
    s.ingest_conversation(CID, "telegram", "Já apresentei, deu certo!", now=NOW + timedelta(minutes=115))
    s.run_tick([], now=NOW + timedelta(hours=2))
    assert not intentions(repo) and not sent


def test_replan_then_wait(tmp_db, repo):
    responses = [plan()]
    s = seed(tmp_db, repo, responses, [])
    key = intentions(repo)[0].loop_id
    responses.extend([plan(replaces=key, check_at="2026-12-14T18:00:00Z"),
                      {"decision": "wait", "check_at": "2026-12-14T20:00:00Z"}])
    s.ingest_conversation(CID, "telegram", "Mudou o horário", now=NOW + timedelta(minutes=5))
    s.run_tick([], now=NOW + timedelta(minutes=10))
    assert repo.get_loop(key).next_check_at.hour == 18
    s.run_tick([], now=NOW + timedelta(hours=3))
    assert repo.get_loop(key).next_check_at.hour == 20


def test_shadow_quiet_and_expiry(tmp_db, repo):
    sent, responses = [], [plan(), {"decision": "ask", "message": "Como foi?"}]
    s = seed(tmp_db, repo, responses, sent, mode="shadow")
    s.run_tick([], now=NOW + timedelta(hours=12))
    assert len(responses) == 1 and intentions(repo)
    s.run_tick([], now=NOW + timedelta(hours=23))
    assert not sent and not intentions(repo) and not responses


def test_research_requires_news(tmp_db, repo):
    def check(payload):
        return InvestigationResult(signal_id=payload["signal"].signal_id, topic="Seminário",
                                   summary="Sem alterações", has_new_info=False)
    sent = []
    s = seed(tmp_db, repo, [plan(kind="investigate"), {"decision": "investigate"}], sent,
             investigator=check)
    s.run_tick([], now=NOW + timedelta(hours=2))
    assert not sent and intentions(repo)[0].check_count == 1
    s.run_tick([], now=NOW + timedelta(days=3))
    assert not intentions(repo)


def test_reply_scope_and_negations(tmp_db, repo):
    s = build(tmp_db, repo, [], [])
    for key in ("loop-a", "loop-b"):
        repo.upsert_loop(OpenLoop(loop_id=key, topic=key, origin_channel=CID))
    for phrase in ("ainda não está resolvido", "não, já fiz?", "já resolvi", "silencia"):
        s.feedback.handle_user_message(CID, "telegram", phrase)
    assert len(repo.list_loops()) == 2 and not repo.list_preferences()
    s.feedback.handle_user_message(CID, "telegram", "já resolvi loop-a")
    assert [lp.loop_id for lp in repo.list_loops()] == ["loop-b"]


def test_approve_once_across_commands_and_chat(tmp_db, repo):
    s = build(tmp_db, repo, [], [])
    calls = []
    s.executor.tool_invoker_fn = lambda *args: calls.append(args)
    cmd = LivingCommands(s.config, repo, s.loops, s.executor)
    for key in ("apr-1", "apr-2"):
        repo.save_approval(PendingApproval(approval_id=key, channel_id=CID, summary="teste",
                                           jev_confidence=.9, category="draft_reply", tool_name="draft"))
    for phrase in ("não pode fazer isso", "não pode fazer apr-1", "pode fazer", "pode fazer apr-1?"):
        s.feedback.handle_user_message(CID, "telegram", phrase)
    cmd.handle_slash("approve apr-1", "telegram:2")
    assert not calls
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(cmd.handle_slash, "approve apr-1", CID)
        b = pool.submit(s.feedback.handle_user_message, CID, "telegram", "pode fazer apr-1")
        a.result()
        b.result()
    assert len(calls) == 1 and repo.get_approval("apr-2").status == "pending"
