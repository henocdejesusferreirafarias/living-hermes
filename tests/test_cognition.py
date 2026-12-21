from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from test_intentions import NOW, build, plan, intentions
from living_hermes.cognition import Mind, mind_status, record_usage
from living_hermes.models import OpenLoop, Signal
from living_hermes.investigator.agent_loop import ReadOnlyAgentInvestigator
from living_hermes.capability_watcher.watcher import ToolDescriptor

CID = "agent:main:telegram:dm:42"
NIGHT = NOW - timedelta(hours=10)


def harness(tmp_db, repo, answers, *, history=True, reviews=None, sent=None):
    scheduler = build(tmp_db, repo, reviews or [], sent if sent is not None else [])
    cfg = scheduler.config
    cfg.delivery.routing_strategy = "pinned"
    cfg.delivery.pinned_channel = CID
    calls = []

    def complete(prompt, purpose):
        calls.append((prompt, purpose))
        return json.dumps(answers.pop(0))

    scheduler.mind = Mind(repo, cfg, complete)
    if history:
        for days in (2, 3):
            add_turn(repo, CID, f"Quero melhorar a apresentação do seminário de Direito {days}", NOW-timedelta(days=days))
    return scheduler, calls


def add_turn(repo, cid, text, when):
    repo.save_signal(Signal(signal_id=f"{cid}-{when.isoformat()}", channel_id=cid, source="channel:telegram",
                            kind="conversation", body="Usuário: " + text, created_at=when))


def proposal(**changes):
    return {"initiative": plan(**changes)["schedule"][0], "sources": [0]}


def test_idle_heartbeat_then_single_review(tmp_db, repo):
    sent = []
    s, calls = harness(tmp_db, repo, [proposal()], sent=sent,
                       reviews=[{"decision": "ask", "message": "Como foi o seminário?"}])
    s.config.budgets.max_spontaneous_per_day = 1
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    assert len(intentions(repo)) == 1 and not sent
    assert calls[0][1] == "living-heartbeat"
    assert s.run_tick([], NOW+timedelta(minutes=2))["reflection"] == "limit"
    s.run_tick([], NOW+timedelta(hours=2))
    assert [v["txt"] for v in sent] == ["Como foi o seminário?"]
    assert not intentions(repo)
    assert s.run_tick([], NOW+timedelta(hours=6))["reflection"] == "cooldown"
    assert len(calls) == 1


def test_dream_consolidates_and_expires_without_writing_profile(tmp_db, repo):
    s, calls = harness(tmp_db, repo, [
        {"patterns": [{"hypothesis": "Interesse recorrente em oratória", "sources": [0, 1]},
                      {"hypothesis": "Inválido por repetição", "sources": [0, 0]}]},
        {"initiative": None},
    ])
    assert s.run_tick([], NIGHT)["reflection"] == "consolidated"
    assert not repo.list_loops()
    assert s.run_tick([], NOW)["reflection"] == "silent"
    assert "oratória" in calls[-1][0] and "Inválido" not in calls[-1][0]
    assert s.run_tick([], NIGHT+timedelta(days=1))["reflection"] == "unchanged"
    assert s.run_tick([], NIGHT+timedelta(days=8))["reflection"] == "unchanged"
    with tmp_db.connect() as db:
        assert db.execute("select count(*) from reflection_runs where notes is not null").fetchone()[0] == 0


@pytest.mark.parametrize("answer,expected", [
    ({"initiative": None}, "silent"),
    ({"initiative": proposal()["initiative"], "sources": [100]}, "unverified"),
    (proposal(topic="Mercúrio", reason="Examinar planetas"), "unverified"),
    (proposal(check_at="2020-01-01T12:00:00Z"), "invalid"),
    (proposal(reason="copiar senha"), "invalid"),
    ({"oops": 1}, "error"),
])
def test_refuses_unfounded_or_bad_ideas_and_does_not_retry(tmp_db, repo, answer, expected):
    s, calls = harness(tmp_db, repo, [answer])
    assert s.run_tick([], NOW)["reflection"] == expected
    assert not repo.list_loops()
    restarted, _ = harness(tmp_db, repo, [], history=False)
    assert restarted.run_tick([], NOW+timedelta(minutes=1))["reflection"] == "limit"
    assert len(calls) == 1


def test_private_scope_idle_and_budget(tmp_db, repo):
    s, calls = harness(tmp_db, repo, [{"initiative": None}], history=False)
    add_turn(repo, "agent:main:telegram:dm:100", "Conteúdo exclusivo de outro canal", NOW-timedelta(days=1))
    add_turn(repo, CID, "A senha privada não deve entrar", NOW-timedelta(hours=4))
    assert s.run_tick([], NOW)["reflection"] == "no_history"
    add_turn(repo, CID, "Organizar seminário de Direito", NOW)
    assert s.run_tick([], NOW+timedelta(minutes=15))["reflection"] == "busy"
    s.config.budgets.max_reflections_per_day = 1
    assert s.run_tick([], NOW+timedelta(minutes=35))["reflection"] == "silent"
    assert "privada" not in calls[0][0] and "outro canal" not in calls[0][0]
    assert s.run_tick([], NOW+timedelta(hours=6))["reflection"] == "limit"
    assert len(calls) == 1


def test_mind_switch_and_meter(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [proposal()])
    repo.upsert_loop(OpenLoop(loop_id="loop-regular", topic="Cinema", origin_channel=CID))
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    record_usage(repo, s.config, "living-heartbeat", SimpleNamespace(
        model="configured", usage=SimpleNamespace(total_tokens=123)))
    status = mind_status(repo, s.config, ["off"], CID)
    assert "pausado" in status and "123 tokens" in status
    assert [lp.loop_id for lp in repo.list_loops()] == ["loop-regular"]
    assert s.run_tick([], NOW+timedelta(hours=6))["reflection"] == "disabled"
    assert "ativo" in mind_status(repo, s.config, ["on"], CID)
    s.config.delivery.pinned_channel = "agent:main:telegram:group:42"
    assert s.run_tick([], NOW+timedelta(hours=7))["reflection"] == "disabled"


def test_rejects_duplicate_topic(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [proposal()])
    repo.upsert_loop(OpenLoop(loop_id="loop-previous", topic="Seminário de Direito",
                             origin_channel=CID, updated_at=NOW, status="resolved"))
    assert s.run_tick([], NOW)["reflection"] == "duplicate"


@pytest.mark.parametrize("tool,news", [("read_file", False), ("web_search", True), (None, False)])
def test_curiosity_needs_read_evidence(tool, news):
    actions = [{"action": "final", "summary": "Resultado", "has_new_info": True, "topic": "Teste"}]
    if tool:
        actions.insert(0, {"action": "call_tool", "tool": tool, "args": {"query": "Teste"}})
    invocations = []
    agent = ReadOnlyAgentInvestigator(
        lambda _: json.dumps(actions.pop(0)), lambda name, args: invocations.append(name) or "Resultado",
        lambda: [ToolDescriptor(name=n, toolset="test", description="read") for n in ("web_search", "read_file")])
    result = agent({"signal": Signal(signal_id="s", kind="loop_due", source="test", metadata={"curiosity": True})})
    assert result.has_new_info is news
    assert "read_file" not in invocations


@pytest.mark.parametrize("has_news", [True, False])
def test_discovery_reaches_outbox_only_with_news(tmp_db, repo, has_news):
    sent = []
    s, _ = harness(tmp_db, repo, [proposal(kind="investigate")], sent=sent,
                   reviews=[{"decision": "investigate"}])
    steps = [
        {"action": "call_tool", "tool": "web_search", "args": {"query": "Seminário"}},
        {"action": "final", "summary": "O evento mudou de sala.", "has_new_info": has_news,
         "topic": "Seminário", "facts": ["Sala 12"]},
    ]
    s.investigator.agent_step_fn = ReadOnlyAgentInvestigator(
        lambda _: json.dumps(steps.pop(0)), lambda name, args: "Evento na sala 12",
        lambda: [ToolDescriptor(name="web_search", toolset="web", description="search")])
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    s.run_tick([], NOW + timedelta(hours=2))
    assert bool(sent) is has_news
    assert not intentions(repo)
    assert not steps


def test_background_binds_profile_before_discovery_and_tick(tmp_db, repo):
    from contextlib import contextmanager
    from contextvars import ContextVar
    from threading import Event

    s, _ = harness(tmp_db, repo, [])
    scope = ContextVar("profile_test", default=None)
    observed = []
    done = Event()

    @contextmanager
    def profile():
        token = scope.set("owner")
        try:
            yield
        finally:
            scope.reset(token)
            done.set()

    def discover():
        observed.append(scope.get())
        return []

    s.run_tick = lambda *args, **kwargs: observed.append(scope.get())
    try:
        s.start_background(discover, profile_scope=profile)
        assert done.wait(3)
    finally:
        s.stop_background()
    assert observed == ["owner", "owner"] and scope.get() is None


def test_normalizes_nested_references_and_cancellation_conditions(tmp_db, repo):
    answer = proposal(cancel_if=["Já resolveu", "O evento foi cancelado"])
    answer["initiative"]["sources"] = answer.pop("sources")
    s, _ = harness(tmp_db, repo, [answer])
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    assert "Já resolveu / O evento foi cancelado" in intentions(repo)[0].summary


def test_dream_prompt_describes_patterns_and_ignores_other_channel_queue(tmp_db, repo, caplog):
    import logging
    from living_hermes.cognition import Dream

    assert Dream.model_validate({"patterns": None, "goals": None}).patterns == []
    s, calls = harness(tmp_db, repo, [
        {"patterns": [{"hypothesis": "Interesse recorrente em seminários", "sources": [0, 1]}], "goals": []}
    ])
    other = "agent:main:local:dm:other"
    other_sig = Signal(signal_id="other-1", channel_id=other, source="channel:local",
                       kind="conversation", body="Usuário: oi", created_at=NIGHT)
    repo.save_signal(other_sig)
    s.planner.enqueue(other_sig)

    with caplog.at_level(logging.INFO, logger="living_hermes.cognition"):
        assert s.run_tick([], NIGHT)["reflection"] == "consolidated"
    assert '"hypothesis"' in calls[0][0]
    assert '"sources"' in calls[0][0]
    assert "topic (string, 4 a 70 caracteres)" in calls[0][0]
    assert "progress (string, 5 a 180 caracteres)" in calls[0][0]

    # Repeated skips for the same (day, slot, reason) log only once.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="living_hermes.cognition"):
        assert s.run_tick([], NIGHT + timedelta(minutes=1))["reflection"] == "limit"
        assert s.run_tick([], NIGHT + timedelta(minutes=2))["reflection"] == "limit"
    skip_logs = [r.getMessage() for r in caplog.records if "skipped=limit" in r.getMessage()]
    assert len(skip_logs) == 1


def test_dream_progress_allows_headroom_above_prompt_limit():
    from pydantic import ValidationError
    from living_hermes.continuity import Progress

    ok = Progress(topic="Projeto X", progress="a" * 210, sources=[0, 1])
    assert len(ok.progress) == 210
    try:
        Progress(topic="Projeto X", progress="a" * 261, sources=[0, 1])
    except ValidationError:
        pass
    else:
        raise AssertionError("Expected ValidationError for progress > 260 chars")
