# living_hermes/probes/schema.py
from __future__ import annotations

import re
from typing import Any

from living_hermes.capability_watcher.watcher import WRITE_VERBS
from living_hermes.models import ProbeRecipe


class UnsafeProbeError(ValueError):
    """Raised when a compiled probe violates read-only or declarative safety rules."""


def validate_probe_recipe(recipe: ProbeRecipe, allowed_tools: set[str] | None = None) -> ProbeRecipe:
    if allowed_tools is not None and recipe.tool_name not in allowed_tools:
        raise UnsafeProbeError(f"Tool '{recipe.tool_name}' is not in allowed read-only tools.")
    tokens = {t.lower() for t in re.split(r"[^a-zA-Z0-9]+", recipe.tool_name) if t}
    if tokens & WRITE_VERBS and (allowed_tools is None or recipe.tool_name not in allowed_tools):
        raise UnsafeProbeError(f"Tool '{recipe.tool_name}' appears to have write/destructive semantics.")
    if not recipe.field_map.id or not recipe.field_map.title:
        raise UnsafeProbeError("ProbeRecipe must map at least 'id' and 'title'.")
    return recipe


def extract_by_path(data: Any, path: str) -> Any:
    """Safely traverse a dot-separated path into nested dicts/lists (no eval)."""
    if not path:
        return data
    current = data
    for part in path.split("."):
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            idx = int(part)
            current = current[idx] if 0 <= idx < len(current) else None
        else:
            return None
    return current
