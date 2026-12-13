from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from living_hermes.config import LivingHermesConfig
from living_hermes.storage.repositories import StorageRepository


WRITE_VERBS = {
    "send", "delete", "remove", "drop", "create", "update", "patch", "post",
    "put", "write", "exec", "execute", "run", "kill", "modify", "edit", "archive",
    "trash", "approve", "merge", "push", "publish", "submit", "pay", "transfer",
}
READ_VERBS = {
    "list", "get", "search", "fetch", "read", "query", "find", "check",
    "watch", "poll", "recent", "inbox", "events", "issues", "notifications", "status",
}
OWN_TOOL_PREFIX = "living_"


@dataclass(frozen=True)
class ToolDescriptor:
    name: str
    toolset: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass
class CapabilityDiff:
    changed: bool
    fingerprint: str
    added_read_candidates: list[ToolDescriptor] = field(default_factory=list)
    removed_tools: list[str] = field(default_factory=list)
    paused_probes: list[str] = field(default_factory=list)
    resumed_probes: list[str] = field(default_factory=list)


def _tokenize_name(name: str) -> set[str]:
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", expanded)
    return {tok.lower() for tok in re.split(r"[^a-zA-Z0-9]+", expanded) if tok}


class CapabilityWatcher:
    def __init__(self, repo: StorageRepository, config: LivingHermesConfig) -> None:
        self.repo = repo
        self.config = config

    def compute_fingerprint(self, tools: list[ToolDescriptor]) -> tuple[str, dict[str, str]]:
        canonical: dict[str, str] = {}
        for t in sorted(tools, key=lambda x: x.name):
            param_hash = hashlib.sha256(
                json.dumps(t.parameters, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:16]
            canonical[t.name] = f"{t.toolset}:{param_hash}"
        digest = hashlib.sha256(
            json.dumps(canonical, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return digest, canonical

    def is_read_candidate(self, tool: ToolDescriptor) -> bool:
        if tool.name.startswith(OWN_TOOL_PREFIX):
            return False
        if tool.name in self.config.whitelisted_probe_tools:
            return True
        tokens = _tokenize_name(tool.name)
        if tokens & WRITE_VERBS:
            return False
        if tokens & READ_VERBS:
            return True
        desc_tokens = _tokenize_name(tool.description)
        if desc_tokens & WRITE_VERBS:
            return False
        return bool(desc_tokens & READ_VERBS)

    def scan(self, tools: list[ToolDescriptor], force: bool = False, before_save=None) -> CapabilityDiff:
        fingerprint, current_map = self.compute_fingerprint(tools)
        previous = self.repo.get_latest_capability_snapshot()
        tool_by_name = {t.name: t for t in tools}

        if not force and previous is not None and previous["fingerprint_sha256"] == fingerprint:
            return CapabilityDiff(changed=False, fingerprint=fingerprint)

        prev_names = set(previous["tools"].keys()) if (previous and not force) else set()
        curr_names = set(current_map.keys())
        added_names = sorted(curr_names - prev_names)
        removed_names = sorted((set(previous["tools"].keys()) if previous else set()) - curr_names)

        # Pause probes whose tools vanished; resume probes whose tools returned
        paused_probes: list[str] = []
        resumed_probes: list[str] = []
        existing_probes = self.repo.list_probes()
        existing_probe_tools = {p.tool_name for p in existing_probes}

        now = datetime.now(timezone.utc)
        for probe in existing_probes:
            # Generic user-registered CLI probes (cli::*) are not in Hermes's MCP tool registry
            if probe.tool_name.startswith("cli::"):
                continue
            if probe.tool_name not in curr_names and probe.status == "active":
                probe.status = "paused_missing_tool"
                probe.updated_at = now
                self.repo.upsert_probe(probe)
                paused_probes.append(probe.probe_id)
            elif probe.tool_name in curr_names and probe.status == "paused_missing_tool":
                probe.status = "active"
                probe.updated_at = now
                self.repo.upsert_probe(probe)
                resumed_probes.append(probe.probe_id)

        added_candidates = [
            tool_by_name[name]
            for name in added_names
            if name not in existing_probe_tools and self.is_read_candidate(tool_by_name[name])
        ]

        if before_save:
            old = previous["tools"] if previous else {}
            changed = {name for name in curr_names if name in old and old[name] != current_map[name]}
            changed.update(p.tool_name for p in existing_probes if p.probe_id in resumed_probes)
            before_save(added_candidates, changed, removed_names)
        self.repo.save_capability_snapshot(fingerprint, current_map)
        return CapabilityDiff(
            changed=True,
            fingerprint=fingerprint,
            added_read_candidates=added_candidates,
            removed_tools=removed_names,
            paused_probes=paused_probes,
            resumed_probes=resumed_probes,
        )
