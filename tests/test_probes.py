# tests/test_probes.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import pytest

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeFieldMap, ProbeRecipe, ProbeRecord
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.entities import extract_entities
from living_hermes.probes.runner import ProbeRunner
from living_hermes.probes.schema import UnsafeProbeError, validate_probe_recipe
from living_hermes.storage.repositories import StorageRepository


def test_deterministic_entity_extractor_catches_dates_money_and_domains():
    text = "Seu domínio hjsolucoes.cloud vence em 02/01. Renovação R$ 136,08 vs US$ 20,20 na Cloudflare. Cinema 16/12 às 18h30."
    entities = extract_entities(text)
    assert "hjsolucoes.cloud" in entities
    assert "02/01" in entities
    assert "16/12" in entities
    assert any("136,08" in e for e in entities)
    assert any("20,20" in e for e in entities)


def test_validate_probe_rejects_disallowed_or_write_tools():
    recipe = ProbeRecipe(
        probe_id="bad",
        tool_name="gmail_delete_all",
        source_kind="email",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    with pytest.raises(UnsafeProbeError):
        validate_probe_recipe(recipe, allowed_tools={"gmail_list_messages"})


def test_compiler_compiles_validates_dry_run_and_runner_polls_zero_llm(repo: StorageRepository):
    llm_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return json.dumps({
            "probe_id": "probe-gmail",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {"after": "{{cursor}}", "limit": 20},
            "items_path": "messages",
            "field_map": {
                "id": "id",
                "title": "subject",
                "body": "snippet",
                "actor": "from",
                "timestamp": "date",
            },
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    mailbox = [
        {"id": "m1", "subject": "Ingresso Cinema 16/12", "snippet": "Sessão 18h30 em São José de Ribamar", "from": "ingresso@cine.com", "date": "2026-12-06T10:00:00Z"}
    ]

    def fake_tool(tool_name: str, args: dict):
        assert tool_name == "gmail_list_messages"
        return {"messages": list(mailbox)}

    tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=fake_tool)
    record = compiler.compile_for_tool(tool)
    assert record is not None
    assert record.status == "active"
    assert llm_calls == 1

    # Poll 1: picks up m1 with ZERO LLM calls
    runner = ProbeRunner(repo=repo, tool_invoker_fn=fake_tool, compiler=compiler)
    t0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    signals1 = runner.run_due_probes(now=t0)
    assert len(signals1) == 1
    assert signals1[0].title == "Ingresso Cinema 16/12"
    assert "16/12" in signals1[0].entities
    assert llm_calls == 1

    # Poll 2 after interval with same mailbox: deduped -> 0 signals, 0 LLM calls
    signals2 = runner.run_due_probes(now=t0 + timedelta(seconds=301))
    assert signals2 == []
    assert llm_calls == 1


def test_auth_error_pauses_immediately_without_auto_heal(repo: StorageRepository):
    heal_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal heal_calls
        heal_calls += 1
        return "{}"

    def failing_auth_tool(tool_name: str, args: dict):
        raise RuntimeError("HTTP 401 Unauthorized: token expired")

    recipe = ProbeRecipe(
        probe_id="p-auth",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    repo.upsert_probe(ProbeRecord(probe_id="p-auth", tool_name="gmail_list_messages", source_kind="email", recipe=recipe))

    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=failing_auth_tool)
    runner = ProbeRunner(repo=repo, tool_invoker_fn=failing_auth_tool, compiler=compiler)
    signals = runner.run_due_probes(now=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc))

    probe = repo.get_probe("p-auth")
    assert probe.status == "paused_auth_error"
    assert heal_calls == 0
    assert len(signals) == 1
    assert "auth" in signals[0].metadata.get("alert_type", "")


def test_schema_drift_triggers_single_shot_auto_heal_after_3_failures(repo: StorageRepository):
    healed = False

    def fake_llm(prompt: str) -> str:
        nonlocal healed
        healed = True
        return json.dumps({
            "probe_id": "p-drift",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {},
            "items_path": "data.items",
            "field_map": {"id": "uid", "title": "header"},
            "cursor_strategy": "id_set",
            "poll_interval_seconds": 60,
        })

    def drifted_tool(tool_name: str, args: dict):
        return {"data": {"items": [{"uid": "x1", "header": "New schema item"}]}}

    old_recipe = ProbeRecipe(
        probe_id="p-drift",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
        poll_interval_seconds=60,
    )
    repo.upsert_probe(ProbeRecord(probe_id="p-drift", tool_name="gmail_list_messages", source_kind="email", recipe=old_recipe))

    tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=drifted_tool)
    runner = ProbeRunner(repo=repo, tool_invoker_fn=drifted_tool, compiler=compiler)

    t = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    for step in range(3):
        runner.run_due_probes(now=t + timedelta(minutes=step * 20), tools_by_name={"gmail_list_messages": tool})

    assert healed is True
    updated = repo.get_probe("p-drift")
    assert updated.status == "active"
    assert updated.recipe.items_path == "data.items"


def test_heal_probe_does_not_create_orphan_row_when_llm_changes_probe_id(repo: StorageRepository):
    def fake_llm(prompt: str) -> str:
        return json.dumps({
            "probe_id": "llm-invented-new-id",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {},
            "items_path": "data.items",
            "field_map": {"id": "uid", "title": "header"},
            "cursor_strategy": "id_set",
            "poll_interval_seconds": 60,
        })

    def drifted_tool(tool_name: str, args: dict):
        return {"data": {"items": [{"uid": "x1", "header": "New schema item"}]}}

    old_recipe = ProbeRecipe(
        probe_id="p-original",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
        poll_interval_seconds=60,
    )
    probe = ProbeRecord(
        probe_id="p-original",
        tool_name="gmail_list_messages",
        source_kind="email",
        recipe=old_recipe,
        last_error="Expected list at items_path='messages'",
    )
    repo.upsert_probe(probe)

    tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=drifted_tool)

    assert compiler.heal_probe(probe, tool) is True
    probes = repo.list_probes()
    assert len(probes) == 1
    assert probes[0].probe_id == "p-original"
    assert probes[0].recipe.probe_id == "p-original"
    assert probes[0].recipe.items_path == "data.items"


def test_non_auth_error_with_author_or_4012_does_not_pause_as_auth_error(repo: StorageRepository):
    def failing_schema_tool(tool_name: str, args: dict):
        raise ValueError("Missing field 'author' in item 4012")

    recipe = ProbeRecipe(
        probe_id="p-non-auth",
        tool_name="gmail_list_messages",
        source_kind="email",
        items_path="messages",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    repo.upsert_probe(ProbeRecord(probe_id="p-non-auth", tool_name="gmail_list_messages", source_kind="email", recipe=recipe))

    runner = ProbeRunner(repo=repo, tool_invoker_fn=failing_schema_tool)
    signals = runner.run_due_probes(now=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc))

    probe = repo.get_probe("p-non-auth")
    assert probe.status == "active"
    assert probe.consecutive_failures == 1
    assert signals == []


def test_clean_body_text_strips_html_and_styles():
    from living_hermes.probes.runner import _clean_body_text

    raw = "<html><style>.x{color:red}</style><body><p>A xGrow encerra em <b>18/12</b> &amp; apaga tudo.</p></body></html>"
    cleaned = _clean_body_text(raw)
    assert "<style>" not in cleaned
    assert "<b>" not in cleaned
    assert "A xGrow encerra em 18/12 & apaga tudo." == cleaned
