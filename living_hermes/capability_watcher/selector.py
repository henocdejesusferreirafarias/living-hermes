from __future__ import annotations

import json
import re
from typing import Callable

from living_hermes.capability_watcher.watcher import ToolDescriptor, _tokenize_name

LLMCompleteFn = Callable[[str], str]

# Built-in / UI / engineering utility toolsets that are NOT proactive personal data feeds
EXCLUDED_TOOLSETS = {
    "kanban",
    "desktop_ui",
    "whiteboard",
    "a2a",
    "file",
    "terminal",
    "web",
    "browser",
    "browser-cdp",
    "browser-use",
    "clarify",
    "computer_use",
    "cronjob",
    "delegation",
    "project",
    "code_execution",
    "image_gen",
    "video_gen",
    "video",
    "vision",
    "tts",
    "skills",
    "security",
    "foreman",
    "hermes_next_steps",
    "living_hermes",
    "memory",
    "session_search",
    "onboarding",
    "catalog",
    "connections",
    "todo",
    "x_search",
    "mcp-rea",
    "hj-whatsapp-media",
    "mobile_device",
}

# Single-item lookup / metadata patterns that are poor candidates for chronological feeds
_NON_FEED_PATTERNS = (
    "find_one",
    "get_by_id",
    "profile_picture",
    "check_number",
    "resolve_phone",
    "invite_code",
    "reactions",
    "attachment",
    "download",
    "automation_rule",
    "label_find",
    "label_list",
    "labels_list",
    "list_labels",
    "get_label",
    "contact_find",
    "contacts_list",
    "list_contacts",
    "get_profile",
    "get_settings",
    "list_drafts",
    "get_draft",
    "list_filters",
    "list_send_as",
    "list_calendars",
    "get_calendar",
    "list_colors",
    "freebusy",
    "acl",
    "watch",
    "schema",
    "info",
    "version",
    "health",
    "ping",
)

# High-value chronological feed/stream cues used for fallback ranking
_FEED_BOOST_TOKENS = {
    "message": 4,
    "messages": 5,
    "email": 5,
    "emails": 6,
    "mail": 4,
    "inbox": 5,
    "thread": 3,
    "threads": 4,
    "event": 4,
    "events": 6,
    "calendar": 3,
    "notification": 5,
    "notifications": 6,
    "issue": 4,
    "issues": 5,
    "pull": 3,
    "pulls": 4,
    "invoice": 4,
    "invoices": 5,
    "nota": 4,
    "notas": 5,
    "nfse": 4,
    "fetch": 3,
    "list": 3,
    "recent": 4,
    "search": 2,
    "history": 2,
}


def is_excluded_toolset(toolset: str) -> bool:
    base = (toolset or "").split(":")[0].strip()
    if base in EXCLUDED_TOOLSETS:
        return True
    if base.startswith("browser-"):
        return True
    return False


def is_single_item_or_metadata_tool(tool: ToolDescriptor) -> bool:
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", tool.name).lower()
    snake = re.sub(r"[^a-z0-9]+", "_", snake)
    if any(pat in snake for pat in _NON_FEED_PATTERNS):
        return True
    # Single-record fetchers typically end in _one, _by_id, or _by_<entity>_id
    if snake.endswith("_one") or snake.endswith("_by_id") or re.search(r"_by_[a-z_]*id\b", snake):
        return True
    required = tool.parameters.get("required", []) if isinstance(tool.parameters, dict) else []
    if isinstance(required, list):
        req_snake = {
            re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(r)).lower()
            for r in required
        }
        if req_snake & {
            "message_id", "event_id", "thread_id", "contact_id", "chat_id",
            "session_id", "id", "item_id",
        }:
            return True
    return False


def _fallback_rank(candidates: list[ToolDescriptor], max_per_source: int) -> list[ToolDescriptor]:
    scored: list[tuple[int, str, ToolDescriptor]] = []
    for tool in candidates:
        tokens = _tokenize_name(tool.name) | _tokenize_name(tool.description)
        score = sum(_FEED_BOOST_TOKENS.get(tok, 0) for tok in tokens)
        if score > 0:
            scored.append((score, tool.name, tool))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[:max_per_source]]


class StreamToolSelector:
    """Two-stage hybrid selector: deterministic pre-filter + 1-shot LLM pick per source."""

    def __init__(
        self,
        llm_complete_fn: LLMCompleteFn | None = None,
        max_per_source: int = 2,
    ) -> None:
        self.llm_complete_fn = llm_complete_fn
        self.max_per_source = max_per_source

    def prefilter(
        self,
        candidates: list[ToolDescriptor],
        whitelisted: set[str] | None = None,
    ) -> dict[str, list[ToolDescriptor]]:
        wl = whitelisted or set()
        grouped: dict[str, list[ToolDescriptor]] = {}
        for tool in candidates:
            if tool.name in wl:
                grouped.setdefault(tool.toolset or "whitelisted", []).append(tool)
                continue
            if is_excluded_toolset(tool.toolset):
                continue
            if is_single_item_or_metadata_tool(tool):
                continue
            grouped.setdefault(tool.toolset or "default", []).append(tool)
        return grouped

    def select(
        self,
        candidates: list[ToolDescriptor],
        whitelisted: set[str] | None = None,
    ) -> list[ToolDescriptor]:
        grouped = self.prefilter(candidates, whitelisted=whitelisted)
        selected: list[ToolDescriptor] = []
        wl = whitelisted or set()

        for source_key, group in sorted(grouped.items()):
            # Always keep explicitly whitelisted tools
            explicit = [t for t in group if t.name in wl]
            rest = [t for t in group if t.name not in wl]
            selected.extend(explicit)
            if not rest:
                continue
            if len(rest) <= self.max_per_source and self.llm_complete_fn is None:
                selected.extend(rest)
                continue

            chosen = self._select_for_source(source_key, rest)
            selected.extend(chosen)
        return selected

    def _select_for_source(self, source_key: str, group: list[ToolDescriptor]) -> list[ToolDescriptor]:
        by_name = {t.name: t for t in group}
        if self.llm_complete_fn is not None:
            compact = [
                {"name": t.name, "description": t.description[:140]}
                for t in group[:40]
            ]
            prompt = (
                f"You are selecting proactive monitoring feed/stream tools for source '{source_key}'.\n"
                f"Pick at most {self.max_per_source} read-only tools that list RECENT chronological items "
                "(e.g., emails/inbox messages, calendar events, chat messages, notifications, invoices, issues/PRs).\n"
                "NEVER pick admin/metadata/config/single-item lookup tools (labels, contacts, profiles, settings, rules).\n"
                "If NONE of the tools are chronological user feeds, return {\"selected\": []}.\n"
                "Return ONLY valid JSON: {\"selected\": [\"tool_name_1\", ...]}\n\n"
                + json.dumps(compact, ensure_ascii=False)
            )
            try:
                raw = self.llm_complete_fn(prompt)
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    names = parsed.get("selected")
                    if isinstance(names, list):
                        valid = [by_name[n] for n in names if isinstance(n, str) and n in by_name]
                        return valid[: self.max_per_source]
            except Exception:
                pass

        return _fallback_rank(group, self.max_per_source)
