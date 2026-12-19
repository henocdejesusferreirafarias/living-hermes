# tests/test_e2e_proactive_scenarios.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.jev_engine import JevDecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ChannelActivity, InvestigationResult, Signal
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


class ScenarioJevClient:
    def system_one(self, state: dict, questions: dict):
        if "creates_or_updates_loop" in questions:
            return {
                "creates_or_updates_loop": {"value": True, "probability": 0.95},
                "loop_kind": {"value": "event_prep", "probability": 0.93},
                "worth_investigating": {"value": True, "probability": 0.96},
                "relevance": {"value": 0.95},
                "urgency": {"value": "investigate_now", "probability": 0.92},
            }
        return {
            "should_notify_now": {"value": True, "probability": 0.94},
            "notification_value": {"value": 0.95},
            "action_risk": {"value": "read_only", "probability": 0.99},
            "auto_execute_safe": {"value": False, "probability": 0.0},
        }


def test_proactive_cinema_and_detran_end_to_end(tmp_db: DatabaseManager, repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    delivered: list[dict] = []

    repo.touch_channel(ChannelActivity(channel_id="telegram:henoc", platform="telegram", last_seen_at=now, supports_buttons=True))

    def fake_probe_llm(prompt: str) -> str:
        return json.dumps({
            "probe_id": "probe-gmail",
            "tool_name": "gmail_list_messages",
            "source_kind": "email",
            "args_template": {},
            "items_path": "messages",
            "field_map": {"id": "id", "title": "subject", "body": "snippet", "actor": "from", "timestamp": "date"},
            "cursor_strategy": "timestamp",
            "poll_interval_seconds": 300,
        })

    def fake_tool(name: str, args: dict):
        return {
            "messages": [
                {
                    "id": "cine-1",
                    "subject": "Ingresso confirmado 16/12 - São José de Ribamar",
                    "snippet": "Sessão 18h30 no Shopping Pátio Norte.",
                    "from": "ingressos@cine.com.br",
                    "date": "2026-12-06T14:50:00Z",
                }
            ]
        }

    def fake_investigator(ctx: dict) -> InvestigationResult:
        sig = ctx["signal"]
        assert "São Bento-MA" in ctx["memory_context"]
        return InvestigationResult(
            signal_id=sig.signal_id,
            topic=sig.title,
            summary="Henoc, se você ainda não combinou a volta do cinema no dia 16/12, a sessão das 18h30 termina depois das 21h e o último ônibus para São Bento sai às 20h30.",
            facts=["Último ferry sentido Cujupe sai às 20h; o das 22h30 é no sentido contrário."],
            unconfirmed_gaps=["Não achei saída extra confirmada."],
            recommended_next_step="Combinar carona pela estrada ou ônibus da manhã do dia 17 (a partir de R$ 82).",
            next_check_at=now + timedelta(days=5),
        )

    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, fake_probe_llm, fake_tool)
    probe_runner = ProbeRunner(repo, fake_tool, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, memory_reader_fn=lambda q: "Henoc mora em São Bento-MA. Projetos: HJ Soluções e PAES.")
    packer = ContextPacker(cfg.jev.max_state_chars)
    jev = JevDecisionEngine(cfg.jev, client_factory=lambda: ScenarioJevClient())
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, fake_investigator)
    executor = ActionExecutor(cfg, repo, fake_tool)
    router = OmnichannelRouter(cfg, repo, send_fn=lambda cid, txt, btns: delivered.append({"cid": cid, "txt": txt}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, jev, gate, investigator, executor, router, feedback,
    )

    # Tick 1: discovers gmail tool, compiles probe, reads cinema email (zero-LLM after compile),
    # cross-references São Bento-MA from Hermes memory, delivers proactive alert to Telegram!
    gmail_tool = ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails")
    res = scheduler.run_tick([gmail_tool], now=now)

    assert res["compiled_probes"] == ["probe-gmail"]
    assert res["signals_processed"] == 1
    assert len(delivered) == 1
    assert delivered[0]["cid"] == "telegram:henoc"
    assert "20h30" in delivered[0]["txt"]
    assert "Não achei saída extra confirmada" in delivered[0]["txt"]
    assert "11/12" in delivered[0]["txt"]  # self-follow-up scheduled 5 days later


class ContradictoryUrgentJevClient:
    """Simulates Gate 1 returning urgency=urgent_interrupt with worth_investigating=False."""

    def system_one(self, state: dict, questions: dict):
        if "creates_or_updates_loop" in questions:
            return {
                "creates_or_updates_loop": {"value": True, "probability": 0.53},
                "loop_kind": {"value": "web_watch", "probability": 0.53},
                "worth_investigating": {"value": False, "probability": 0.47},
                "relevance": {"value": 0.5625},
                "urgency": {"value": "urgent_interrupt", "probability": 0.53},
            }
        return {
            "should_notify_now": {"value": True, "probability": 0.91},
            "notification_value": {"value": 0.88},
            "action_risk": {"value": "read_only", "probability": 0.99},
            "auto_execute_safe": {"value": False, "probability": 0.0},
        }


def test_urgent_interrupt_is_not_dropped_when_worth_investigating_is_false(
    tmp_db: DatabaseManager, repo: StorageRepository
):
    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 19, 7, 26, tzinfo=timezone.utc)
    delivered: list[dict] = []
    investigated: list[dict] = []

    repo.touch_channel(ChannelActivity(channel_id="whatsapp:henoc", platform="whatsapp", last_seen_at=now, supports_buttons=False))

    def fake_investigator(ctx: dict) -> InvestigationResult:
        sig = ctx["signal"]
        investigated.append(ctx)
        return InvestigationResult(
            signal_id=sig.signal_id,
            topic=sig.title,
            summary="Reset do Codex anunciado para hoje até 21h (Fortaleza).",
            facts=["Post de thsottiaux em 19/12/2026 às 02h41 (Fortaleza)."],
            unconfirmed_gaps=[],
            recommended_next_step="Aproveitar a cota antes do reset.",
            next_check_at=now + timedelta(hours=12),
        )

    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", lambda _n, _a: {})
    probe_runner = ProbeRunner(repo, lambda _n, _a: {}, compiler)
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, memory_reader_fn=lambda _q: "Henoc acompanha resets do Codex.")
    packer = ContextPacker(cfg.jev.max_state_chars)
    jev = JevDecisionEngine(cfg.jev, client_factory=lambda: ContradictoryUrgentJevClient())
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, fake_investigator)
    executor = ActionExecutor(cfg, repo, lambda _n, _a: {})
    router = OmnichannelRouter(cfg, repo, send_fn=lambda cid, txt, btns: delivered.append({"cid": cid, "txt": txt}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, jev, gate, investigator, executor, router, feedback,
    )

    sig = Signal(
        signal_id="sig-codex-urgent-test",
        source="probe:codex-resets",
        kind="feed",
        title="Codex: reset agendado",
        body="Reset anunciado para hoje até 21h (Fortaleza).",
        actor="thsottiaux",
        url="https://x.com/thsottiaux/status/2134162240869916889",
        created_at=now,
    )
    res = scheduler.process_signal(sig, now=now)

    assert len(investigated) == 1
    assert len(delivered) == 1
    assert delivered[0]["cid"] == "whatsapp:henoc"
    assert res["status"] == "processed"
