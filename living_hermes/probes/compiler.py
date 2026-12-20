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

    def _build_prompt(
        self,
        tool: ToolDescriptor,
        last_error: str | None = None,
        sample_output: str | None = None,
    ) -> str:
        err_note = f"\nPrevious recipe failed with: {last_error}\nFix items_path/field_map." if last_error else ""
        sample_note = (
            f"\nActual JSON sample returned by the tool (use exact key paths from this sample!):\n{sample_output[:1200]}"
            if sample_output
            else ""
        )
        return (
            "Compile a declarative JSON ProbeRecipe for this read-only Hermes tool.\n"
            f"Tool name: {tool.name}\n"
            f"Toolset: {tool.toolset}\n"
            f"Description: {tool.description}\n"
            f"Parameters schema: {json.dumps(tool.parameters, ensure_ascii=False)}\n"
            f"{err_note}{sample_note}\n"
            "Return ONLY valid JSON matching fields:\n"
            "- probe_id (short unique slug string)\n"
            "- tool_name (exact Tool name above)\n"
            "- source_kind (one of: email, calendar, repo, tasks, feed, custom)\n"
            "- args_template (JSON object with small page size like 10-20; omit optional filters unless needed)\n"
            "- items_path (dot-separated path to the list of items, e.g. 'data.messages' or 'data.items')\n"
            "- field_map: {id, title, body, actor, timestamp, url} (all strings; use \"\" never null for unused fields; ALWAYS map 'body' to messageText/preview.body/snippet/description, 'actor' to sender/from/organizer, and 'url' to display_url/htmlLink when present!)\n"
            "- cursor_strategy (EXACTLY one string: 'timestamp', 'opaque_token', or 'id_set')\n"
            "- cursor_response_path (string, e.g. 'data.nextPageToken' or \"\")\n"
            "- poll_interval_seconds (integer between 60 and 86400, e.g. 300)."
        )

    def _dry_run_inspect(self, recipe: ProbeRecipe) -> tuple[bool, Any]:
        raw = self.tool_invoker_fn(recipe.tool_name, _render_args(recipe.args_template, None))
        if isinstance(raw, dict) and raw.get("error"):
            return False, raw
        items = extract_by_path(raw, recipe.items_path)
        if not isinstance(items, list):
            return False, raw
        if not items:
            return True, raw
        sample = items[0]
        if not isinstance(sample, dict):
            return False, raw
        ok = (
            extract_by_path(sample, recipe.field_map.id) is not None
            and extract_by_path(sample, recipe.field_map.title) is not None
        )
        if ok and recipe.source_kind == "email" and not recipe.field_map.body:
            if any(k in sample for k in ("messageText", "snippet", "preview", "body", "text")):
                ok = False
        return ok, raw

    def _dry_run_validate(self, recipe: ProbeRecipe) -> bool:
        ok, _ = self._dry_run_inspect(recipe)
        return ok

    def _apply_probe_id(self, recipe: ProbeRecipe, tool_name: str, probe_id_override: str | None) -> None:
        if probe_id_override is not None:
            recipe.probe_id = probe_id_override
        elif tool_name.startswith("composio::"):
            parts = tool_name.split("::")
            if len(parts) == 4:
                acc_suffix = re.sub(r"[^a-zA-Z0-9]+", "", parts[2]).lower()[:10]
                if acc_suffix and not recipe.probe_id.lower().endswith(acc_suffix):
                    recipe.probe_id = f"{recipe.probe_id}-{acc_suffix}"

    def _try_reuse_sibling_recipe(
        self,
        tool: ToolDescriptor,
        probe_id_override: str | None,
    ) -> ProbeRecipe | None:
        """If another active Composio account already compiled this exact toolkit+slug, reuse & dry-run it (0 LLM)."""
        if not tool.name.startswith("composio::"):
            return None
        parts = tool.name.split("::")
        if len(parts) != 4:
            return None
        _, toolkit, _, slug = parts
        for existing in self.repo.list_probes(status="active"):
            eparts = existing.tool_name.split("::")
            if len(eparts) == 4 and eparts[0] == "composio" and eparts[1] == toolkit and eparts[3] == slug:
                base_id = existing.recipe.probe_id
                # Strip previous account suffix if present before appending new account suffix
                prev_suffix = re.sub(r"[^a-zA-Z0-9]+", "", eparts[2]).lower()[:10]
                if prev_suffix and base_id.lower().endswith(f"-{prev_suffix}"):
                    base_id = base_id[: -(len(prev_suffix) + 1)]
                cloned = existing.recipe.model_copy(deep=True)
                cloned.probe_id = base_id
                cloned.tool_name = tool.name
                self._apply_probe_id(cloned, tool.name, probe_id_override)
                validate_probe_recipe(cloned, allowed_tools={tool.name})
                ok, _ = self._dry_run_inspect(cloned)
                if ok:
                    return cloned
        return None

    def _parse_and_validate_llm_recipe(
        self,
        tool: ToolDescriptor,
        prompt: str,
        probe_id_override: str | None,
    ) -> ProbeRecipe:
        raw_response = self.llm_complete_fn(prompt)
        try:
            data = _extract_json_block(raw_response)
            recipe = ProbeRecipe.model_validate(data)
            self._apply_probe_id(recipe, tool.name, probe_id_override)
            validate_probe_recipe(recipe, allowed_tools={tool.name})
            return recipe
        except Exception as first_err:
            # One automatic retry passing the exact validation error back to the LLM
            retry_prompt = self._build_prompt(tool, last_error=f"Invalid JSON/schema: {first_err}")
            retry_raw = self.llm_complete_fn(retry_prompt)
            retry_data = _extract_json_block(retry_raw)
            recipe = ProbeRecipe.model_validate(retry_data)
            self._apply_probe_id(recipe, tool.name, probe_id_override)
            validate_probe_recipe(recipe, allowed_tools={tool.name})
            return recipe

    def compile_for_tool(
        self,
        tool: ToolDescriptor,
        last_error: str | None = None,
        persist: bool = True,
        probe_id_override: str | None = None,
    ) -> ProbeRecord | None:
        if last_error is None:
            reused = self._try_reuse_sibling_recipe(tool, probe_id_override)
            if reused is not None:
                record = ProbeRecord(
                    probe_id=reused.probe_id,
                    tool_name=reused.tool_name,
                    source_kind=reused.source_kind,
                    recipe=reused,
                    status="active",
                    updated_at=utc_now(),
                )
                if persist:
                    self.repo.upsert_probe(record)
                return record

        effective_tool = tool
        if not tool.parameters and tool.name.startswith("composio::"):
            from living_hermes.probes.cli_sources import get_composio_tool_schema

            schema = get_composio_tool_schema(tool.name)
            if schema:
                effective_tool = ToolDescriptor(
                    name=tool.name,
                    toolset=tool.toolset,
                    description=tool.description,
                    parameters=schema,
                )

        recipe = self._parse_and_validate_llm_recipe(
            effective_tool,
            self._build_prompt(effective_tool, last_error=last_error),
            probe_id_override,
        )

        ok, live_raw = self._dry_run_inspect(recipe)
        if not ok and live_raw is not None:
            # One-shot refinement using the real JSON shape returned by the live tool
            sample_str = json.dumps(live_raw, ensure_ascii=False, default=str)[:1200]
            retry_prompt = self._build_prompt(
                effective_tool,
                last_error=f"items_path='{recipe.items_path}' or field_map did not match live response.",
                sample_output=sample_str,
            )
            recipe = self._parse_and_validate_llm_recipe(effective_tool, retry_prompt, probe_id_override)
            ok, _ = self._dry_run_inspect(recipe)

        if not ok:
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
