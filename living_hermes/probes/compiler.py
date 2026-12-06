# living_hermes/probes/compiler.py
from __future__ import annotations

import json
import re
from typing import Any, Callable

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeRecipe, ProbeRecord, utc_now
from living_hermes.probes.schema import extract_by_path, validate_probe_recipe
from living_hermes.storage.repositories import StorageRepository

LLMCompleteFn = Callable[[str], str]
ToolInvokerFn = Callable[[str, dict[str, Any]], Any]


def _extract_json_block(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    payload = fence.group(1) if fence else raw
    return json.loads(payload)


def _render_args(template: dict[str, Any], cursor: str | None) -> dict[str, Any]:
    now_iso = utc_now().isoformat()
    rendered: dict[str, Any] = {}
    for k, v in template.items():
        if isinstance(v, str):
            val = (
                v.replace("{{cursor}}", cursor or "")
                .replace("{{since_iso}}", cursor or now_iso)
                .replace("{{now_iso}}", now_iso)
            )
            if val == "" and k in {"after", "since", "cursor", "page_token"}:
                continue
            rendered[k] = val
        else:
            rendered[k] = v
    return rendered


class ProbeCompiler:
    def __init__(
        self,
        repo: StorageRepository,
        llm_complete_fn: LLMCompleteFn,
        tool_invoker_fn: ToolInvokerFn,
    ) -> None:
        self.repo = repo
        self.llm_complete_fn = llm_complete_fn
        self.tool_invoker_fn = tool_invoker_fn

    def _build_prompt(self, tool: ToolDescriptor, last_error: str | None = None) -> str:
        err_note = f"\nPrevious recipe failed with: {last_error}\nFix items_path/field_map." if last_error else ""
        return (
            "Compile a declarative JSON ProbeRecipe for this read-only Hermes tool.\n"
            f"Tool name: {tool.name}\n"
            f"Toolset: {tool.toolset}\n"
            f"Description: {tool.description}\n"
            f"Parameters schema: {json.dumps(tool.parameters)}\n"
            f"{err_note}\n"
            "Return ONLY valid JSON matching fields: probe_id, tool_name, source_kind, "
            "args_template, items_path, field_map{id,title,body,actor,timestamp,url}, "
            "cursor_strategy, poll_interval_seconds."
        )

    def _dry_run_validate(self, recipe: ProbeRecipe) -> bool:
        raw = self.tool_invoker_fn(recipe.tool_name, _render_args(recipe.args_template, None))
        items = extract_by_path(raw, recipe.items_path)
        if not isinstance(items, list):
            return False
        if not items:
            return True
        sample = items[0]
        if not isinstance(sample, dict):
            return False
        return extract_by_path(sample, recipe.field_map.id) is not None and extract_by_path(sample, recipe.field_map.title) is not None

    def compile_for_tool(
        self,
        tool: ToolDescriptor,
        last_error: str | None = None,
        persist: bool = True,
        probe_id_override: str | None = None,
    ) -> ProbeRecord | None:
        raw_response = self.llm_complete_fn(self._build_prompt(tool, last_error=last_error))
        data = _extract_json_block(raw_response)
        recipe = ProbeRecipe.model_validate(data)
        if probe_id_override is not None:
            recipe.probe_id = probe_id_override
        validate_probe_recipe(recipe, allowed_tools={tool.name})
        if not self._dry_run_validate(recipe):
            return None
        record = ProbeRecord(
            probe_id=recipe.probe_id,
            tool_name=recipe.tool_name,
            source_kind=recipe.source_kind,
            recipe=recipe,
            status="active",
            updated_at=utc_now(),
        )
        if persist:
            self.repo.upsert_probe(record)
        return record

    def heal_probe(self, probe: ProbeRecord, tool: ToolDescriptor) -> bool:
        if probe.heal_attempts >= 2:
            probe.status = "disabled_error"
            self.repo.upsert_probe(probe)
            return False
        probe.status = "healing"
        probe.heal_attempts += 1
        self.repo.upsert_probe(probe)
        try:
            recompiled = self.compile_for_tool(
                tool,
                last_error=probe.last_error,
                persist=False,
                probe_id_override=probe.probe_id,
            )
        except Exception as exc:
            probe.last_error = str(exc)
            probe.status = "disabled_error" if probe.heal_attempts >= 2 else "active"
            self.repo.upsert_probe(probe)
            return False
        if recompiled is None:
            probe.status = "disabled_error" if probe.heal_attempts >= 2 else "active"
            self.repo.upsert_probe(probe)
            return False
        recompiled.probe_id = probe.probe_id
        recompiled.recipe.probe_id = probe.probe_id
        recompiled.cursor_value = probe.cursor_value
        recompiled.consecutive_failures = 0
        recompiled.heal_attempts = probe.heal_attempts
        recompiled.last_error = None
        recompiled.status = "active"
        self.repo.upsert_probe(recompiled)
        return True
