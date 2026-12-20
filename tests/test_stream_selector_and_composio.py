from __future__ import annotations

import json
import pytest

from living_hermes.capability_watcher.selector import StreamToolSelector
from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.probes.cli_sources import (
    discover_composio_tools,
    execute_composio_tool,
    is_composio_tool_readonly,
    parse_composio_tool_name,
)
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.storage.repositories import StorageRepository


def test_stream_selector_prefilters_noise_and_uses_llm_per_source():
    llm_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return json.dumps({"selected": ["mcp__WhatsApp__MessageList"]})

    tools = [
        ToolDescriptor(name="kanban_list_cards", toolset="kanban", description="List kanban cards"),
        ToolDescriptor(name="rea_disassemble_get", toolset="mcp-rea", description="Get binary disassembly"),
        ToolDescriptor(name="mcp__WhatsApp__ContactFindOne", toolset="mcp-WhatsApp", description="Find one contact"),
        ToolDescriptor(name="mcp__WhatsApp__LabelFindAll", toolset="mcp-WhatsApp", description="List labels"),
        ToolDescriptor(name="mcp__WhatsApp__MessageList", toolset="mcp-WhatsApp", description="List recent messages"),
        ToolDescriptor(name="mcp__WhatsApp__GroupFindAll", toolset="mcp-WhatsApp", description="List groups"),
    ]

    selector = StreamToolSelector(llm_complete_fn=fake_llm, max_per_source=2)
    picked = selector.select(tools)

    assert llm_calls == 1
    assert [t.name for t in picked] == ["mcp__WhatsApp__MessageList"]


def test_stream_selector_fallback_ranks_feeds_deterministically():
    tools = [
        ToolDescriptor(name="composio::gmail::ca_1::GMAIL_FETCH_EMAILS", toolset="composio:gmail:user@x.com", description="Fetch recent inbox emails"),
        ToolDescriptor(name="composio::gmail::ca_1::GMAIL_GET_PROFILE", toolset="composio:gmail:user@x.com", description="Get user profile"),
        ToolDescriptor(name="composio::gmail::ca_1::GMAIL_LIST_LABELS", toolset="composio:gmail:user@x.com", description="List gmail labels"),
    ]
    selector = StreamToolSelector(llm_complete_fn=None, max_per_source=1)
    picked = selector.select(tools)
    assert [t.name for t in picked] == ["composio::gmail::ca_1::GMAIL_FETCH_EMAILS"]


def test_composio_discovery_multi_account_active_only_and_readonly_filter():
    def fake_runner(argv: list[str], timeout: float = 20.0):
        if argv[1:] == ["connections", "list"]:
            return {
                "apify": [{"id": "ca_apify", "status": "ACTIVE"}],
                "gmail": [
                    {"id": "ca_1", "status": "ACTIVE", "alias": "a@gmail.com"},
                    {"id": "ca_2", "status": "EXPIRED", "alias": "old@gmail.com"},
                    {"id": "ca_3", "status": "ACTIVE", "alias": "b@gmail.com"},
                ],
            }
        if argv[1:] == ["tools", "list", "gmail"]:
            return [
                {"slug": "GMAIL_FETCH_EMAILS", "description": "Fetch emails", "tags": ["readOnlyHint"]},
                {"slug": "GMAIL_BATCH_DELETE_MESSAGES", "description": "Delete emails", "tags": ["destructiveHint"]},
                {"slug": "GMAIL_CREATE_EMAIL_DRAFT", "description": "Create draft", "tags": ["updateHint"]},
            ]
        raise AssertionError(f"Unexpected argv: {argv}")

    tools = discover_composio_tools(runner_fn=fake_runner, composio_bin="/usr/bin/composio")
    names = {t.name for t in tools}
    assert names == {
        "composio::gmail::ca_1::GMAIL_FETCH_EMAILS",
        "composio::gmail::ca_3::GMAIL_FETCH_EMAILS",
    }
    assert all(t.toolset.startswith("composio:gmail:") for t in tools)


def test_execute_composio_tool_enforces_readonly_and_uses_safe_argv(tmp_path):
    seen_argv: list[list[str]] = []
    out_file = tmp_path / "gmail_out.json"
    out_file.write_text(
        json.dumps({"successful": True, "data": {"messages": [{"messageId": "1", "subject": "Hello"}]}}),
        encoding="utf-8",
    )

    def fake_runner(argv: list[str], timeout: float = 30.0):
        seen_argv.append(argv)
        return {"successful": True, "storedInFile": True, "outputFilePath": str(out_file)}

    assert parse_composio_tool_name("composio::gmail::ca_1::GMAIL_FETCH_EMAILS") == ("gmail", "ca_1", "GMAIL_FETCH_EMAILS")
    assert is_composio_tool_readonly("GMAIL_SEND_EMAIL") is False

    res = execute_composio_tool(
        "composio::gmail::ca_1::GMAIL_FETCH_EMAILS",
        {"max_results": 10},
        runner_fn=fake_runner,
        composio_bin="/bin/composio",
    )
    assert res["data"]["messages"][0]["messageId"] == "1"
    assert seen_argv[0][:5] == ["/bin/composio", "execute", "GMAIL_FETCH_EMAILS", "--account", "ca_1"]

    with pytest.raises(PermissionError):
        execute_composio_tool(
            "composio::gmail::ca_1::GMAIL_SEND_EMAIL",
            {},
            runner_fn=fake_runner,
            composio_bin="/bin/composio",
        )


def test_stream_selector_excludes_by_thread_id_single_record_tools():
    tools = [
        ToolDescriptor(name="composio::gmail::ca_1::GMAIL_FETCH_EMAILS", toolset="composio:gmail:a", description="Fetch emails"),
        ToolDescriptor(name="composio::gmail::ca_1::GMAIL_FETCH_MESSAGE_BY_THREAD_ID", toolset="composio:gmail:a", description="Fetch by thread id"),
    ]
    picked = StreamToolSelector(None, max_per_source=2).select(tools)
    assert [t.name for t in picked] == ["composio::gmail::ca_1::GMAIL_FETCH_EMAILS"]


def test_probe_recipe_normalizes_null_field_map_and_cursor_variants():
    from living_hermes.models import ProbeRecipe

    rec = ProbeRecipe.model_validate({
        "probe_id": "gcal-1",
        "tool_name": "composio::googlecalendar::ca_1::GOOGLECALENDAR_EVENTS_LIST",
        "source_kind": "google_calendar",
        "items_path": "data.items",
        "field_map": {"id": "id", "title": "summary", "body": None, "actor": None, "timestamp": "start.dateTime", "url": None},
        "cursor_strategy": "time_window",
        "poll_interval_seconds": 300,
    })
    assert rec.source_kind == "calendar"
    assert rec.cursor_strategy == "timestamp"
    assert rec.field_map.body == ""
    assert rec.field_map.url == ""


def test_multi_account_composio_probes_reuse_sibling_recipe_with_zero_extra_llm(repo: StorageRepository):
    llm_calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return json.dumps({
            "probe_id": "gmail-fetch-emails",
            "tool_name": "composio::gmail::ca_acc1::GMAIL_FETCH_EMAILS",
            "source_kind": "email",
            "args_template": {},
            "items_path": "messages",
            "field_map": {"id": "id", "title": "subject", "body": "text"},
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=lambda n, a: {"messages": []})
    r1 = compiler.compile_for_tool(ToolDescriptor(name="composio::gmail::ca_acc1::GMAIL_FETCH_EMAILS", toolset="composio:gmail:a", description="Fetch", parameters={"type": "object"}))
    r2 = compiler.compile_for_tool(ToolDescriptor(name="composio::gmail::ca_acc2::GMAIL_FETCH_EMAILS", toolset="composio:gmail:b", description="Fetch", parameters={"type": "object"}))
    assert r1 is not None and r2 is not None
    assert r1.probe_id != r2.probe_id
    assert llm_calls == 1  # second account reused validated sibling recipe with 0 LLM calls!
    assert len(repo.list_probes()) == 2


def test_probe_compiler_retries_once_on_schema_validation_error(repo: StorageRepository):
    calls = 0

    def flaky_llm(prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            # Missing required title in field_map -> triggers automatic retry
            return json.dumps({
                "probe_id": "p-retry",
                "tool_name": "gmail_list_messages",
                "source_kind": "email",
                "items_path": "messages",
                "field_map": {"id": "id", "title": ""},
            })
        assert "Invalid JSON/schema" in prompt
        return json.dumps({
            "probe_id": "p-retry",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "items_path": "messages",
            "field_map": {"id": "id", "title": "subject", "body": "snippet"},
        })

    compiler = ProbeCompiler(repo=repo, llm_complete_fn=flaky_llm, tool_invoker_fn=lambda n, a: {"messages": []})
    rec = compiler.compile_for_tool(ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List", parameters={"type": "object"}))
    assert rec is not None
    assert calls == 2
    assert rec.recipe.field_map.title == "subject"


def test_probe_compiler_refines_from_live_json_sample_on_first_mismatch(repo: StorageRepository):
    calls = 0

    def fake_llm(prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            # First guess has wrong items_path
            return json.dumps({
                "probe_id": "probe-gmail-1",
                "tool_name": "composio::gmail::ca_1::GMAIL_FETCH_EMAILS",
                "source_kind": "email",
                "args_template": {"max_results": 5},
                "items_path": "messages",
                "field_map": {"id": "id", "title": "subject"},
                "cursor_strategy": "timestamp",
                "poll_interval_seconds": 300,
            })
        assert "Actual JSON sample returned by the tool" in prompt
        assert "messageId" in prompt
        return json.dumps({
            "probe_id": "probe-gmail-1",
            "tool_name": "composio::gmail::ca_1::GMAIL_FETCH_EMAILS",
            "source_kind": "email",
            "args_template": {"max_results": 5},
            "items_path": "data.messages",
            "field_map": {"id": "messageId", "title": "subject", "body": "messageText"},
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    def fake_tool(name: str, args: dict):
        return {
            "data": {
                "messages": [
                    {"messageId": "m-99", "subject": "Aviso Hostinger", "messageText": "Renovação 02/01"}
                ]
            }
        }

    tool = ToolDescriptor(
        name="composio::gmail::ca_1::GMAIL_FETCH_EMAILS",
        toolset="composio:gmail:a@gmail.com",
        description="Fetch emails",
        parameters={"type": "object"},
    )
    compiler = ProbeCompiler(repo=repo, llm_complete_fn=fake_llm, tool_invoker_fn=fake_tool)
    rec = compiler.compile_for_tool(tool)
    assert rec is not None
    assert calls == 2
    assert rec.recipe.items_path == "data.messages"
    assert rec.recipe.field_map.id == "messageId"


def test_stream_selector_excludes_mobile_device_and_camelcase_session_id():
    tools = [
        ToolDescriptor(name="mobile_calendar_events", toolset="mobile_device", description="Read phone calendar events"),
        ToolDescriptor(name="mobile_reminders_list", toolset="mobile_device", description="Read phone reminders"),
        ToolDescriptor(
            name="mcp__WhatsApp__SessionGetChats",
            toolset="mcp-WhatsApp",
            description="List recent chats",
            parameters={"type": "object", "required": ["sessionId"]},
        ),
        ToolDescriptor(
            name="mcp__WhatsApp__MessageList",
            toolset="mcp-WhatsApp",
            description="List persisted messages",
            parameters={"type": "object", "required": ["sessionId"]},
        ),
    ]
    assert StreamToolSelector(None, max_per_source=2).select(tools) == []


def test_dry_run_inspect_rejects_error_payload_even_with_empty_list(repo: StorageRepository):
    from living_hermes.models import ProbeFieldMap, ProbeRecipe

    recipe = ProbeRecipe(
        probe_id="bad-mobile",
        tool_name="mobile_reminders_list",
        source_kind="tasks",
        items_path="current_access.devices",
        field_map=ProbeFieldMap(id="id", title="title"),
    )
    compiler = ProbeCompiler(
        repo=repo,
        llm_complete_fn=lambda _: "{}",
        tool_invoker_fn=lambda n, a: {"error": "No device paired", "current_access": {"devices": []}},
    )
    ok, _ = compiler._dry_run_inspect(recipe)
    assert ok is False
