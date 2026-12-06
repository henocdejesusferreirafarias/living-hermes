from __future__ import annotations

import atexit
import json
from pathlib import Path
from typing import Any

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
from living_hermes.models import ChannelActivity, InvestigationResult
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def _load_config(ctx: Any) -> LivingHermesConfig:
    raw = getattr(ctx, "config", None)
    if isinstance(raw, dict):
        return LivingHermesConfig.model_validate(raw)
    return LivingHermesConfig()


def _discover_hermes_tools(ctx: Any) -> list[ToolDescriptor]:
    getter = getattr(ctx, "list_tools", None)
    if not callable(getter):
        return []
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


def register(ctx: Any) -> None:
    """Official Hermes Agent plugin registration entry point."""
    config = _load_config(ctx)
    db_path = getattr(ctx, "db_path", None)
    db = DatabaseManager(db_path=Path(db_path) if db_path else None, plugin_name="living-hermes")
    db.init_schema()
    repo = StorageRepository(db)

    def _invoke_tool(tool_name: str, args: dict[str, Any]) -> Any:
        invoker = getattr(ctx, "invoke_tool", None)
        if callable(invoker):
            return invoker(tool_name, args)
        raise RuntimeError(f"Hermes runtime did not expose invoke_tool for '{tool_name}'.")

    def _llm_complete(prompt: str) -> str:
        fn = getattr(ctx, "llm_complete", None)
        if callable(fn):
            return str(fn(prompt))
        return "{}"

    def _read_memory(query: str) -> str:
        reader = getattr(ctx, "read_memory", None)
        if callable(reader):
            return str(reader(query) or "")
        return ""

    def _send_gateway(channel_id: str, text: str, buttons: list[dict[str, str]] | None = None) -> None:
        sender = getattr(ctx, "send_message", None)
        if callable(sender):
            sender(channel_id=channel_id, text=text, buttons=buttons)

    def _default_agent_step(payload: dict[str, Any]) -> InvestigationResult:
        sig = payload["signal"]
        return InvestigationResult(
            signal_id=sig.signal_id,
            topic=sig.title or "Atualização",
            summary=f"{sig.title}: {sig.body[:240]}".strip(": "),
            facts=[f"Fonte: {sig.source}"],
            unconfirmed_gaps=[],
            steps_taken=1,
        )

    watcher = CapabilityWatcher(repo, config)
    compiler = ProbeCompiler(repo, _llm_complete, _invoke_tool)
    probe_runner = ProbeRunner(repo, _invoke_tool, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, _read_memory)
    packer = ContextPacker(config.jev.max_state_chars)
    decision_engine = ResilientDecisionEngine(
        primary=JevDecisionEngine(config.jev),
        fallback=FallbackDecisionEngine(_llm_complete if callable(getattr(ctx, "llm_complete", None)) else None),
        failure_threshold=config.jev.circuit_breaker_threshold,
        cooldown_seconds=config.jev.circuit_breaker_cooldown_seconds,
    )
    policy_gate = PolicyGate(config)
    investigator = HermesInvestigator(config, repo, memory, _default_agent_step)
    executor = ActionExecutor(config, repo, _invoke_tool)
    router = OmnichannelRouter(config, repo, _send_gateway)
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        config, db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, decision_engine, policy_gate, investigator, executor, router, feedback,
    )
    commands = LivingCommands(config, repo, loops, executor)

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

    # 2. Register official Hermes hooks (must match plugin.yaml provides_hooks)
    def on_session_start(**kwargs: Any) -> None:
        cid = str(kwargs.get("channel_id") or kwargs.get("session_id") or "cli")
        platform = str(kwargs.get("platform") or cid.split(":")[0])
        scheduler.repo.touch_channel(
            ChannelActivity(
                channel_id=cid,
                platform=platform,
                supports_buttons=platform in {"telegram", "discord", "slack"},
            )
        )

    def on_session_end(**kwargs: Any) -> None:
        tools = _discover_hermes_tools(ctx)
        if tools:
            watcher.scan(tools)

    def pre_llm_call(**kwargs: Any) -> None:
        return None

    def post_llm_call(**kwargs: Any) -> None:
        user_text = str(kwargs.get("user_message") or kwargs.get("prompt") or "").strip()
        assistant_text = str(kwargs.get("response") or kwargs.get("assistant_message") or "").strip()
        if not user_text:
            return
        cid = str(kwargs.get("channel_id") or kwargs.get("session_id") or "cli")
        platform = str(kwargs.get("platform") or cid.split(":")[0])
        scheduler.ingest_conversation(
            channel_id=cid,
            platform=platform,
            user_text=user_text,
            assistant_text=assistant_text,
            supports_buttons=platform in {"telegram", "discord", "slack"},
        )

    def post_tool_call(**kwargs: Any) -> None:
        return None

    ctx.register_hook("on_session_start", on_session_start)
    ctx.register_hook("on_session_end", on_session_end)
    ctx.register_hook("pre_llm_call", pre_llm_call)
    ctx.register_hook("post_llm_call", post_llm_call)
    ctx.register_hook("post_tool_call", post_tool_call)

    # 3. Register omnichannel slash command (/living) and CLI subcommand (hermes living)
    ctx.register_command(
        name="living",
        handler=lambda args="", **kw: commands.handle_slash(args),
        description="Manage Living Hermes proactivity, loops, probes, shadow mode, and autonomy.",
    )

    def _setup_cli(parser: Any) -> None:
        parser.add_argument("action", nargs="?", default="status")
        parser.add_argument("rest", nargs="*")

    def _handle_cli(args: Any) -> int:
        action = getattr(args, "action", "status")
        rest = getattr(args, "rest", []) or []
        if action == "setup":
            result = scheduler.run_tick(_discover_hermes_tools(ctx))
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

    atexit.register(lambda: db.release_lease("living-scheduler"))
