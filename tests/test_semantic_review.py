import json
from datetime import timedelta

import pytest

from test_cognition import CID, NOW, NIGHT, harness, proposal, add_turn
from living_hermes.behavior import Behavior
from living_hermes.continuity import Goals, repeats
from living_hermes.investigator.agent_loop import _new_excerpt
from living_hermes.memory_bridge.sweeper import MemorySweeper
from living_hermes.models import OpenLoop


@pytest.mark.parametrize("anchor,expected", [("Passei!", "scheduled"), ("Frase inventada", "unverified")])
def test_brief_input_and_paraphrase(tmp_db, repo, anchor, expected):
    idea = proposal(topic="Matrícula universitária", reason="Consultar documentação")
    idea["anchors"] = [anchor]
    s, calls = harness(tmp_db, repo, [idea], history=False)
    add_turn(repo, CID, "Passei!", NOW-timedelta(hours=1))
    assert s.run_tick([], NOW)["reflection"] == expected
    assert "Passei!" in calls[0][0]


def test_independent_goals_and_closure(tmp_db, repo):
    def goal(topic):
        return {"topic": topic, "progress": "Em preparação", "sources":[0,1],
                "anchors":["o palco", "falar em público"]}
    answers = [{"patterns": [], "goals":[goal("Encontro de teatro"),goal("Encontro de oratória")] }]
    s, _ = harness(tmp_db, repo, answers, history=False)
    add_turn(repo, CID, "Quero falar em público", NOW-timedelta(days=3))
    add_turn(repo, CID, "Adoro o palco", NOW-timedelta(days=2))
    assert s.run_tick([], NIGHT)["reflection"] == "consolidated"
    goals = Goals(repo, s.config)
    a,b = goals.list(NOW)
    idea = proposal(topic="Evento cultural", reason="Consultar documentação")
    idea.update(anchors=["o palco"], goal_id=a["id"])
    answers.append(idea)
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    loop, = repo.list_loops()
    goals.command(["encerrar", a["id"]], CID)
    assert goals.blocked(loop, NOW)
    assert not goals.closed(b["topic"], NOW)
    assert goals.closed("Outro nome", NOW, "unknown")


def test_distinct_similar_subject(tmp_db, repo):
    old = OpenLoop(loop_id="old", topic="Seminário de Direito", origin_channel=CID, updated_at=NOW)
    repo.upsert_loop(old)
    idea = proposal(topic="Seminário de teatro", reason="Conferir local")
    idea.update(anchors=["seminário de teatro"], distinction="Evento diferente no mesmo mês")
    s, _ = harness(tmp_db, repo, [idea], history=False)
    add_turn(repo, CID, "Vou ao seminário de teatro", NOW-timedelta(days=2))
    assert s.run_tick([], NOW)["reflection"] == "scheduled"


@pytest.mark.parametrize("value,expected", [("useful","useful"), ("approve",None), (None,None)])
def test_feedback_in_existing_batch(tmp_db, repo, value, expected):
    s, _ = harness(tmp_db, repo, [], history=False)
    b = Behavior(repo, s.config)
    b.record([CID], "Nova versão", None, NOW)
    row, = b.recent(NOW)
    prompts = []
    def complete(p):
        prompts.append(p)
        return json.dumps({"schedule": [], "reaction":{"turn":0,"value":value,"id":row["id"]}})
    s.planner.complete = complete
    s.ingest_conversation(CID, "telegram", "That saved me a lot of time!", now=NOW+timedelta(minutes=2))
    s.planner.batch(NOW+timedelta(minutes=4))
    assert len(prompts) == 1 and "Nova versão" in prompts[0]
    assert b.recent(NOW+timedelta(minutes=4))[0]["reaction"] == expected


def test_explicit_feedback_wins(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    b = Behavior(repo, s.config)
    b.record([CID], "Nova versão", None, NOW)
    s.ingest_conversation(CID, "telegram", "Obrigado", now=NOW+timedelta(minutes=1))
    def complete(p):
        b.command("feedback", ["menos"], CID, NOW+timedelta(minutes=2))
        return '{"schedule":[],"reaction":{"turn":0,"id":1,"value":"useful"}}'
    s.planner.complete = complete
    s.planner.batch(NOW+timedelta(minutes=3))
    assert b.recent(NOW+timedelta(minutes=3))[0]["reaction"] == "less"


def test_review_timing_and_same_entity(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    items = [{"topic":"Festival de cinema", "entities":["Teatro Central"],
              "check_at":(NOW+timedelta(days=4)).isoformat()},
             {"topic":"Oficina de dança", "entities":["Teatro Central"], "check_at":"invalid"}]
    sweep = MemorySweeper(repo=repo, loops=s.loops, corpus_fn=lambda:"agenda",
                          llm_complete_fn=lambda _:json.dumps({"loops":items}))
    first, second = sweep.sweep(now=NOW)
    assert first.loop_id != second.loop_id
    assert first.next_check_at == NOW+timedelta(days=4)
    assert second.next_check_at == NOW+timedelta(minutes=7)


def test_novelty_requires_web_evidence():
    prior = [{"answered":"O produto caiu de 26 GB para 1,6 GB."}]
    quote = "agora exige reinstalação"
    result = {"new_excerpt":quote, "summary":"O produto caiu de 26 GB para 1,6 GB e "+quote}
    assert not _new_excerpt(result, prior, [])
    assert not _new_excerpt(result, prior, [{"tool":"memory", "output":quote}])
    assert _new_excerpt(result, prior, [{"tool":"web_search", "output":quote}])
    assert repeats(prior[0]["answered"], prior, True)
    assert not repeats(result["summary"], prior, True)


@pytest.mark.parametrize("target,channel,status,merge", [
    ("item0",CID,"open",True),
    ("new",CID,"open",False),
    ("item9",CID,"open",False),
    ("item0","another","open",False),
    ("item0",CID,"resolved",False),
])
def test_triage_chooses_existing_commitment(tmp_db, repo, target, channel, status, merge):
    from living_hermes.decision.jev_engine import JevDecisionEngine
    s, _ = harness(tmp_db, repo, [], history=False)
    sig = s.signal_bus.from_conversation_turn(CID,"telegram","They finally answered",now=NOW)
    repo.upsert_loop(OpenLoop(loop_id="prev",topic="Fornecedor",origin_source=sig.source,
                              origin_channel=channel,updated_at=NOW-timedelta(hours=1),status=status))
    def answer(state, questions):
        assert ("merge_target" in questions) == (channel == CID and status == "open")
        return {"creates_or_updates_loop": True, "loop_kind":"follow_up",
                "urgency":"defer","merge_target":{"type":"choice","choice":target}}
    s.decision_engine = JevDecisionEngine(s.config.jev)
    s.decision_engine._query = answer
    outcome = s.process_signal(sig, NOW, loops_only=True)
    assert (outcome["loop_id"] == "prev") == merge
