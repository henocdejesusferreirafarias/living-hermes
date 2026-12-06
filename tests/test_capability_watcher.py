from __future__ import annotations

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.models import ProbeFieldMap, ProbeRecipe, ProbeRecord
from living_hermes.storage.repositories import StorageRepository


def _make_probe(tool_name: str, status: str = "active") -> ProbeRecord:
    recipe = ProbeRecipe(
        probe_id=f"probe-{tool_name}",
        tool_name=tool_name,
        source_kind="email",
        field_map=ProbeFieldMap(id="id", title="subject"),
    )
    return ProbeRecord(
        probe_id=recipe.probe_id,
        tool_name=tool_name,
        source_kind="email",
        recipe=recipe,
        status=status,  # type: ignore[arg-type]
    )


def test_detects_new_read_tools_and_excludes_write_tools(repo: StorageRepository):
    watcher = CapabilityWatcher(repo, LivingHermesConfig())
    tools = [
        ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails", parameters={}),
        ToolDescriptor(name="gmail_send_message", toolset="gmail", description="Send an email", parameters={}),
        ToolDescriptor(name="calendar_get_events", toolset="gcal", description="Get calendar events", parameters={}),
        ToolDescriptor(name="shell_exec", toolset="terminal", description="Run shell command", parameters={}),
    ]

    diff = watcher.scan(tools)
    assert diff.changed is True
    added_names = {t.name for t in diff.added_read_candidates}
    assert added_names == {"gmail_list_messages", "calendar_get_events"}

    # Second identical scan produces no diff (0 work)
    diff2 = watcher.scan(tools)
    assert diff2.changed is False
    assert diff2.added_read_candidates == []


def test_dynamic_mcp_addition_removal_and_return(repo: StorageRepository):
    watcher = CapabilityWatcher(repo, LivingHermesConfig())
    gmail = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List emails", parameters={})
    notion = ToolDescriptor(name="notion_search_pages", toolset="notion", description="Search pages", parameters={})

    watcher.scan([gmail])
    repo.upsert_probe(_make_probe("gmail_list_messages"))

    # Add Notion MCP later
    diff_add = watcher.scan([gmail, notion])
    assert diff_add.changed is True
    assert [t.name for t in diff_add.added_read_candidates] == ["notion_search_pages"]

    # Remove Gmail MCP -> probe paused gracefully
    diff_remove = watcher.scan([notion])
    assert diff_remove.changed is True
    assert diff_remove.removed_tools == ["gmail_list_messages"]
    assert diff_remove.paused_probes == ["probe-gmail_list_messages"]
    assert repo.get_probe("probe-gmail_list_messages").status == "paused_missing_tool"

    # Gmail returns -> probe resumes automatically
    diff_return = watcher.scan([gmail, notion])
    assert diff_return.resumed_probes == ["probe-gmail_list_messages"]
    assert repo.get_probe("probe-gmail_list_messages").status == "active"
