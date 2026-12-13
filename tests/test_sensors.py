from datetime import timedelta
import json

import pytest

from test_cognition import harness, NOW, CID, ToolDescriptor
from living_hermes.continuity import Goals
from living_hermes.models import ProbeRecord, ProbeRecipe, Signal
from living_hermes.probes.runner import ProbeRunner
from living_hermes.probes.sensors import compile_due, interval, report
from living_hermes.probes import goals


def recipe(name="calendar_list"):
    return ProbeRecipe(probe_id=name, tool_name=name, source_kind="calendar",
                       field_map={"id": "id", "title": "subject"}, items_path="events",
                       cursor_strategy="id_set", poll_interval_seconds=60)


def setup(repo, callback):
    rec = recipe()
    repo.upsert_probe(ProbeRecord(probe_id=rec.probe_id, tool_name=rec.tool_name,
                                  source_kind="calendar", recipe=rec))
    return ProbeRunner(repo, callback)


def test_revisions_and_reversions(repo):
    event = {"id": "x", "subject": "Reunião", "start": "10h"}
    runner = setup(repo, lambda *_: {"events": [event]})
    results = []
    for i, hour in enumerate(["10h","10h","11h","10h","10h"]):
        event.update(start=hour, irrelevant=i)
        results.extend(runner.run_due_probes(NOW+timedelta(minutes=i)))
    event.clear()
    event.update(id="x", status="cancelled")
    results.extend(runner.run_due_probes(NOW+timedelta(minutes=5)))
    assert len(set(s.signal_id for s in results)) == len(results) == 4
    assert results[1].metadata["change"] == "updated" and "11h" in results[1].body
    assert results[-1].metadata["cancelled"]


def test_upgrade_does_not_replay_old_events(repo):
    runner = setup(repo, lambda *_: {"events": [{"id": "x", "subject": "Old"}]})
    runner.run_due_probes(NOW)
    with repo.db.connect() as db:
        db.execute("DELETE FROM sensor_versions")
    assert not runner.run_due_probes(NOW+timedelta(minutes=1))


def test_limits_and_recovery(repo):
    answer = {"error": "HTTP 403 Quota exceeded"}
    runner = setup(repo, lambda *_: answer)
    assert not runner.run_due_probes(NOW)
    assert repo.get_probe("calendar_list").last_error == "rate_limited"
    answer["error"] = "401 Unauthorized"
    assert len(runner.run_due_probes(NOW+timedelta(minutes=11))) == 1
    assert not runner.run_due_probes(NOW+timedelta(minutes=72))
    answer.clear()
    answer["events"] = []
    runner.run_due_probes(NOW+timedelta(minutes=133))
    assert repo.get_probe("calendar_list").status == "active"


def test_queue_across_restart_and_schema(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [])
    s.max_compiles_per_tick = 1
    tools = [ToolDescriptor(name="calendar_list_"+str(i), toolset="test", description="list")
             for i in range(2)]
    def compile_recipe(tool, **kwargs):
        rec = recipe(tool.name)
        return ProbeRecord(probe_id=rec.probe_id, tool_name=tool.name, source_kind="calendar", recipe=rec)
    s.compiler.compile_for_tool = lambda *a, **kw: None
    assert compile_due(s, tools, NOW, False)[2]
    s, _ = harness(tmp_db, repo, [], history=False)
    s.compiler.compile_for_tool = compile_recipe
    assert compile_due(s, tools, NOW, False)[1] == ["calendar_list_1"]
    assert compile_due(s, tools, NOW+timedelta(minutes=6), False)[1] == ["calendar_list_0"]
    tools[0].parameters["new"] = True
    assert compile_due(s, tools, NOW+timedelta(minutes=7), False)[1] == ["calendar_list_0"]
    assert len(repo.list_probes()) == 2


def test_frequency_and_visibility(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [])
    assert interval(300, NOW, s.config, 0, False) == 300
    assert interval(300, NOW, s.config, 24, False) == 600
    assert interval(300, NOW+timedelta(hours=12), s.config, 0, False) == 1200
    assert interval(300, NOW, s.config, 0, True) == 150
    setup(repo, lambda *_: {"events":[]}).run_due_probes(NOW)
    assert "Consultas 1" in report(repo, s.config, CID, NOW)
    assert "calendar_list" not in report(repo, s.config, "other", NOW)


@pytest.mark.parametrize("url", ["https://uema.br.evil.org", "http://uema.br", "https://evil.org@uema.br/",
                                 "https://uema.br:8443", "https://uema.br/?token=value"])
def test_domain_boundary(url):
    assert not goals.public_url(url, "uema.br")


def test_public_watch(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    s.config.goal_domains = {"uema":"uema.br"}
    text = "Estou esperando abrir aquele edital de intercâmbio da UEMA"
    sig = Signal(signal_id="conv-test", channel_id=CID, kind="conversation", source="test",
                 body="Usuário: "+text, created_at=NOW)
    repo.save_signal(sig)
    goals.register(repo, s.config, CID, [{"source":"uema","keywords":["edital"],"turn":0}],
                   [(sig.signal_id, text, NOW.timestamp())], NOW)
    goal, = Goals(repo, s.config).list(NOW)
    searches = []
    def search(name, args):
        searches.append(args["query"])
        return {"data":{"web":[{"url":"https://www.uema.br/editais/", "title":"Edital"}]}}
    s.probe_runner.tool_invoker_fn = search
    html = '<a href="/old">Edital anterior</a>'
    def run(hour):
        goals.tick(s, NOW+timedelta(hours=hour), {"web_search":True}, lambda url: html)
    run(0)
    run(5)
    assert not repo.list_loops()
    html += '<a href="/new">Edital de intercâmbio</a>'
    run(9)
    loop, = repo.list_loops()
    assert json.loads(loop.summary)["new_link"] == "https://www.uema.br/new"
    assert goals.permitted(repo, s.config, loop, NOW)
    assert len(searches) == 1 and "esperando" not in searches[0]
    Goals(repo, s.config).command(["encerrar", goal["id"]], CID)
    run(16)
    assert not goals.permitted(repo, s.config, loop, NOW)
    with repo.db.connect() as db:
        assert not db.execute("SELECT * FROM goal_monitors").fetchall()


def test_source_settings_and_revocation(tmp_db, repo):
    from living_hermes.probes.sensors import configure_sources
    s, _ = harness(tmp_db, repo, [], history=False)
    cfg = s.config
    configure_sources(repo, cfg, CID, ["add", "uema", "uema.br"])
    assert not cfg.goal_domains
    configure_sources(repo, cfg, "cli", ["add", "uema", "uema.br"])
    assert repo.get_runtime_setting("goal_domains") == {"uema": "uema.br"}
    configure_sources(repo, cfg, "cli", ["remove", "uema"])
    assert not cfg.goal_domains


@pytest.mark.parametrize("match", [True, False])
def test_only_send_verified_goal_link(tmp_db, repo, match):
    from test_cognition import ReadOnlyAgentInvestigator
    sent = []
    s, _ = harness(tmp_db, repo, [], history=False, reviews=[{"decision":"investigate"}], sent=sent)
    s.config.goal_domains = {"uema":"uema.br"}
    text = "Estou aguardando o edital da UEMA"
    sig = Signal(signal_id="conv-example", channel_id=CID, kind="conversation", source="test",
                 body="Usuário: "+text, created_at=NOW-timedelta(hours=2))
    repo.save_signal(sig)
    goals.register(repo, s.config, CID, [{"source":"uema","keywords":["edital"],"turn":0}],
                   [(sig.signal_id, text, NOW.timestamp())], NOW)
    root = "https://www.uema.br/"
    s.probe_runner.tool_invoker_fn = lambda *_: {"results":[{"url":root, "title":"Edital"}]}
    html = '<a href="/old">Edital anterior</a>'
    goals.tick(s, NOW, {"web_search": True}, lambda _: html)
    html += '<a href="/new">Edital novo</a>'
    when = NOW+timedelta(hours=4)
    goals.tick(s, when, {"web_search": True}, lambda _: html)
    loop, = repo.list_loops()
    actions = [{"action":"call_tool","tool":"web_search","args":{"query":"site:uema.br edital"}},
               {"action":"final","summary":"Saiu o edital da UEMA.","topic":"UEMA","has_new_info":True}]
    s.investigator.agent_step_fn = ReadOnlyAgentInvestigator(
        lambda _: json.dumps(actions.pop(0)), lambda *_: {"url": root+("new" if match else "new-unrelated")},
        lambda: [ToolDescriptor(name="web_search", toolset="web", description="search")])
    s.planner.review(loop, when, s)
    assert bool(sent) == match
    if match:
        assert root+"new" in sent[0]["txt"]


def test_search_fallback(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    s.config.goal_domains = {"uema": "uema.br"}
    text = "Estou esperando o edital da UEMA"
    sig = Signal(signal_id="c", channel_id=CID, kind="conversation", source="test")
    goals.register(repo, s.config, CID, [{"source":"uema","keywords":["edital"],"turn":0}],
                   [(sig.signal_id, text, NOW.timestamp())], NOW)
    results = [{"url":"https://www.uema.br/edital-1", "title":"Edital anterior"},
               {"url":"https://uema.br.other.com/edital", "title":"Edital falso"}]
    s.probe_runner.tool_invoker_fn = lambda *_: {"results":results}
    def offline(_):
        raise TimeoutError()
    goals.tick(s, NOW, {"web_search":True}, offline)
    assert not repo.list_loops()
    assert "search" in report(repo, s.config, CID, NOW)
    results.insert(0, {"url":"https://www.uema.br/edital-2", "title":"Edital novo"})
    goals.tick(s, NOW+timedelta(hours=8), {"web_search":True}, offline)
    loop, = repo.list_loops()
    assert "edital-2" in loop.summary and "other.com" not in loop.summary

@pytest.mark.parametrize("alias,word,statement", [
    ("studio","release","Let me know when Studio announces its next release"),
    ("atlas","ingressos","Adoraria saber quando o Atlas liberar os ingressos"),
    ("delta","livraison","Je voudrais suivre la livraison de Delta"),
])
def test_generic_planning(tmp_db, repo, alias, word, statement):
    s, _ = harness(tmp_db, repo, [], history=False, reviews=[{"schedule": [], "watches":[
        {"turn":0,"source":alias,"keywords":[word]}]}])
    s.config.goal_domains = {alias:"example.org"}
    s.ingest_conversation(CID, "telegram", statement, now=NOW)
    s.planner.batch(NOW+timedelta(minutes=2))
    with repo.db.connect() as db:
        row = db.execute("SELECT alias,keywords FROM goal_monitors").fetchone()
    assert row["alias"] == alias and json.loads(row["keywords"]) == [word]


def test_invalid_plans(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [], history=False)
    s.config.goal_domains = {"studio":"example.org"}
    for text in ["Studio novidades", "release", "Studio release senha"]:
        goals.register(repo, s.config, CID, [{"source":"studio","keywords":["release"],"turn":0}],
                       [("c", text, NOW.timestamp())], NOW)
    assert not Goals(repo, s.config).list(NOW)
