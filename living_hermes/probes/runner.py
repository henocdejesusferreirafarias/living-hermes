# living_hermes/probes/runner.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import html
import re
from typing import Any

from living_hermes.capability_watcher.watcher import ToolDescriptor
from living_hermes.models import ProbeRecord, Signal
from living_hermes.probes.compiler import ProbeCompiler, ToolInvokerFn, _render_args
from living_hermes.probes.entities import extract_entities
from living_hermes.probes.schema import extract_by_path
from living_hermes.storage.repositories import StorageRepository

_STYLE_SCRIPT_RE = re.compile(r"<(?:style|script)[^>]*>.*?</(?:style|script)>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_body_text(raw: Any, max_chars: int = 3000) -> str:
    text = str(raw or "")
    if not text:
        return ""
    if "<" in text and ">" in text:
        text = _STYLE_SCRIPT_RE.sub(" ", text)
        text = _HTML_TAG_RE.sub(" ", text)
        text = html.unescape(text)
    cleaned = " ".join(text.split())
    return cleaned[:max_chars]

_AUTH_PATTERNS = (
    re.compile(r"\b401\b"),
    re.compile(r"\b403\b"),
    re.compile(r"\bunauthorized\b", re.IGNORECASE),
    re.compile(r"\bforbidden\b", re.IGNORECASE),
    re.compile(r"\btoken expired\b", re.IGNORECASE),
    re.compile(r"\binvalid_grant\b", re.IGNORECASE),
    re.compile(r"\bauth(?:entication|orization)?[\s_-]*(?:error|failed|expired|required)\b", re.IGNORECASE),
)


def _is_auth_error(exc: Exception) -> bool:
    msg = str(exc)
    return any(pattern.search(msg) for pattern in _AUTH_PATTERNS)


class ProbeRunner:
    def __init__(
        self,
        repo: StorageRepository,
        tool_invoker_fn: ToolInvokerFn,
        compiler: ProbeCompiler | None = None,
    ) -> None:
        self.repo = repo
        self.tool_invoker_fn = tool_invoker_fn
        self.compiler = compiler

    def run_due_probes(
        self,
        now: datetime | None = None,
        tools_by_name: dict[str, ToolDescriptor] | None = None,
    ) -> list[Signal]:
        current = now or datetime.now(timezone.utc)
        emitted: list[Signal] = []

        for probe in self.repo.list_probes(status="active"):
            if probe.next_run_at is not None and probe.next_run_at > current:
                continue
            emitted.extend(self._run_single(probe, current, tools_by_name or {}))
        return emitted

    def _run_single(
        self,
        probe: ProbeRecord,
        now: datetime,
        tools_by_name: dict[str, ToolDescriptor],
    ) -> list[Signal]:
        recipe = probe.recipe
        try:
            args = _render_args(recipe.args_template, probe.cursor_value)
            raw = self.tool_invoker_fn(recipe.tool_name, args)
            items = extract_by_path(raw, recipe.items_path)
            if not isinstance(items, list):
                raise ValueError(f"Expected list at items_path='{recipe.items_path}', got {type(items).__name__}")

            signals: list[Signal] = []
            latest_cursor = probe.cursor_value
            if recipe.cursor_strategy == "opaque_token" and recipe.cursor_response_path:
                tok = extract_by_path(raw, recipe.cursor_response_path)
                if tok:
                    latest_cursor = str(tok)

            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("Probe item is not a JSON object")
                item_id = extract_by_path(item, recipe.field_map.id)
                title = extract_by_path(item, recipe.field_map.title)
                if item_id is None or title is None:
                    raise ValueError("Missing required id/title fields in probe output")

                body = _clean_body_text(extract_by_path(item, recipe.field_map.body)) if recipe.field_map.body else ""
                actor = str(extract_by_path(item, recipe.field_map.actor) or "") if recipe.field_map.actor else ""
                ts = str(extract_by_path(item, recipe.field_map.timestamp) or "") if recipe.field_map.timestamp else ""
                url = str(extract_by_path(item, recipe.field_map.url) or "") if recipe.field_map.url else ""

                item_hash = hashlib.sha256(f"{probe.probe_id}:{item_id}".encode("utf-8")).hexdigest()
                if not self.repo.mark_item_seen(probe.probe_id, item_hash, now=now):
                    continue

                if recipe.cursor_strategy == "timestamp" and ts:
                    if latest_cursor is None or ts > latest_cursor:
                        latest_cursor = ts

                entities = extract_entities(f"{title} {body} {actor}")
                sig = Signal(
                    signal_id=f"sig-{item_hash[:16]}",
                    source=f"probe:{probe.probe_id}",
                    kind=probe.source_kind,
                    actor=actor,
                    title=str(title),
                    body=body,
                    url=url,
                    entities=entities,
                    metadata={"probe_id": probe.probe_id, "item_id": str(item_id), "item_ts": ts},
                    created_at=now,
                )
                self.repo.save_signal(sig)
                signals.append(sig)

            probe.cursor_value = latest_cursor
            probe.consecutive_failures = 0
            probe.last_error = None
            probe.last_run_at = now
            probe.next_run_at = now + timedelta(seconds=recipe.poll_interval_seconds)
            probe.updated_at = now
            self.repo.upsert_probe(probe)
            return signals

        except Exception as exc:
            probe.last_error = str(exc)
            probe.last_run_at = now
            probe.updated_at = now

            if _is_auth_error(exc):
                probe.status = "paused_auth_error"
                self.repo.upsert_probe(probe)
                alert = Signal(
                    signal_id=f"auth-{probe.probe_id}-{int(now.timestamp())}",
                    source=f"probe:{probe.probe_id}",
                    kind="custom",
                    title=f"Authentication expired for {probe.tool_name}",
                    body=str(exc),
                    entities=[probe.tool_name],
                    metadata={"alert_type": "auth_error", "probe_id": probe.probe_id},
                    created_at=now,
                )
                self.repo.save_signal(alert)
                return [alert]

            probe.consecutive_failures += 1
            backoff_seconds = min(3600, recipe.poll_interval_seconds * (2 ** min(probe.consecutive_failures, 4)))
            probe.next_run_at = now + timedelta(seconds=backoff_seconds)
            self.repo.upsert_probe(probe)

            if probe.consecutive_failures >= 3 and self.compiler is not None:
                tool_desc = tools_by_name.get(probe.tool_name)
                if tool_desc is not None:
                    self.compiler.heal_probe(probe, tool_desc)
            return []
