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
