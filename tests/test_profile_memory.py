import sqlite3
from types import SimpleNamespace
from living_hermes.memory_bridge.sources import ProfileMemory, PROFILE

CFG = {"memory": {"provider": "holographic"}}


def test_profile_and_search(tmp_path):
    folder = tmp_path / "memories"
    folder.mkdir()
    (folder / "USER.md").write_text("nome Alice")
    (folder / "MEMORY.md").write_text("irrelevant\n" * 700 + "projetos atlas")
    ctx = SimpleNamespace(dispatch_tool=lambda name, args: '{"results":[{"content":"atlas deadline"}]}')
    source = ProfileMemory(tmp_path, ctx, CFG)
    for query in (PROFILE, "atlas"):
        result = source.query(query)
        assert "atlas deadline" in result and "projetos atlas" in result
        assert "results" not in result
    assert "nome Alice" in source.query(PROFILE)
    assert "atlas deadline" in source.corpus()


def test_fallback_and_scope(tmp_path):
    with sqlite3.connect(tmp_path / "memory_store.db") as db:
        db.execute("create table facts(content,trust_score,updated_at,fact_id)")
        db.executemany("insert into facts values(?,?,1,1)", [("atlas deadline", .8), ("atlas ignored", .1), ("other", .7)])
    ctx = SimpleNamespace(dispatch_tool=lambda *a: '{"error":"unavailable"}')
    source = ProfileMemory(tmp_path, ctx, CFG)
    assert source.query("atlas") == "Facts atlas deadline"
    assert "other" in source.corpus() and "ignored" not in source.corpus()
    for cfg in ({}, dict(CFG, plugins={"hermes-memory-store": {"scope": "chat"}})):
        isolated = ProfileMemory(tmp_path, ctx, cfg)
        assert not isolated.corpus() and not isolated.query("atlas")


def test_budgets_reach_prompts(tmp_path, repo):
    from living_hermes.memory_bridge.bridge import MemoryBridge
    from living_hermes.decision.context_packer import ContextPacker
    from living_hermes.investigator.agent_loop import ReadOnlyAgentInvestigator
    from living_hermes.models import Signal
    from datetime import datetime, timezone
    folder = tmp_path / "memories"
    folder.mkdir()
    for name in ("USER.md", "MEMORY.md"):
        (folder / name).write_text("atlas projetos " * 500)
    ctx = SimpleNamespace(dispatch_tool=lambda *_: {"results": [{"content": "marcador " * 900}]})
    source = ProfileMemory(tmp_path, ctx, CFG)
    bridge = MemoryBridge(repo, source.query, bounded_reader_fn=source.query)
    signal = Signal(signal_id="s", kind="loop_due", source="test")
    card = bridge.get_user_card()
    state = ContextPacker().pack_gate1(signal=signal, user_card=card, preferences=[],
                                       matched_loops=[], now=datetime.now(timezone.utc))
    memory = bridge.query_context("atlas")
    reflection = bridge.query_context("atlas", limit=2400)
    for value, cap in [(memory, 6000), (reflection, 2400), (state["user_card"], 900)]:
        assert cap - 10 <= len(value) <= cap
        assert all(label in value for label in ("USER.md", "MEMORY.md", "marcador"))
    prompts = []
    agent = ReadOnlyAgentInvestigator(lambda p: prompts.append(p) or '{"action":"final","summary":"Fim"}',
                                      lambda *_: None, lambda: [])
    agent({"signal": signal, "memory_context": memory})
    assert "marcador" in prompts[0]
