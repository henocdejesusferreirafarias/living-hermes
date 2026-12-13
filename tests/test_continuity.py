from datetime import timedelta

from test_cognition import CID, NOW, NIGHT, harness, proposal, add_turn, intentions
from living_hermes.continuity import Goals, repeats, Progress
from living_hermes.cognition import _safe
from living_hermes.models import InvestigationResult


def goal(**kw):
    return dict({"topic": "Seminário", "progress": "Preparando roteiro para o seminário",
                 "sources": [0, 1]}, **kw)


def test_long_term_progress(tmp_db, repo):
    answers = [{"patterns": [], "goals": [goal()]}]
    s, calls = harness(tmp_db, repo, answers)
    goals = Goals(repo, s.config)
    assert s.run_tick([], NIGHT)["reflection"] == "consolidated"
    first, = goals.list(NOW)
    add_turn(repo, CID, "Terminei o roteiro do seminário", NOW)
    answers.append({"patterns": [], "goals": [goal(id=first["id"], sources=[0],
                                                  progress="Roteiro do seminário pronto")]})
    assert s.run_tick([], NIGHT+timedelta(days=1))["reflection"] == "consolidated"
    later = NOW+timedelta(days=35)
    updated, = goals.list(later)
    assert updated["previous"] == first["progress"]
    answers.append(proposal(check_at=(later+timedelta(hours=1)).isoformat(),
                            expires_at=(later+timedelta(days=1)).isoformat()))
    assert s.run_tick([], later)["reflection"] == "scheduled"
    assert updated["progress"] in calls[-1][0]
    assert goals.command(["encerrar", first["id"]], "other").startswith("Use")
    assert goals.command(["encerrar", first["id"]], CID) == "Objetivo encerrado."
    s.run_tick([], later+timedelta(hours=1))
    assert not intentions(repo) and not goals.list(later)
    assert not goals.list(NOW+timedelta(days=91), True)


def test_unsupported_goals(tmp_db, repo):
    s, _ = harness(tmp_db, repo, [])
    goals = Goals(repo, s.config)
    for args in [dict(sources=[0]), dict(sources=[0, 8]), dict(topic="Automóveis"),
                 dict(progress="senha privada")]:
        goals.update([Progress(**goal(**args))], s.mind._episodes(CID, NOW), NOW, _safe)
    assert not goals.list(NOW)


def test_repeat_rejected_before_gateway(tmp_db, repo):
    sent, prompts = [], []
    s, calls = harness(tmp_db, repo, [proposal(topic="Longshot", reason="Checar Longshot",
                       kind="investigate")], history=False, sent=sent)
    old = "Longshot 4.0 reduziu a pasta de 26 GB para 1,6 GB."
    add_turn(repo, CID, "Como está o Longshot do Zelda no PC?\nHermes: "+old, NOW-timedelta(days=4))
    s.planner.complete = lambda p: prompts.append(p) or '{"decision":"investigate"}'
    def investigate(signal, *args, **kwargs):
        assert signal.metadata["prior_exchange"][0]["answered"] == old
        return InvestigationResult(signal_id=signal.signal_id, topic="Longshot", summary=old,
                                   has_new_info=True, steps_taken=2)
    s.investigator.investigate = investigate
    assert s.run_tick([], NOW)["reflection"] == "scheduled"
    assert old in calls[0][0]
    s.run_tick([], NOW+timedelta(hours=2))
    assert old in prompts[0] and not sent and not intentions(repo)
    assert repeats("Henoc, esse aviso confirma o que já vimos.", [])
    assert repeats("Longshot 4.0 reduziu a pasta de 26 GB para 1,6 GB.",
                   [{"answered": "No Longshot 4.0 a instalação caiu de 26 GB para 1,6 GB."}])
    assert not repeats("Longshot 4.1 corrigiu o problema no controle.", [{"answered": old}])
