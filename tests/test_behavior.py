from datetime import timedelta
import json
import pytest

from test_cognition import harness, proposal, CID, NOW, ToolDescriptor, Signal, ReadOnlyAgentInvestigator
from living_hermes.behavior import Behavior
from living_hermes.models import OpenLoop


@pytest.fixture
def behavior(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    return Behavior(repo, s.config)


def test_isolation_and_preferences(behavior):
    b = behavior
    for i in range(3):
        when = NOW - timedelta(days=3-i)
        b.record([CID], "Direito constitucional", None, when)
        b.observe("other", "isso foi útil", when)
        assert not b.recent(when)[0]["reaction"]
        b.observe(CID, "quero mais detalhes", when)
    assert b.profile(NOW)["detail"] == "detalhado"
    assert b.profile(NOW)["timing"]
    b.command("perfil", ["curto"], CID, NOW)
    assert b.profile(NOW)["detail"] == "curto"
    b.command("perfil", ["reset"], "other", NOW)
    assert b.recent(NOW)
    b.command("perfil", ["reset"], CID, NOW)
    assert not b.recent(NOW)
    b.command("perfil", ["off"], CID, NOW)
    b.record([CID], "Tema", None, NOW)
    assert not b.recent(NOW)


def test_silence_and_return(behavior):
    b = behavior
    for days in (4, 3, 2):
        assert b.profile(NOW)["limit"] == 2
        b.record([CID], "Direito constitucional", OpenLoop(loop_id="loop-mind-a", topic="Direito constitucional"), NOW-timedelta(days=days))
    assert b.profile(NOW)["limit"] == 1
    b.record([CID], "Direito constitucional", None, NOW)
    b.observe(CID, "Vamos revisar direito constitucional", NOW)
    assert b.profile(NOW)["limit"] == 2
    assert not b.profile(NOW)["liked"]
    b.command("feedback", ["menos"], CID, NOW)
    assert b.profile(NOW)["less"] == ["Direito constitucional"]


def test_spacing(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    b = Behavior(repo, s.config)
    for i in range(2):
        when = NOW + timedelta(hours=4*i)
        loop = OpenLoop(loop_id=f"loop-mind-{i}", origin_source="initiative", origin_channel=CID,
                        topic=f"Assunto {i}")
        repo.upsert_loop(loop)
        assert b.delivery_delay(when) == 0
        assert s.outbox.submit(str(i), loop.topic, "Novidade", when, loop=loop) == [CID]
        assert b.delivery_delay(when) >= 14400
    assert b.delivery_delay(when+timedelta(hours=4)) > 0
    assert len(b.recent(when)) == 2


@pytest.mark.parametrize("reads", [1, 4])
def test_investigation_depth(reads):
    actions = [{"action":"call_tool", "tool":"web_search", "args":{"query":f"fonte {i}"}}
               for i in range(reads)]
    actions.append({"action":"final", "summary":"Resultado", "has_new_info":True, "topic":"Teste"})
    calls = []
    agent = ReadOnlyAgentInvestigator(
        lambda _: json.dumps(actions.pop(0)), lambda name, args: calls.append(name) or "Resultado",
        lambda: [ToolDescriptor(name="web_search", toolset="web", description="search")])
    result = agent({"signal": Signal(signal_id="s", kind="loop_due", source="test", metadata={"curiosity": True}),
                    "max_steps": 6})
    assert result.has_new_info and len(calls) == reads and not actions


def test_discouraged(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [proposal()])
    b = Behavior(repo, s.config)
    b.record([CID], "Seminário", None, NOW)
    b.command("feedback", ["menos"], CID, NOW)
    assert s.run_tick([], NOW)["reflection"] == "discouraged"


def test_two_windows(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [proposal(check_at="2026-12-14T23:00:00Z"),
                                  proposal(topic="Direito constitucional", check_at="2026-12-14T22:00:00Z")])
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    assert s.run_tick([], NOW+timedelta(hours=6))["reflection"] == "scheduled"
