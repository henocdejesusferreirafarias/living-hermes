from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path

import pytest

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.commands import LivingCommands
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.fallback_engine import FallbackDecisionEngine
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_proactive_message
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import (
    ActionProposal,
    ChannelActivity,
    Gate1Decision,
    Gate2Decision,
    InvestigationResult,
    OpenLoop,
    PendingApproval,
    ProbeFieldMap,
    ProbeRecipe,
    Signal,
)
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.probes.schema import UnsafeProbeError, validate_probe_recipe
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def _build_scheduler(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
    cfg: LivingHermesConfig,
    decision_engine,
    investigator_fn,
    tool_fn=None,
    probe_llm_fn=None,
    sent: list[dict] | None = None,
) -> LivingScheduler:
    tool_invoker = tool_fn or (lambda name, args: {"ok": True})
    llm_fn = probe_llm_fn or (lambda _p: "{}")
    delivered = sent if sent is not None else []
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, llm_fn, tool_invoker)
    probe_runner = ProbeRunner(repo, tool_invoker, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, memory_reader_fn=lambda _q: "User memory")
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, investigator_fn)
    executor = ActionExecutor(cfg, repo, tool_invoker)
    router = OmnichannelRouter(
        cfg,
        repo,
        send_fn=lambda cid, txt, btns: delivered.append({"cid": cid, "txt": txt, "btns": btns}),
    )
    feedback = FeedbackInterpreter(repo, loops, executor)
    return LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, decision_engine, gate, investigator, executor, router, feedback,
    )


def test_runtime_settings_persist_across_fresh_repo_and_scheduler(tmp_path: Path):
    db_path = tmp_path / "persist.db"
    db1 = DatabaseManager(db_path=db_path)
    db1.init_schema()
    repo1 = StorageRepository(db1)
    cfg1 = LivingHermesConfig(mode="shadow", paused=False)
    loops1 = OpenLoopManager(repo1)
    exec1 = ActionExecutor(cfg1, repo1, lambda _n, _a: "ok")
    cmds1 = LivingCommands(cfg1, repo1, loops1, exec1)

    assert "live" in cmds1.handle_slash("mode live")
    assert "pausado" in cmds1.handle_slash("pause")
    assert "draft_reply" in cmds1.handle_slash("autonomy draft_reply auto 0.93")

    # Fresh instances reading from the same SQLite DB must inherit all overrides
    db2 = DatabaseManager(db_path=db_path)
    repo2 = StorageRepository(db2)
    cfg2 = LivingHermesConfig(mode="shadow", paused=False)

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched2 = _build_scheduler(
        db2, repo2, cfg2, DummyDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
    )
    tick_res = sched2.run_tick([])
    assert tick_res == {"skipped": "paused"}
    assert cfg2.mode == "live"
    assert cfg2.paused is True
    assert cfg2.autonomy.categories["draft_reply"].policy == "auto"
    assert cfg2.autonomy.categories["draft_reply"].min_confidence == pytest.approx(0.93)

    # Resuming from CLI/commands unpauses the fresh scheduler on next tick
    cmds1.handle_slash("resume")
    tick_res2 = sched2.run_tick([])
    assert "skipped" not in tick_res2
    assert cfg2.paused is False


def test_shadow_mode_does_not_persist_armed_pending_approval(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="shadow")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="telegram:1", platform="telegram", last_seen_at=now))

    class AskDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(
                creates_or_updates_loop=False,
                worth_investigating=True,
                relevance=0.9,
                urgency="investigate_now",
            )

        def evaluate_gate2(self, state):
            return Gate2Decision(
                should_notify_now=True,
                notification_value=0.9,
                action_risk="external_reversible",
                auto_execute_safe=False,
                auto_execute_confidence=0.0,
            )

    def investigator_with_action(payload):
        return InvestigationResult(
            signal_id=payload["signal"].signal_id,
            topic="Responder email",
            summary="Posso enviar o rascunho de resposta.",
            facts=["Email recebido hoje."],
            proposed_action=ActionProposal(
                category="external_send",
                tool_name="gmail_send",
                target="client@example.com",
                args={"to": "client@example.com"},
                summary="Enviar resposta",
            ),
            steps_taken=1,
        )

    sched = _build_scheduler(tmp_db, repo, cfg, AskDecision(), investigator_with_action)
    sig = Signal(
        signal_id="sig-email-1",
        source="gmail-inbox",
        kind="email",
        title="Email urgente do cliente",
        summary="Precisa de resposta hoje",
        created_at=now,
    )
    res = sched.process_signal(sig, now=now)
    assert res["policy_decision"] == "ask_approval"
    assert repo.list_pending_approvals(now=now) == []

    shadow_events = repo.list_shadow_events(limit=5)
    assert len(shadow_events) == 1
    assert shadow_events[0]["event_type"] == "approval_request"
    assert shadow_events[0]["metadata"]["approval_id"] is not None

    cfg.mode = "live"
    sched.router.send_fn = lambda *args: False
    sched.process_signal(sig, now=now)
    assert repo.list_pending_approvals(now=now) == []
    sched.router.send_fn = lambda *args: True
    assert sched.outbox.flush(now + timedelta(seconds=60)) == []
    assert sched.outbox.flush(now + timedelta(seconds=120)) == ["telegram:1"]
    pending = repo.list_pending_approvals(now=now)
    assert len(pending) == 1
    assert pending[0].channel_id == "telegram:1"
    assert pending[0].expires_at == now + timedelta(days=1)


def test_due_open_loop_advances_and_does_not_retrigger_infinitely(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    loop = OpenLoop(
        loop_id="loop-due-1",
        topic="Edital DETRAN-MA",
        kind="web_watch",
        summary="Acompanhar publicação",
        entities=["DETRAN-MA"],
        next_check_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(days=30),
        status="open",
        check_count=0,
    )
    repo.upsert_loop(loop)

    class IgnoreDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(
                creates_or_updates_loop=True,
                loop_kind="web_watch",
                worth_investigating=False,
                relevance=0.2,
                urgency="ignore",
            )

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched = _build_scheduler(
        tmp_db, repo, cfg, IgnoreDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
    )

    first = sched.run_tick([], now=now)
    assert first["signals_processed"] == 1
    updated = repo.get_loop("loop-due-1")
    assert updated is not None
    assert updated.check_count == 1
    assert updated.next_check_at is not None and updated.next_check_at > now

    # Second tick immediately after must NOT re-trigger the same due loop
    second = sched.run_tick([], now=now + timedelta(minutes=1))
    assert second["signals_processed"] == 0


def test_feedback_word_boundaries_upgrade_priority_and_approval_expiration(repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    executed: list[str] = []
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, lambda name, args: executed.append(name) or "ok")
    fb = FeedbackInterpreter(repo, loops, executor)
    cmds = LivingCommands(cfg, repo, loops, executor)

    # Seed an open loop and a live pending approval
    repo.upsert_loop(OpenLoop(loop_id="lp-1", topic="Fatura", status="open", updated_at=now))
    repo.save_approval(
        PendingApproval(
            approval_id="apr-live",
            category="draft_reply",
            tool_name="gmail_create_draft",
            args={"target": "a@b.com"},
            summary="Criar rascunho",
            jev_confidence=0.91,
            channel_id="telegram:1",
            expires_at=now + timedelta(hours=1),
            created_at=now,
        )
    )

    # Substring false-positives must be ignored
    assert fb.handle_user_message("telegram:1", "telegram", "I disapproved that earlier", now=now) is None
    assert fb.handle_user_message("telegram:1", "telegram", "My commute took 40 minutes", now=now) is None
    assert fb.handle_user_message("telegram:1", "telegram", "That work is undone", now=now) is None
    assert executed == []

    # Upgrade phrase containing "pode fazer" must trigger autonomy_hint, NOT execute pending approval
    reply = fb.handle_user_message("telegram:1", "telegram", "pode fazer sozinho da próxima", now=now)
    assert reply is not None and "autonomia" in reply.lower()
    assert executed == []
    assert any(p.rule_type == "autonomy_hint" for p in repo.list_preferences())
    assert repo.get_approval("apr-live").status == "pending"

    # Expired approval must be filtered out and rejected by /living approve
    repo.save_approval(
        PendingApproval(
            approval_id="apr-old",
            category="draft_reply",
            tool_name="gmail_create_draft",
            args={"target": "old@b.com"},
            summary="Expirado",
            jev_confidence=0.91,
            channel_id="telegram:1",
            expires_at=now - timedelta(minutes=1),
            created_at=now - timedelta(hours=2),
        )
    )
    active_ids = [a.approval_id for a in repo.list_pending_approvals(now=now)]
    assert "apr-old" not in active_ids
    assert repo.get_approval("apr-old").status == "expired"

    # Direct slash approve on an expired (still status=pending in DB) approval must mark expired and refuse execution
    repo.save_approval(
        PendingApproval(
            approval_id="apr-exp-direct",
            category="draft_reply",
            tool_name="gmail_create_draft",
            args={"target": "exp@b.com"},
            summary="Expirado direto",
            jev_confidence=0.91,
            channel_id="telegram:1",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            created_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )
    )
    slash_out = cmds.handle_slash("approve apr-exp-direct")
    assert "expirou" in slash_out.lower()
    assert repo.get_approval("apr-exp-direct").status == "expired"
    assert executed == []


def test_jev_engine_handles_none_values_and_state_cap():
    class NonePayloadClient:
        def system_one(self, state: dict, questions: dict):
            return {
                "creates_or_updates_loop": {"value": None, "probability": None},
                "loop_kind": {"value": None, "probability": None},
                "worth_investigating": {"value": True, "probability": None},
                "relevance": {"value": 0.8, "probability": None},
                "urgency": {"value": "investigate_now", "confidence": None},
            }

    cfg = LivingHermesConfig().jev
    engine = JevDecisionEngine(cfg, client_factory=lambda: NonePayloadClient())
    g1 = engine.evaluate_gate1({"signal": {"title": "Teste"}})
    assert g1.creates_or_updates_loop is False
    assert g1.loop_kind == "none"
    assert g1.worth_investigating is True
    assert g1.relevance == pytest.approx(0.8)
    assert g1.urgency == "investigate_now"

    # State exceeding max_state_chars must raise ValueError defensively
    oversized = {"blob": "x" * (cfg.max_state_chars + 50)}
    with pytest.raises(ValueError, match="max_state_chars"):
        engine.evaluate_gate1(oversized)


def test_camelcase_write_tools_blocked_in_watcher_and_probe_validator(repo: StorageRepository):
    watcher = CapabilityWatcher(repo, LivingHermesConfig())
    send_tool = ToolDescriptor(name="sendEmail", toolset="gmail", description="Sends message")
    delete_tool = ToolDescriptor(name="deleteRecords", toolset="crm", description="Removes rows")
    read_tool = ToolDescriptor(name="listMessages", toolset="gmail", description="Lists inbox")

    assert watcher.is_read_candidate(send_tool) is False
    assert watcher.is_read_candidate(delete_tool) is False
    assert watcher.is_read_candidate(read_tool) is True

    for bad_name in ("sendEmail", "deleteRecords"):
        bad_recipe = ProbeRecipe(
            probe_id="p-bad",
            tool_name=bad_name,
            field_map=ProbeFieldMap(id="id", title="title"),
        )
        with pytest.raises(UnsafeProbeError):
            validate_probe_recipe(bad_recipe)


def test_autonomy_command_and_tools_validate_inputs_and_optional_params(repo: StorageRepository):
    cfg = LivingHermesConfig(mode="shadow")
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, lambda _n, _a: "ok")
    cmds = LivingCommands(cfg, repo, loops, executor)

    bad_float = cmds.handle_slash("autonomy draft_reply auto notanumber")
    assert "inválido" in bad_float.lower()

    out_of_range = cmds.handle_slash("autonomy draft_reply auto 1.5")
    assert "inválido" in out_of_range.lower()

    bad_policy = cmds.handle_slash("autonomy draft_reply invalid_pol 0.9")
    assert "inválida" in bad_policy.lower()

    # Optional params (None / omitted) must work without raising
    assert "status" in json.loads(cmds.handle_tool_status())
    assert "loops" in json.loads(cmds.handle_tool_loops())
    assert "draft_reply" in json.loads(cmds.handle_tool_autonomy())
    err_resp = json.loads(cmds.handle_tool_autonomy({"category": "draft_reply", "policy": "auto", "min_confidence": 2.0}))
    assert "error" in err_resp


def test_fallback_engine_ignores_duplicate_engine_used_and_formatter_empty_label():
    llm_engine = FallbackDecisionEngine(
        llm_complete_fn=lambda _p: json.dumps({
            "creates_or_updates_loop": True,
            "loop_kind": "deadline",
            "worth_investigating": True,
            "relevance": 0.9,
            "urgency": "investigate_now",
            "engine_used": "some_other_engine",
        })
    )
    g1 = llm_engine.evaluate_gate1({"signal": {"title": "Prazo"}})
    assert g1.engine_used == "fallback_llm"

    rendered = render_proactive_message(
        InvestigationResult(
            signal_id="s1",
            topic="T",
            summary="Resumo.",
            links=[{"label": "", "url": "https://example.com"}],
        )
    )
    assert "Link: https://example.com" in rendered


def test_probe_compilation_failure_is_isolated_in_run_tick(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="shadow")
    calls: list[str] = []

    def flaky_probe_llm(prompt: str) -> str:
        if "broken_list_tool" in prompt:
            raise RuntimeError("LLM exploded for broken tool")
        return json.dumps({
            "probe_id": "probe-good",
            "tool_name": "good_list_tool",
            "source_kind": "feed",
            "args_template": {},
            "items_path": "items",
            "field_map": {"id": "id", "title": "title"},
            "cursor_strategy": "id_set",
            "poll_interval_seconds": 300,
        })

    def tool_fn(name: str, args: dict):
        calls.append(name)
        return {"items": []}

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched = _build_scheduler(
        tmp_db, repo, cfg, DummyDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
        tool_fn=tool_fn,
        probe_llm_fn=flaky_probe_llm,
    )
    tools = [
        ToolDescriptor(name="broken_list_tool", toolset="x", description="List broken items"),
        ToolDescriptor(name="good_list_tool", toolset="x", description="List good items"),
    ]
    res = sched.run_tick(tools)
    assert res["compiled_probes"] == ["probe-good"]


def test_register_forwards_feedback_replies_and_uses_llm_investigator(tmp_path: Path):
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("living_hermes_entry_reg", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sent: list[dict] = []

    class RichMockContext:
        def __init__(self):
            self.db_path = tmp_path / "entry.db"
            self.tools: dict = {}
            self.hooks: dict = {}
            self.commands: dict = {}
            self.cli_commands: dict = {}
            self.config: dict = {"mode": "live"}

        def register_tool(self, name, toolset, schema, handler):
            self.tools[name] = handler

        def register_hook(self, event_name, callback):
            self.hooks.setdefault(event_name, []).append(callback)

        def register_command(self, name, handler, description=""):
            self.commands[name] = handler

        def register_cli_command(self, name, help, setup_fn, handler_fn):
            self.cli_commands[name] = handler_fn

        def send_message(self, channel_id, text, buttons=None):
            sent.append({"channel_id": channel_id, "text": text, "buttons": buttons})

        def llm_complete(self, prompt: str) -> str:
            if "System 2" in prompt:
                return json.dumps({
                    "topic": "Concurso DETRAN",
                    "summary": "Síntese real do System 2 via LLM.",
                    "facts": ["Edital mencionado pelo usuário."],
                    "unconfirmed_gaps": ["Data da prova ainda não confirmada."],
                    "recommended_next_step": "Acompanhar diário oficial.",
                })
            return "{}"

    ctx = RichMockContext()
    mod.register(ctx)

    # Trigger post_llm_call with a feedback upgrade phrase -> reply must be forwarded to gateway
    ctx.hooks["post_llm_call"][0](
        channel_id="telegram:99",
        platform="telegram",
        user_message="pode fazer sozinho da próxima",
        assistant_message="",
    )
    assert len(sent) == 1
    assert sent[0]["channel_id"] == "telegram:99"
    assert "autonomia" in sent[0]["text"].lower()

    # Trigger post_llm_call with an urgent message -> tracks Open Loop without double-notifying on the same chat turn
    ctx.hooks["post_llm_call"][0](
        channel_id="telegram:99",
        platform="telegram",
        user_message="Urgente: estou aguardando o edital DETRAN sair",
        assistant_message="Vou ficar de olho.",
    )
    assert len(sent) == 1
    assert "DETRAN" in ctx.commands["living"]("loops")

    # Internal platforms (curator/cron/subagent) and bare timestamp session_ids must not pollute channel_activity
    ctx.hooks["post_llm_call"][0](
        session_id="20261202_170107_d33565bc",
        platform="whatsapp",
        user_message="Mensagem com session_id interno",
        assistant_message="Ok.",
    )
    ctx.hooks["post_llm_call"][0](
        session_id="20261206_192128_819313",
        platform="curator",
        user_message="Internal curator prompt",
        assistant_message="Curated.",
    )
    status_out = ctx.commands["living"]("status")
    assert "telegram:99" in status_out
    assert "20261202_170107_d33565bc" not in status_out
    assert "20261206_192128_819313" not in status_out


def test_router_does_not_count_failed_gateway_delivery(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="whatsapp:1", platform="whatsapp", last_seen_at=now))
    router = OmnichannelRouter(cfg, repo, send_fn=lambda cid, txt, btns: False)
    delivered = router.deliver(topic="Teste", text="Alerta", urgent=True, now=now)
    assert delivered == []
    assert repo.get_budget(now.strftime("%Y-%m-%d"))["notifications_sent"] == 0


def test_background_scheduler_is_idempotent_and_stops_cleanly(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="shadow", tick_interval_seconds=10)
    tick_calls: list[int] = []

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched = _build_scheduler(
        tmp_db, repo, cfg, DummyDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
    )

    def provider():
        tick_calls.append(1)
        return []

    assert sched.start_background(provider) is True
    assert sched.start_background(provider) is False
    sched.stop_background(timeout=2.0)
    assert sched._bg_thread is None



def test_post_llm_call_includes_two_turn_sliding_window_for_short_confirmations(tmp_path: Path):
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("living_hermes_window_test", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    recent = mod._extract_recent_turns(
        history=[
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "Estou esperando sair o edital do DETRAN-MA."},
            {"role": "assistant", "content": "Quer que eu acompanhe o edital do DETRAN-MA pra você?"},
            {"role": "user", "content": "ok"},
            {"role": "assistant", "content": "Combinado!"},
        ],
        current_user_text="ok",
    )
    assert "DETRAN-MA" in recent
    assert "system prompt" not in recent
    assert len(recent) <= 1200


def test_post_llm_call_skips_duplicate_loop_when_hermes_schedules_cronjob(tmp_path: Path):
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("living_hermes_cron_dedup", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class CronMockContext:
        def __init__(self):
            self.db_path = tmp_path / "cron_dedup.db"
            self.tools: dict = {}
            self.hooks: dict = {}
            self.commands: dict = {}
            self.cli_commands: dict = {}
            self.config: dict = {"mode": "live"}

        def register_tool(self, name, toolset, schema, handler):
            self.tools[name] = handler

        def register_hook(self, event_name, callback):
            self.hooks.setdefault(event_name, []).append(callback)

        def register_command(self, name, handler, description=""):
            self.commands[name] = handler

        def register_cli_command(self, name, help, setup_fn, handler_fn):
            self.cli_commands[name] = handler_fn

    ctx = CronMockContext()
    mod.register(ctx)

    # 1. Deduplication via post_tool_call
    ctx.hooks["post_tool_call"][0](
        tool_name="schedule_cronjob",
        channel_id="whatsapp:5598",
    )
    ctx.hooks["post_llm_call"][0](
        channel_id="whatsapp:5598",
        platform="whatsapp",
        user_message="Daqui a 3 dias me faz um balanço urgente dos gastos",
        assistant_message="Agendei o cron para daqui a 3 dias.",
    )
    assert "Nenhum fio solto" in ctx.commands["living"]("loops")

    # 2. Deduplication via conversation_history tool call in the current turn
    ctx.hooks["post_llm_call"][0](
        channel_id="whatsapp:5598",
        platform="whatsapp",
        user_message="Me lembra amanhã às 9h de pagar a fatura urgente",
        assistant_message="Cron criado para amanhã às 9h.",
        conversation_history=[
            {"role": "user", "content": "Me lembra amanhã às 9h de pagar a fatura urgente"},
            {"role": "assistant", "tool_calls": [{"function": {"name": "schedule_cronjob"}}]},
            {"role": "tool", "name": "schedule_cronjob", "content": "{\"ok\": true}"},
            {"role": "assistant", "content": "Cron criado para amanhã às 9h."},
        ],
    )
    assert "Nenhum fio solto" in ctx.commands["living"]("loops")

    # 3. Normal turn afterwards still tracks Open Loops as expected
    ctx.hooks["post_llm_call"][0](
        channel_id="whatsapp:5598",
        platform="whatsapp",
        user_message="Estou aguardando o edital do DETRAN-MA sair",
        assistant_message="Beleza, vamos ficar de olho.",
    )
    assert "DETRAN-MA" in ctx.commands["living"]("loops")


def test_discover_hermes_tools_runs_builtin_discovery_once_when_web_search_missing(monkeypatch):
    import sys
    import types

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("living_hermes_discover_test", root / "__init__.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    discover_calls = []

    class FakeRegistry:
        def __init__(self):
            self.map = {"living_status": "living_hermes"}

        def get_tool_to_toolset_map(self):
            return dict(self.map)

        def get_schema(self, name):
            return {"description": f"desc {name}", "parameters": {}}

    fake_reg = FakeRegistry()

    def fake_discover():
        discover_calls.append(1)
        fake_reg.map["web_search"] = "web"
        fake_reg.map["web_extract"] = "web"

    fake_tools_pkg = types.ModuleType("tools")
    fake_registry_mod = types.ModuleType("tools.registry")
    setattr(fake_registry_mod, "registry", fake_reg)
    setattr(fake_registry_mod, "discover_builtin_tools", fake_discover)

    monkeypatch.setitem(sys.modules, "tools", fake_tools_pkg)
    monkeypatch.setitem(sys.modules, "tools.registry", fake_registry_mod)
    monkeypatch.setattr(mod, "discover_composio_tools", lambda: [])

    class BareCtx:
        pass

    tools = mod._discover_hermes_tools(BareCtx())
    names = {t.name for t in tools}
    assert {"web_search", "web_extract", "living_status"} <= names
    assert len(discover_calls) == 1

    # Second call does not re-run discovery even if web_search were removed
    fake_reg.map.pop("web_search", None)
    mod._discover_hermes_tools(BareCtx())
    assert len(discover_calls) == 1


def test_background_scheduler_invalidates_stale_cached_tools_when_snapshot_is_richer(
    tmp_db: DatabaseManager, repo: StorageRepository, monkeypatch
):
    import threading
    from living_hermes.capability_watcher.watcher import ToolDescriptor

    cfg = LivingHermesConfig(mode="live", tick_interval_seconds=10, capability_scan_interval_seconds=900)

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched = _build_scheduler(
        tmp_db, repo, cfg, DummyDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
    )

    partial = [ToolDescriptor(name="living_status", toolset="living_hermes", description="status")]
    full = [
        ToolDescriptor(name="web_search", toolset="web", description="Search web"),
        ToolDescriptor(name="web_extract", toolset="web", description="Extract page"),
        ToolDescriptor(name="living_status", toolset="living_hermes", description="status"),
    ]
    provider_calls = 0
    tick_seen: list[int] = []
    first_done = threading.Event()
    second_done = threading.Event()

    def provider():
        nonlocal provider_calls
        provider_calls += 1
        return partial if provider_calls == 1 else full

    orig_wait = sched._stop_event.wait
    waits = 0

    def fast_wait(timeout=None):
        nonlocal waits
        waits += 1
        if waits == 1:
            # Simulate on_session_end saving the richer 3-tool snapshot between tick 1 and tick 2
            repo.save_capability_snapshot("fp-full", {t.name: t.toolset for t in full})
            first_done.set()
            return False
        sched._stop_event.set()
        second_done.set()
        return True

    def fake_run_tick(tools, **kwargs):
        tick_seen.append(len(tools))
        return {}

    monkeypatch.setattr(sched._stop_event, "wait", fast_wait)
    monkeypatch.setattr(sched, "run_tick", fake_run_tick)

    assert sched.start_background(provider, initial_delay_seconds=0.0) is True
    assert first_done.wait(3.0)
    assert second_done.wait(3.0)
    sched.stop_background(timeout=2.0)
    monkeypatch.setattr(sched._stop_event, "wait", orig_wait)

    assert provider_calls == 2
    assert tick_seen == [1, 3]


def test_background_scheduler_fast_retries_incomplete_cold_start_scan(
    tmp_db: DatabaseManager, repo: StorageRepository, monkeypatch
):
    import threading
    from living_hermes.capability_watcher.watcher import ToolDescriptor

    cfg = LivingHermesConfig(mode="live", tick_interval_seconds=10, capability_scan_interval_seconds=900)

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    sched = _build_scheduler(
        tmp_db, repo, cfg, DummyDecision(),
        investigator_fn=lambda p: InvestigationResult(signal_id=p["signal"].signal_id, topic="t", summary="s"),
    )

    partial = [ToolDescriptor(name="living_status", toolset="living_hermes", description="status")]
    full = [
        ToolDescriptor(name="web_search", toolset="web", description="Search web"),
        ToolDescriptor(name="web_extract", toolset="web", description="Extract page"),
    ]
    provider_calls = 0
    tick_seen: list[int] = []
    done = threading.Event()
    now_mono = [1000.0]

    def provider():
        nonlocal provider_calls
        provider_calls += 1
        return partial if provider_calls == 1 else full

    waits = 0

    def fast_wait(timeout=None):
        nonlocal waits
        waits += 1
        if waits == 1:
            # Advance only 61s — well below 900s capability_scan_interval_seconds
            now_mono[0] += 61.0
            return False
        sched._stop_event.set()
        done.set()
        return True

    monkeypatch.setattr(sched._stop_event, "wait", fast_wait)
    monkeypatch.setattr(sched, "run_tick", lambda tools, **kwargs: tick_seen.append(len(tools)) or {})
    monkeypatch.setattr("living_hermes.scheduler.time.monotonic", lambda: now_mono[0])

    assert sched.start_background(provider, initial_delay_seconds=0.0) is True
    assert done.wait(3.0)
    sched.stop_background(timeout=2.0)

    assert provider_calls == 2
    assert tick_seen == [1, 2]
