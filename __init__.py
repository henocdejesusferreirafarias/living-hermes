from __future__ import annotations

import atexit
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

_PLUGIN_ROOT = str(Path(__file__).resolve().parent)
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

_CLI_SKILL_NAME = "living-cli-probe"
_CLI_SKILL_DESCRIPTION = "Register any read-only CLI as a Living Hermes probe."
_CLI_SKILL_MD = Path(__file__).resolve().parent / "skills" / _CLI_SKILL_NAME / "SKILL.md"

from living_hermes.capability_watcher.selector import StreamToolSelector
from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.commands import LivingCommands
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.fallback_engine import FallbackDecisionEngine, ResilientDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ActionProposal, ChannelActivity, InvestigationResult
from living_hermes.probes.cli_sources import (
    CLI_TOOL_PREFIX,
    COMPOSIO_TOOL_PREFIX,
    discover_composio_tools,
    execute_cli_probe,
    execute_composio_tool,
)
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def _load_config(ctx: Any) -> LivingHermesConfig:
    raw = getattr(ctx, "config", None)
    if not isinstance(raw, dict):
        get_cfg = getattr(ctx, "get_config", None)
        if callable(get_cfg):
            extracted: dict[str, Any] = {}
            for key in (
                "mode",
                "paused",
                "tick_interval_seconds",
                "capability_scan_interval_seconds",
                "timezone",
                "routing_strategy",
                "jev_max_state_chars",
                "whitelisted_probe_tools",
                "jev",
                "budgets",
                "autonomy",
                "delivery",
            ):
                val = get_cfg(key, None)
                if val is not None:
                    extracted[key] = val
            raw = extracted if extracted else None
    if isinstance(raw, dict):
        normalized = dict(raw)
        if "timezone" in normalized or "routing_strategy" in normalized:
            delivery = dict(normalized.get("delivery") or {})
            if "timezone" in normalized and "timezone" not in delivery:
                delivery["timezone"] = normalized.pop("timezone")
            if "routing_strategy" in normalized and "routing_strategy" not in delivery:
                delivery["routing_strategy"] = normalized.pop("routing_strategy")
            normalized["delivery"] = delivery
        if "jev_max_state_chars" in normalized:
            jev = dict(normalized.get("jev") or {})
            jev.setdefault("max_state_chars", normalized.pop("jev_max_state_chars"))
            normalized["jev"] = jev
        return LivingHermesConfig.model_validate(normalized)
    return LivingHermesConfig()


def _discover_hermes_tools(ctx: Any) -> list[ToolDescriptor]:
    getter = getattr(ctx, "list_tools", None)
    if callable(getter):
        descriptors: list[ToolDescriptor] = []
        for item in getter() or []:
            if isinstance(item, dict):
                descriptors.append(
                    ToolDescriptor(
                        name=str(item.get("name", "")),
                        toolset=str(item.get("toolset", "default")),
                        description=str(item.get("description", "")),
                        parameters=dict(item.get("parameters", {})),
                    )
                )
        return [d for d in descriptors if d.name]

    # Live Hermes runtime fallback: query official tools.registry.registry + authenticated CLIs (Composio)
    descriptors = []
    try:
        from tools.registry import registry  # type: ignore[import-not-found]

        tool_map = registry.get_tool_to_toolset_map() or {}
        for name, toolset in tool_map.items():
            schema = registry.get_schema(name) or {}
            descriptors.append(
                ToolDescriptor(
                    name=str(name),
                    toolset=str(toolset or "default"),
                    description=str(schema.get("description", "")),
                    parameters=dict(schema.get("parameters", {})) if isinstance(schema.get("parameters"), dict) else {},
                )
            )
    except Exception:
        pass

    try:
        descriptors.extend(discover_composio_tools())
    except Exception:
        pass
    return descriptors


def _extract_recent_turns(
    history: Any,
    current_user_text: str,
    max_messages: int = 4,
    max_chars: int = 260,
) -> str:
    """Build a compact deterministic 2-turn sliding window from Hermes conversation_history."""
    if not isinstance(history, list) or not history:
        return ""
    cleaned: list[tuple[str, str]] = []
    for msg in history:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").lower()
        if role not in {"user", "assistant"}:
            continue
        content = msg.get("content")
        if isinstance(content, list):
            text_parts = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            text = " ".join(text_parts)
        else:
            text = str(content or "")
        text = " ".join(text.split()).strip()
        if not text or text.startswith("[Living Hermes"):
            continue
        cleaned.append((role, text))

    # Drop the current turn if it is already at the tail of history
    if cleaned and cleaned[-1][0] == "assistant":
        cleaned.pop()
    if cleaned and cleaned[-1][0] == "user" and cleaned[-1][1] == " ".join(current_user_text.split()).strip():
        cleaned.pop()

    tail = cleaned[-max_messages:]
    if not tail:
        return ""
    per_msg = max(35, (max_chars // len(tail)) - 6)
    formatted = [
        f"{'U' if r == 'user' else 'A'}: {t[:per_msg]}"
        for r, t in tail
    ]
    joined = " | ".join(formatted)
    return joined[:max_chars]


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def register(ctx: Any) -> None:
    """Official Hermes Agent plugin registration entry point."""
    config = _load_config(ctx)
    db_path = getattr(ctx, "db_path", None)
    db = DatabaseManager(db_path=Path(db_path) if db_path else None, plugin_name="living-hermes")
    db.init_schema()
    repo = StorageRepository(db)
    config.apply_runtime_settings(repo.list_runtime_settings())

    def _invoke_tool(tool_name: str, args: dict[str, Any]) -> Any:
        if tool_name.startswith(COMPOSIO_TOOL_PREFIX):
            return execute_composio_tool(tool_name, args)
        if tool_name.startswith(CLI_TOOL_PREFIX):
            argv = args.get("argv")
            return execute_cli_probe(argv)  # type: ignore[arg-type]
        invoker = getattr(ctx, "invoke_tool", None)
        if callable(invoker):
            return invoker(tool_name, args)
        dispatcher = getattr(ctx, "dispatch_tool", None)
        if callable(dispatcher):
            raw = dispatcher(tool_name, args)
            if isinstance(raw, str):
                try:
                    return json.loads(raw)
                except Exception:
                    return {"raw": raw}
            return raw
        raise RuntimeError(f"Hermes runtime did not expose invoke_tool or dispatch_tool for '{tool_name}'.")

    def _has_llm() -> bool:
        if callable(getattr(ctx, "llm_complete", None)):
            return True
        llm_facade = getattr(ctx, "llm", None)
        return llm_facade is not None and callable(getattr(llm_facade, "complete", None))

    def _llm_complete(prompt: str) -> str:
        fn = getattr(ctx, "llm_complete", None)
        if callable(fn):
            return str(fn(prompt))
        llm_facade = getattr(ctx, "llm", None)
        if llm_facade is not None and callable(getattr(llm_facade, "complete", None)):
            res = llm_facade.complete(
                [{"role": "user", "content": prompt}],
                purpose="living-hermes",
            )
            return str(getattr(res, "text", res))
        return "{}"

    def _read_memory(query: str) -> str:
        reader = getattr(ctx, "read_memory", None)
        if callable(reader):
            return str(reader(query) or "")
        dispatcher = getattr(ctx, "dispatch_tool", None)
        if callable(dispatcher):
            for mem_tool, mem_args in (
                ("holographic_search", {"query": query}),
                ("memory_search", {"query": query}),
                ("memory", {"action": "search", "query": query}),
            ):
                try:
                    raw = dispatcher(mem_tool, mem_args)
                    if raw and "unknown tool" not in str(raw).lower() and "not found" not in str(raw).lower():
                        return str(raw)
                except Exception:
                    continue
        return ""

    def _send_gateway(channel_id: str, text: str, buttons: list[dict[str, str]] | None = None) -> None:
        sender = getattr(ctx, "send_message", None)
        if callable(sender):
            sender(channel_id=channel_id, text=text, buttons=buttons)
            return
        injector = getattr(ctx, "inject_message", None)
        if callable(injector):
            try:
                if channel_id and channel_id != "cli":
                    directive = (
                        "[Living Hermes — Aviso Proativo]\n"
                        "Você detectou um evento relevante em background. Comunique ao usuário em português "
                        "natural, direto e objetivo — como um assistente pessoal atento (sem mencionar "
                        "'Living Hermes', probes ou JSON interno). Traga os fatos concretos (datas, valores, "
                        "links), deixe explícito o que não foi possível confirmar e sugira o próximo passo prático. "
                        "Se precisar confirmar algum detalhe rápido com suas ferramentas ou memória antes de responder, "
                        "fique à vontade:\n\n"
                        f"{text}"
                    )
                    if injector(directive, role="user", session_key=channel_id):
                        return
            except Exception:
                pass
        poster = getattr(ctx, "post_message", None)
        if callable(poster):
            try:
                poster(text)
            except Exception:
                pass

    def _default_agent_step(payload: dict[str, Any]) -> InvestigationResult:
        sig = payload["signal"]
        matched_loops = payload.get("matched_loops") or []
        memory_context = str(payload.get("memory_context") or "").strip()
        max_steps = int(payload.get("max_steps", 6))

        fallback_result = InvestigationResult(
            signal_id=sig.signal_id,
            loop_id=matched_loops[0].loop_id if matched_loops else None,
            topic=sig.title or "Atualização",
            summary=f"{sig.title}: {sig.body[:240]}".strip(": "),
            facts=[f"Fonte: {sig.source}"],
            unconfirmed_gaps=[],
            steps_taken=1,
        )

        if not _has_llm():
            return fallback_result

        prompt_context = {
            "signal": {
                "signal_id": sig.signal_id,
                "source": sig.source,
                "kind": sig.kind,
                "actor": sig.actor,
                "title": sig.title,
                "body": sig.body[:2400],
                "entities": sig.entities[:10],
                "url": sig.url,
            },
            "matched_loops": [
                {
                    "loop_id": lp.loop_id,
                    "topic": lp.topic,
                    "summary": lp.summary[:300],
                    "due_at": lp.due_at.isoformat() if lp.due_at else None,
                }
                for lp in matched_loops[:5]
            ],
            "memory_context": memory_context[:1500],
            "max_steps": max_steps,
        }
        prompt = (
            "Você é o Investigador System 2 do Living Hermes. Escreva TODA a síntese em português do Brasil (pt-BR), "
            "em tom natural, conciso, útil e direto — usando APENAS fatos confirmados no sinal, nos fios soltos "
            "(open loops) e no contexto de memória. Nunca invente fatos; coloque explicitamente em unconfirmed_gaps "
            "o que não pôde ser confirmado. Inclua datas, valores, nomes e links concretos quando existirem no corpo "
            "e sugira um próximo passo claro.\n"
            "Retorne APENAS JSON válido com as chaves: "
            "topic (string), summary (string), facts (list[string]), links (list[{label, url}]), "
            "unconfirmed_gaps (list[string]), recommended_next_step (string), opt_out_hint (string), "
            "next_check_at (ISO-8601 string or null), has_deadline (bool), "
            "proposed_action ({category, tool_name, target, args, reversible, summary} or null).\n\n"
            + json.dumps(prompt_context, ensure_ascii=False)
        )

        try:
            raw = _llm_complete(prompt)
            parsed = _extract_json_object(raw)
            if not parsed or not parsed.get("summary"):
                return fallback_result

            next_check_at = None
            raw_next = parsed.get("next_check_at")
            if isinstance(raw_next, str) and raw_next.strip():
                try:
                    next_check_at = datetime.fromisoformat(raw_next.replace("Z", "+00:00"))
                except ValueError:
                    next_check_at = None

            proposed_action = None
            raw_action = parsed.get("proposed_action")
            if isinstance(raw_action, dict):
                try:
                    proposed_action = ActionProposal.model_validate(raw_action)
                except Exception:
                    proposed_action = None

            raw_links = parsed.get("links")
            links: list[dict[str, str]] = []
            if isinstance(raw_links, list):
                for item in raw_links:
                    if isinstance(item, dict) and item.get("url"):
                        links.append({"label": str(item.get("label") or "Link"), "url": str(item["url"])})

            return InvestigationResult(
                signal_id=sig.signal_id,
                loop_id=matched_loops[0].loop_id if matched_loops else None,
                topic=str(parsed.get("topic") or sig.title or "Atualização"),
                summary=str(parsed["summary"]),
                facts=[str(f) for f in (parsed.get("facts") or []) if str(f).strip()],
                links=links,
                unconfirmed_gaps=[str(g) for g in (parsed.get("unconfirmed_gaps") or []) if str(g).strip()],
                recommended_next_step=str(parsed.get("recommended_next_step") or ""),
                opt_out_hint=str(parsed.get("opt_out_hint") or ""),
                next_check_at=next_check_at,
                proposed_action=proposed_action,
                has_deadline=bool(parsed.get("has_deadline", False)),
                steps_taken=1,
            )
        except Exception:
            return fallback_result

    watcher = CapabilityWatcher(repo, config)
    compiler = ProbeCompiler(repo, _llm_complete, _invoke_tool)
    probe_runner = ProbeRunner(repo, _invoke_tool, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, _read_memory)
    packer = ContextPacker(config.jev.max_state_chars)
    decision_engine = ResilientDecisionEngine(
        primary=JevDecisionEngine(config.jev),
        fallback=FallbackDecisionEngine(_llm_complete if _has_llm() else None),
        failure_threshold=config.jev.circuit_breaker_threshold,
        cooldown_seconds=config.jev.circuit_breaker_cooldown_seconds,
    )
    policy_gate = PolicyGate(config)
    investigator = HermesInvestigator(config, repo, memory, _default_agent_step)
    executor = ActionExecutor(config, repo, _invoke_tool)
    router = OmnichannelRouter(config, repo, _send_gateway)
    feedback = FeedbackInterpreter(repo, loops, executor)

    selector = StreamToolSelector(llm_complete_fn=_llm_complete if _has_llm() else None, max_per_source=2)
    scheduler = LivingScheduler(
        config, db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, decision_engine, policy_gate, investigator, executor, router, feedback,
        selector=selector,
    )
    set_cfg = getattr(ctx, "set_config", None)
    commands = LivingCommands(config, repo, loops, executor, set_config_fn=set_cfg if callable(set_cfg) else None)

    # 1. Register tools (must match plugin.yaml provides_tools)
    ctx.register_tool(
        name="living_status",
        toolset="living_hermes",
        schema={"name": "living_status", "description": "Get Living Hermes status, active probes, loops, and budgets.", "parameters": {"type": "object", "properties": {}}},
        handler=commands.handle_tool_status,
    )
    ctx.register_tool(
        name="living_manage_loops",
        toolset="living_hermes",
        schema={"name": "living_manage_loops", "description": "List or resolve Living Hermes Open Loops.", "parameters": {"type": "object", "properties": {"action": {"type": "string"}, "loop_id": {"type": "string"}}}},
        handler=commands.handle_tool_loops,
    )
    ctx.register_tool(
        name="living_manage_autonomy",
        toolset="living_hermes",
        schema={"name": "living_manage_autonomy", "description": "Inspect or update Living Hermes per-category autonomy policies.", "parameters": {"type": "object", "properties": {"category": {"type": "string"}, "policy": {"type": "string"}, "min_confidence": {"type": "number"}}}},
        handler=commands.handle_tool_autonomy,
    )
    ctx.register_tool(
        name="living_register_cli_probe",
        toolset="living_hermes",
        schema={
            "name": "living_register_cli_probe",
            "description": "Register and dry-run validate a read-only deterministic CLI probe (argv list, shell=False) for zero-LLM background monitoring in Living Hermes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "probe_id": {"type": "string", "description": "Unique slug, e.g. 'gh-open-prs' or 'himalaya-inbox'."},
                    "argv": {"type": "array", "items": {"type": "string"}, "description": "Read-only command argv list returning JSON, e.g. ['gh', 'pr', 'list', '--json', 'number,title,url,updatedAt']."},
                    "source_kind": {"type": "string", "enum": ["email", "calendar", "repo", "tasks", "feed", "custom"]},
                    "items_path": {"type": "string", "description": "Dot-path to JSON list, or '' if root is already a JSON array."},
                    "field_map": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "body": {"type": "string"},
                            "actor": {"type": "string"},
                            "timestamp": {"type": "string"},
                            "url": {"type": "string"},
                        },
                        "required": ["id", "title"],
                    },
                    "cursor_strategy": {"type": "string", "enum": ["timestamp", "opaque_token", "id_set"]},
                    "poll_interval_seconds": {"type": "integer", "minimum": 60, "maximum": 86400},
                },
                "required": ["probe_id", "argv", "field_map"],
            },
        },
        handler=commands.handle_tool_register_cli_probe,
    )

    _NON_ROUTABLE_PLATFORMS = {"curator", "cron", "subagent", "delegated", "internal"}
    _BARE_SESSION_ID_RE = re.compile(r"^\d{8}_\d{6}_[a-f0-9]+$")

    def _bound_gateway_session_key() -> str:
        try:
            from gateway import session_context  # type: ignore[import-not-found]
            fn = getattr(session_context, "bound_session_key", None)
            if callable(fn):
                return str(fn() or "").strip()
        except Exception:
            pass
        return ""

    def _is_routable_channel(cid: str, platform: str) -> bool:
        if not cid or cid == "cli":
            return False
        if platform.strip().lower() in _NON_ROUTABLE_PLATFORMS:
            return False
        if _BARE_SESSION_ID_RE.match(cid):
            return False
        return True

    def _resolve_channel(kwargs: dict[str, Any]) -> tuple[str, str]:
        surface_fn = getattr(ctx, "session_surface", None)
        surface = ""
        if callable(surface_fn):
            try:
                surface = str(surface_fn() or "")
            except Exception:
                surface = ""
        platform = str(kwargs.get("platform") or kwargs.get("source") or surface or "").strip()
        explicit_cid = str(kwargs.get("channel_id") or kwargs.get("session_key") or "").strip()
        bound_key = "" if explicit_cid or platform.lower() in _NON_ROUTABLE_PLATFORMS else _bound_gateway_session_key()
        cid = (
            explicit_cid
            or bound_key
            or str(kwargs.get("session_id") or "").strip()
            or surface
            or "cli"
        )
        if not platform:
            platform = cid.split(":")[0]
        return cid, platform

    def _touch_if_routable(cid: str, platform: str) -> None:
        if _is_routable_channel(cid, platform):
            scheduler.repo.touch_channel(
                ChannelActivity(
                    channel_id=cid,
                    platform=platform,
                    supports_buttons=platform in {"telegram", "discord", "slack"},
                )
            )

    # 2. Register official Hermes hooks (must match plugin.yaml provides_hooks)
    def _is_gateway_process() -> bool:
        mgr = getattr(ctx, "_manager", None)
        if (
            getattr(ctx, "start_background", False)
            or getattr(ctx, "is_gateway", False)
            or getattr(mgr, "has_gateway_message_injector", False)
        ):
            return True
        argv_lower = [str(a).lower() for a in sys.argv]
        if any(skip in argv_lower for skip in ("validate", "doctor", "pytest")):
            return False
        return "gateway" in argv_lower

    def _ensure_background_started(initial_delay_seconds: float = 0.0) -> None:
        if _is_gateway_process():
            scheduler.start_background(
                lambda: _discover_hermes_tools(ctx),
                initial_delay_seconds=initial_delay_seconds,
            )

    def on_session_start(**kwargs: Any) -> None:
        _ensure_background_started(0.0)
        cid, platform = _resolve_channel(kwargs)
        _touch_if_routable(cid, platform)

    def on_session_end(**kwargs: Any) -> None:
        tools = _discover_hermes_tools(ctx)
        if tools:
            watcher.scan(tools)

    def pre_llm_call(**kwargs: Any) -> None:
        return None

    _CRON_SCHEDULE_TOOLS = {"schedule_cronjob", "create_cronjob", "cron_create", "cron_schedule"}
    _recent_cron_turns: dict[str, float] = {}

    def _is_cron_schedule_tool(tool_name: str) -> bool:
        t = tool_name.strip().lower()
        return t in _CRON_SCHEDULE_TOOLS or t.startswith("schedule_cron")

    def _turn_scheduled_cron(kwargs: dict[str, Any], cid: str) -> bool:
        now_mono = time.monotonic()
        keys = [
            k for k in (
                cid,
                str(kwargs.get("session_id") or "").strip(),
                str(kwargs.get("session_key") or "").strip(),
                str(kwargs.get("channel_id") or "").strip(),
            )
            if k
        ]
        found = False
        for k in keys:
            ts = _recent_cron_turns.pop(k, None)
            if ts is not None and (now_mono - ts) <= 180.0:
                found = True
        if found:
            return True

        history = kwargs.get("conversation_history")
        if isinstance(history, list):
            for msg in reversed(history):
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role") or "").lower()
                if role == "user":
                    break
                if role == "tool" and _is_cron_schedule_tool(str(msg.get("name") or msg.get("tool_name") or "")):
                    return True
                tool_calls = msg.get("tool_calls")
                if isinstance(tool_calls, list):
                    for tc in tool_calls:
                        if not isinstance(tc, dict):
                            continue
                        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                        name = str(tc.get("name") or fn.get("name") or "")
                        if _is_cron_schedule_tool(name):
                            return True
        return False

    def post_llm_call(**kwargs: Any) -> None:
        _ensure_background_started(0.0)
        cid, platform = _resolve_channel(kwargs)
        if platform.strip().lower() in _NON_ROUTABLE_PLATFORMS:
            return
        routable = _is_routable_channel(cid, platform)
        if routable:
            _touch_if_routable(cid, platform)
        user_text = str(kwargs.get("user_message") or kwargs.get("prompt") or "").strip()
        assistant_text = str(
            kwargs.get("assistant_response")
            or kwargs.get("response")
            or kwargs.get("assistant_message")
            or ""
        ).strip()
        if not user_text or user_text.startswith("[Living Hermes"):
            return
        if _turn_scheduled_cron(kwargs, cid):
            return
        recent_ctx = _extract_recent_turns(kwargs.get("conversation_history"), user_text)
        result = scheduler.ingest_conversation(
            channel_id=cid if routable else "",
            platform=platform,
            user_text=user_text,
            assistant_text=assistant_text,
            supports_buttons=platform in {"telegram", "discord", "slack"},
            recent_context=recent_ctx,
        )
        if result.get("handled_as_feedback") and result.get("reply"):
            target_cid = cid if routable else ""
            if not target_cid:
                last_ch = scheduler.repo.get_last_active_channel()
                target_cid = last_ch.channel_id if last_ch else ""
            if target_cid:
                _send_gateway(target_cid, str(result["reply"]), None)

    def post_tool_call(**kwargs: Any) -> None:
        tool_name = str(kwargs.get("tool_name") or kwargs.get("name") or "").strip()
        if not _is_cron_schedule_tool(tool_name):
            return
        now_mono = time.monotonic()
        bound_key = _bound_gateway_session_key()
        for k in (
            str(kwargs.get("channel_id") or "").strip(),
            str(kwargs.get("session_key") or "").strip(),
            str(kwargs.get("session_id") or "").strip(),
            bound_key,
        ):
            if k:
                _recent_cron_turns[k] = now_mono

    ctx.register_hook("on_session_start", on_session_start)
    ctx.register_hook("on_session_end", on_session_end)
    ctx.register_hook("pre_llm_call", pre_llm_call)
    ctx.register_hook("post_llm_call", post_llm_call)
    ctx.register_hook("post_tool_call", post_tool_call)

    # 3. Register omnichannel slash command (/living) and CLI subcommand (hermes living)
    def _handle_slash_command(args: str = "", **kw: Any) -> str:
        cid, platform = _resolve_channel(kw)
        _touch_if_routable(cid, platform)
        if args.strip().lower() == "setup":
            def _run_setup_bg() -> None:
                try:
                    res = scheduler.run_tick(_discover_hermes_tools(ctx), force_rescan=True)
                    probes = res.get("compiled_probes", [])
                    msg = (
                        f"Setup do Living Hermes concluído!\n"
                        f"- Probes compilados agora: {len(probes)} ({', '.join(probes) if probes else 'nenhum novo'})\n"
                        f"- Sinais processados: {res.get('signals_processed', 0)}\n"
                        f"Use `/living probes` ou `/living status` para ver detalhes."
                    )
                    _send_gateway(cid, msg, None)
                except Exception as exc:
                    _send_gateway(cid, f"Setup do Living Hermes falhou: {exc}", None)

            threading.Thread(target=_run_setup_bg, name="living-setup", daemon=True).start()
            return (
                "Setup do Living Hermes iniciado em background — descobrindo MCPs e CLIs autenticados "
                "(como Composio). Acompanhe em alguns segundos com `/living probes` ou `/living status`."
            )
        return commands.handle_slash(args)

    ctx.register_command(
        name="living",
        handler=_handle_slash_command,
        description="Manage Living Hermes proactivity, loops, probes, shadow mode, and autonomy.",
    )

    def _setup_cli(parser: Any) -> None:
        parser.add_argument("action", nargs="?", default="status")
        parser.add_argument("rest", nargs="*")

    def _handle_cli(args: Any) -> int:
        action = getattr(args, "action", "status")
        rest = getattr(args, "rest", []) or []
        if action == "setup":
            result = scheduler.run_tick(_discover_hermes_tools(ctx), force_rescan=True)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        print(commands.handle_slash(" ".join([action, *rest])))
        return 0

    ctx.register_cli_command(
        name="living",
        help="Living Hermes always-on proactivity and autonomy commands",
        setup_fn=_setup_cli,
        handler_fn=_handle_cli,
    )

    # 3b. Register bundled CLI-to-probe skill automatically with Hermes
    register_skill = getattr(ctx, "register_skill", None)
    if callable(register_skill) and _CLI_SKILL_MD.exists():
        try:
            register_skill(
                name=_CLI_SKILL_NAME,
                path=_CLI_SKILL_MD,
                description=_CLI_SKILL_DESCRIPTION,
            )
        except Exception:
            pass

    # 4. Lazily start background scheduler in gateway/daemon mode
    explicit_start = bool(getattr(ctx, "start_background", False) or getattr(ctx, "is_gateway", False))
    _ensure_background_started(initial_delay_seconds=0.0 if explicit_start else 20.0)

    def _shutdown() -> None:
        try:
            scheduler.stop_background(timeout=2.0)
        except Exception:
            pass
        try:
            db.release_lease(scheduler.owner_id)
        except Exception:
            pass

    on_unload = getattr(ctx, "on_unload", None)
    if callable(on_unload):
        try:
            on_unload(_shutdown)
        except Exception:
            atexit.register(_shutdown)
    else:
        atexit.register(_shutdown)
