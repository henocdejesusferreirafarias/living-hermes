# tests/test_omnichannel_delivery.py
from __future__ import annotations

from datetime import datetime, timezone

from living_hermes.config import LivingHermesConfig
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ChannelActivity, OpenLoop, PendingApproval
from living_hermes.storage.repositories import StorageRepository


def test_omnichannel_router_delivers_to_last_active_and_degrades_buttons(repo: StorageRepository):
    sent: list[dict] = []

    def fake_send(channel_id: str, text: str, buttons: list[dict] | None = None):
        sent.append({"channel_id": channel_id, "text": text, "buttons": buttons})

    t1 = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="telegram:10", platform="telegram", last_seen_at=t1, supports_buttons=True))
    repo.touch_channel(ChannelActivity(channel_id="whatsapp:55", platform="whatsapp", last_seen_at=t2, supports_buttons=False))

    cfg = LivingHermesConfig(mode="live")
    router = OmnichannelRouter(cfg, repo, send_fn=fake_send)

    approval = PendingApproval(
        approval_id="apr-1",
        category="draft_reply",
        tool_name="gmail_create_draft",
        args={"to": "suporte@greenn.com"},
        summary="Criar rascunho de migração xGrow",
        jev_confidence=0.84,
        channel_id="whatsapp:55",
    )
    delivered = router.deliver("xGrow encerra em 18/12", "Resumo da xGrow.", approval=approval, now=t2)
    assert delivered == ["whatsapp:55"]
    assert sent[0]["buttons"] is None
    assert "pode fazer" in sent[0]["text"].lower()


def test_approval_requires_delivery_channel_and_id(repo: StorageRepository):
    executed: list[str] = []
    cfg = LivingHermesConfig(mode="live")
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, tool_invoker_fn=lambda name, args: executed.append(name) or "done")
    fb = FeedbackInterpreter(repo, loops, executor)

    # Neither an unrelated channel nor a bare confirmation can approve.
    repo.save_approval(
        PendingApproval(
            approval_id="apr-9",
            category="draft_reply",
            tool_name="gmail_create_draft",
            args={"to": "suporte@greenn.com"},
            summary="Pedir migração xGrow",
            jev_confidence=0.88,
            channel_id="telegram:10",
        )
    )
    reply = fb.handle_user_message("whatsapp:55", "whatsapp", "pode fazer")
    assert reply is None
    fb.handle_user_message("whatsapp:55", "whatsapp", "pode fazer apr-9")
    fb.handle_user_message("telegram:10", "telegram", "pode fazer")
    assert executed == []
    fb.handle_user_message("telegram:10", "telegram", "pode fazer apr-9")
    assert executed == ["gmail_create_draft"]
    assert repo.get_approval("apr-9").status == "approved"

    # Mute from Discord applies globally
    repo.upsert_loop(OpenLoop(loop_id="lp-1", topic="Promoção Hostinger", origin_channel="discord:7", kind="follow_up", summary="Promo"))
    mute_reply = fb.handle_user_message("discord:7", "discord", "não avisa mais disso")
    assert mute_reply is not None
    assert len(repo.list_preferences()) == 1


def test_omnichannel_router_quiet_hours_shadow_buttons_and_caps(repo: StorageRepository):
    sent: list[dict] = []

    def fake_send(channel_id: str, text: str, buttons: list[dict] | None = None):
        sent.append({"channel_id": channel_id, "text": text, "buttons": buttons})

    # 03:00 UTC is 00:00 America/Sao_Paulo (or 03:00 fallback) -> inside quiet hours 22:30..07:30
    quiet_now = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
    day_now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="telegram:10", platform="telegram", last_seen_at=day_now, supports_buttons=True))

    cfg = LivingHermesConfig(mode="live")
    cfg.budgets.max_notifications_per_day = 1
    cfg.budgets.urgent_reserved_quota = 1
    router = OmnichannelRouter(cfg, repo, send_fn=fake_send)

    assert router.is_quiet_hours(quiet_now) is True
    assert router.is_quiet_hours(day_now) is False
    assert router.deliver("Topic A", "Non-urgent during quiet", urgent=False, now=quiet_now) == []
    assert router.deliver("Topic A", "Urgent during quiet", urgent=True, now=quiet_now) == ["telegram:10"]

    # Daily cap reached (1/1 regular used), non-urgent blocked, urgent uses reserved quota (+1)
    assert router.deliver("Topic B", "Regular blocked", urgent=False, now=day_now) == []
    assert router.deliver("Topic B", "Urgent uses reserved", urgent=True, now=day_now) == ["telegram:10"]
    assert router.deliver("Topic C", "Second urgent blocked", urgent=True, now=day_now) == []

    # Buttons attached when supports_buttons=True
    cfg2 = LivingHermesConfig(mode="live")
    router2 = OmnichannelRouter(cfg2, repo, send_fn=fake_send)
    apr = PendingApproval(
        approval_id="apr-btn",
        category="draft_reply",
        tool_name="gmail_create_draft",
        summary="Rascunho",
        jev_confidence=0.9,
        channel_id="telegram:10",
    )
    day_next = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    delivered = router2.deliver("Buttons", "Msg", approval=apr, now=day_next)
    assert delivered == ["telegram:10"]
    assert sent[-1]["buttons"] == [
        {"label": "Aprovar", "callback": "/living approve apr-btn"},
        {"label": "Cancelar", "callback": "/living reject apr-btn"},
    ]

    # Shadow mode logs shadow_events instead of sending
    shadow_cfg = LivingHermesConfig(mode="shadow")
    shadow_router = OmnichannelRouter(shadow_cfg, repo, send_fn=fake_send)
    before_count = len(sent)
    assert shadow_router.deliver("Shadow Topic", "Shadow body", now=day_next) == []
    assert len(sent) == before_count
    assert len(repo.list_shadow_events()) == 1


def test_feedback_interpreter_reject_resolve_and_autonomy_upgrade(repo: StorageRepository):
    cfg = LivingHermesConfig(mode="live")
    loops = OpenLoopManager(repo)
    executor = ActionExecutor(cfg, repo, tool_invoker_fn=lambda name, args: "ok")
    fb = FeedbackInterpreter(repo, loops, executor)

    repo.save_approval(
        PendingApproval(
            approval_id="apr-rej",
            category="draft_reply",
            tool_name="gmail_create_draft",
            summary="Cancelar teste",
            jev_confidence=0.8,
            channel_id="telegram:10",
        )
    )
    assert fb.handle_user_message("slack:1", "slack", "cancelar apr-rej") != "Ação apr-rej cancelada."
    assert fb.handle_user_message("telegram:10", "telegram", "cancelar apr-rej") == "Ação apr-rej cancelada."
    assert repo.get_approval("apr-rej").status == "rejected"

    repo.upsert_loop(OpenLoop(loop_id="lp-res", origin_channel="whatsapp:55", topic="Pagar boleto", kind="deadline", summary="Boleto"))
    res_reply = fb.handle_user_message("whatsapp:55", "whatsapp", "já resolvi")
    assert res_reply is not None and "Pagar boleto" in res_reply
    assert repo.get_loop("lp-res").status == "resolved"

    up_reply = fb.handle_user_message("telegram:10", "telegram", "pode fazer sozinho da próxima")
    assert up_reply is not None
    assert repo.list_preferences()[0].rule_type == "autonomy_hint"


def test_living_scheduler_run_tick_and_ingest_conversation(tmp_db, repo: StorageRepository):
    import json
    from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
    from living_hermes.decision.context_packer import ContextPacker
    from living_hermes.decision.fallback_engine import FallbackDecisionEngine
    from living_hermes.decision.policy_gate import PolicyGate
    from living_hermes.investigator.runner import HermesInvestigator
    from living_hermes.memory_bridge.bridge import MemoryBridge
    from living_hermes.models import InvestigationResult
    from living_hermes.probes.compiler import ProbeCompiler
    from living_hermes.probes.runner import ProbeRunner
    from living_hermes.scheduler import LivingScheduler
    from living_hermes.signals.bus import SignalBus

    sent: list[dict] = []
    cfg = LivingHermesConfig(mode="live")
    watcher = CapabilityWatcher(repo, cfg)
    recipe_json = json.dumps({
        "probe_id": "probe-gmail",
        "tool_name": "gmail_list_messages",
        "source_kind": "email",
        "args_template": {"limit": 5},
        "items_path": "messages",
        "field_map": {"id": "id", "title": "subject", "body": "snippet", "actor": "from"},
        "cursor_strategy": "timestamp",
        "poll_interval_seconds": 300,
    })

    def tool_invoker(name: str, args: dict):
        if name == "gmail_list_messages":
            return {
                "messages": [
                    {
                        "id": "m1",
                        "subject": "Urgente: xGrow encerra em 18/12",
                        "snippet": "Migração necessária",
                        "from": "suporte@xgrow.com",
                    }
                ]
            }
        return "done"

    compiler = ProbeCompiler(repo, llm_complete_fn=lambda _: recipe_json, tool_invoker_fn=tool_invoker)
    probe_runner = ProbeRunner(repo, tool_invoker_fn=tool_invoker, compiler=compiler)
    signal_bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    memory_bridge = MemoryBridge(repo, memory_reader_fn=lambda q: "Henoc uses Gmail and Telegram")
    packer = ContextPacker(max_state_chars=cfg.jev.max_state_chars)
    engine = FallbackDecisionEngine()
    policy_gate = PolicyGate(cfg)
    investigator = HermesInvestigator(
        cfg,
        repo,
        memory_bridge,
        agent_step_fn=lambda ctx: InvestigationResult(
            signal_id=ctx["signal"].signal_id,
            topic=ctx["signal"].title,
            summary="A plataforma xGrow encerra em 18/12.",
            facts=["Prazo confirmado: 18/12."],
            has_deadline=True,
            steps_taken=1,
        ),
    )
    executor = ActionExecutor(cfg, repo, tool_invoker_fn=tool_invoker)
    router = OmnichannelRouter(cfg, repo, send_fn=lambda cid, txt, btns=None: sent.append({"cid": cid, "txt": txt, "btns": btns}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    scheduler = LivingScheduler(
        config=cfg,
        db=tmp_db,
        repo=repo,
        watcher=watcher,
        compiler=compiler,
        probe_runner=probe_runner,
        signal_bus=signal_bus,
        loops=loops,
        memory_bridge=memory_bridge,
        packer=packer,
        decision_engine=engine,
        policy_gate=policy_gate,
        investigator=investigator,
        executor=executor,
        router=router,
        feedback=feedback,
    )

    t_day = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    # Touch a channel via conversation ingestion
    conv_res = scheduler.ingest_conversation("telegram:10", "telegram", "oi tudo bem", supports_buttons=True, now=t_day)
    assert conv_res["handled_as_feedback"] is False

    tools = [ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails")]
    tick_res = scheduler.run_tick(tools, now=t_day)
    assert tick_res["capabilities_changed"] is True
    assert tick_res["compiled_probes"] == ["probe-gmail"]
    assert tick_res["signals_processed"] == 1
    assert tick_res["outcomes"][0]["delivered_to"] == ["telegram:10"]
    assert len(sent) == 1

    # Paused config skips tick
    cfg.paused = True
    assert scheduler.run_tick(tools, now=t_day) == {"skipped": "paused"}
    cfg.paused = False

    # Held lease skips tick
    assert tmp_db.acquire_lease("other-worker", ttl_seconds=60, now=t_day) is True
    assert scheduler.run_tick(tools, now=t_day, owner="living-scheduler") == {"skipped": "lease_held"}

