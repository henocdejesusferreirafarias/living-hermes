from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.agent_loop import (
    ReadOnlyAgentInvestigator,
    is_safe_readonly_call,
    is_safe_readonly_descriptor,
    select_readonly_tools,
)
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.memory_bridge.sweeper import MemorySweeper
from living_hermes.models import ChannelActivity, Gate1Decision, Gate2Decision, Signal
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.scheduler import LivingScheduler
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


def test_memory_sweeper_extracts_latent_loops_and_caches_unchanged_corpus(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    loops = OpenLoopManager(repo)
    llm_calls: list[str] = []
    corpus_state = {"text": "Usuário estuda para o concurso do DETRAN-MA e aguarda publicação do edital."}

    def fake_llm(prompt: str) -> str:
        llm_calls.append(prompt)
        return json.dumps({
            "loops": [
                {
                    "topic": "Edital Concurso DETRAN-MA",
                    "kind": "web_watch",
                    "summary": "Acompanhar se o edital do concurso DETRAN-MA foi publicado.",
                    "entities": ["DETRAN-MA", "edital"],
                    "due_at": None,
                }
            ]
        })

    sweeper = MemorySweeper(
        repo=repo,
        loops=loops,
        corpus_fn=lambda: corpus_state["text"],
        llm_complete_fn=fake_llm,
        interval_seconds=86400,
    )
    t0 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)

    created = sweeper.sweep(now=t0)
    assert len(created) == 1
    assert created[0].topic == "Edital Concurso DETRAN-MA"
    assert created[0].kind == "web_watch"
    assert len(llm_calls) == 1

    # Within 24h cooldown -> 0 LLM calls
    assert sweeper.sweep(now=t0 + timedelta(hours=3)) == []
    assert len(llm_calls) == 1

    # After 24h, same SHA-256 memory corpus -> 0 LLM calls
    assert sweeper.sweep(now=t0 + timedelta(hours=25)) == []
    assert len(llm_calls) == 1

    # After 24h again with NEW memory content -> runs 1 LLM call
    corpus_state["text"] += " Também planeja viagem para Lisboa em março."
    sweeper.sweep(now=t0 + timedelta(hours=50))
    assert len(llm_calls) == 2


def test_readonly_tool_guard_allows_safe_reads_and_blocks_writes():
    tools = [
        ToolDescriptor(name="web_search", toolset="web", description="Search the web"),
        ToolDescriptor(name="web_extract", toolset="web", description="Extract page content"),
        ToolDescriptor(name="session_search", toolset="sessions", description="Search past sessions"),
        ToolDescriptor(name="fact_store", toolset="holographic", description="Manage facts"),
        ToolDescriptor(name="terminal", toolset="terminal", description="Run shell commands"),
        ToolDescriptor(name="write_file", toolset="file", description="Write a file"),
        ToolDescriptor(name="schedule_cronjob", toolset="cron", description="Schedule cronjob"),
        ToolDescriptor(name="gmail_send_email", toolset="gmail", description="Send email"),
        ToolDescriptor(name="gmail_list_messages", toolset="gmail", description="List recent emails"),
        ToolDescriptor(name="living_status", toolset="living_hermes", description="Status"),
    ]

    selected = select_readonly_tools(tools)
    selected_names = {t.name for t in selected}
    assert {"web_search", "web_extract", "session_search", "fact_store", "gmail_list_messages"} <= selected_names
    assert not ({"terminal", "write_file", "schedule_cronjob", "gmail_send_email", "living_status"} & selected_names)
    assert is_safe_readonly_descriptor(ToolDescriptor(name="terminal", toolset="t", description="read status")) is False

    allowed = {t.name: t for t in selected}
    assert is_safe_readonly_call("web_search", {"query": "DETRAN-MA"}, allowed)[0] is True
    assert is_safe_readonly_call("fact_store", {"action": "search", "query": "DETRAN"}, allowed)[0] is True
    assert is_safe_readonly_call("fact_store", {"action": "forget", "fact_id": 1}, allowed)[0] is False
    assert is_safe_readonly_call("fact_store", {"action": "add", "content": "x"}, allowed)[0] is False
    assert is_safe_readonly_call("terminal", {"command": "ls"}, allowed)[0] is False


def test_readonly_agent_investigator_runs_web_search_and_blocks_mutating_attempts():
    invoked: list[tuple[str, dict]] = []
    step_num = {"i": 0}

    def fake_llm(prompt: str) -> str:
        step_num["i"] += 1
        if step_num["i"] == 1:
            # Model tries a forbidden write tool first -> must be blocked without invoking
            return json.dumps({
                "action": "call_tool",
                "tool": "terminal",
                "args": {"command": "rm -rf /"},
                "reason": "bad attempt",
            })
        if step_num["i"] == 2:
            # Model calls safe web_search
            return json.dumps({
                "action": "call_tool",
                "tool": "web_search",
                "args": {"query": "edital concurso DETRAN-MA 2026"},
                "reason": "Verificar se saiu o edital",
            })
        assert "blocked_by_readonly_guard" in prompt
        assert "Edital publicado no DOE" in prompt
        return json.dumps({
            "action": "final",
            "has_new_info": True,
            "topic": "Concurso DETRAN-MA",
            "summary": "Saiu o edital do DETRAN-MA hoje no Diário Oficial.",
            "facts": ["Edital publicado no DOE em 06/12/2026."],
            "links": [{"label": "Diário Oficial MA", "url": "https://diariooficial.ma.gov.br/detran"}],
            "unconfirmed_gaps": ["Valor da taxa de inscrição não confirmado."],
            "recommended_next_step": "Conferir requisitos e prazo de inscrição.",
            "has_deadline": True,
        })

    def fake_invoke(name: str, args: dict):
        invoked.append((name, args))
        return {"results": [{"title": "Edital publicado no DOE", "url": "https://diariooficial.ma.gov.br/detran"}]}

    tools = [
        ToolDescriptor(name="web_search", toolset="web", description="Search the web", parameters={"properties": {"query": {"type": "string"}}}),
        ToolDescriptor(name="terminal", toolset="terminal", description="Run shell"),
    ]
    agent = ReadOnlyAgentInvestigator(
        llm_complete_fn=fake_llm,
        tool_invoker_fn=fake_invoke,
        tools_provider_fn=lambda: tools,
    )
    sig = Signal(signal_id="due-1", source="open_loop", kind="loop_due", title="Edital DETRAN-MA", body="Checar edital")
    res = agent({"signal": sig, "matched_loops": [], "memory_context": "", "max_steps": 4})

    assert invoked == [("web_search", {"query": "edital concurso DETRAN-MA 2026"})]
    assert res.has_new_info is True
    assert res.steps_taken == 3
    assert "DETRAN-MA" in res.summary
    assert res.links[0]["url"] == "https://diariooficial.ma.gov.br/detran"


def test_e2e_memory_sweep_to_silent_web_check_then_proactive_alert(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    cfg = LivingHermesConfig(mode="live")
    t0 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="whatsapp:5598", platform="whatsapp", last_seen_at=t0))

    sent: list[dict] = []
    web_news = {"published": False}

    def fake_tool_invoker(name: str, args: dict):
        if name == "web_search":
            if not web_news["published"]:
                return {"results": [{"title": "Sem edital publicado ainda", "snippet": "Nenhuma novidade."}]}
            return {"results": [{"title": "Saiu edital DETRAN-MA!", "url": "https://detran.ma.gov.br/edital"}]}
        return {"ok": True}

    def fake_agent_llm(prompt: str) -> str:
        if '"tool_results_so_far": []' in prompt:
            return json.dumps({
                "action": "call_tool",
                "tool": "web_search",
                "args": {"query": "edital concurso DETRAN-MA"},
                "reason": "Checar novidade do edital",
            })
        if "Saiu edital DETRAN-MA!" in prompt:
            return json.dumps({
                "action": "final",
                "has_new_info": True,
                "topic": "Concurso DETRAN-MA",
                "summary": "O edital do DETRAN-MA acabou de ser publicado!",
                "facts": ["Publicado no portal oficial."],
                "links": [{"label": "Edital DETRAN-MA", "url": "https://detran.ma.gov.br/edital"}],
                "unconfirmed_gaps": [],
                "recommended_next_step": "Ler o edital e anotar datas de inscrição.",
                "next_check_at": (t0 + timedelta(days=3)).isoformat(),
            })
        return json.dumps({
            "action": "final",
            "has_new_info": False,
            "topic": "Concurso DETRAN-MA",
            "summary": "Sem novidade sobre o edital hoje.",
            "facts": [],
            "unconfirmed_gaps": ["Ainda sem previsão oficial."],
            "next_check_at": (t0 + timedelta(hours=24)).isoformat(),
        })

    def fake_sweep_llm(_prompt: str) -> str:
        return json.dumps({
            "loops": [{
                "topic": "Concurso DETRAN-MA",
                "kind": "web_watch",
                "summary": "Usuário tem interesse no concurso do DETRAN-MA.",
                "entities": ["DETRAN-MA"],
            }]
        })

    class DeferringGate1AndNotifyGate2:
        def evaluate_gate1(self, state):
            # Even when Gate 1 says defer on a due web_watch loop, scheduler must still run System 2 web check!
            return Gate1Decision(
                creates_or_updates_loop=False,
                loop_kind="web_watch",
                worth_investigating=False,
                relevance=0.5,
                urgency="defer",
            )

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=True, notification_value=0.92)

    tools = [ToolDescriptor(name="web_search", toolset="web", description="Search the web")]
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, lambda _q: "Interesse no concurso DETRAN-MA")
    sweeper = MemorySweeper(repo, loops, lambda: "Memória antiga: concurso DETRAN-MA", fake_sweep_llm)
    agent_step = ReadOnlyAgentInvestigator(fake_agent_llm, fake_tool_invoker, lambda: tools)
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", fake_tool_invoker)
    probe_runner = ProbeRunner(repo, fake_tool_invoker, compiler)
    bus = SignalBus(repo)
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, agent_step)
    executor = ActionExecutor(cfg, repo, fake_tool_invoker)
    router = OmnichannelRouter(cfg, repo, lambda cid, txt, btns: sent.append({"cid": cid, "txt": txt}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    sched = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, DeferringGate1AndNotifyGate2(), gate, investigator, executor, router, feedback,
        memory_sweeper=sweeper,
    )

    # Tick 1 (setup): MemorySweeper discovers DETRAN-MA loop from old memory
    r1 = sched.run_tick(tools, now=t0, force_rescan=True)
    assert r1["memory_swept_loops"] == ["Concurso DETRAN-MA"]
    assert len(sent) == 0

    # Tick 2 (5 min later): loop wakes up, System 2 searches web, finds NO news -> silent snooze (0 notifications)
    r2 = sched.run_tick(tools, now=t0 + timedelta(minutes=5))
    assert r2["signals_processed"] == 1
    assert r2["outcomes"][0]["status"] == "no_new_info"
    assert len(sent) == 0

    # Tick 3 (24h later): news drops! System 2 searches web, finds edital -> delivers WhatsApp alert
    web_news["published"] = True
    r3 = sched.run_tick(tools, now=t0 + timedelta(hours=24, minutes=10))
    assert r3["signals_processed"] == 1
    assert len(sent) == 1
    assert "edital do DETRAN-MA" in sent[0]["txt"]
    assert "https://detran.ma.gov.br/edital" in sent[0]["txt"]


def test_background_scheduler_propagates_contextvars_to_worker_thread(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    import contextvars
    import threading

    profile_var: contextvars.ContextVar[str] = contextvars.ContextVar("test_profile_scope", default="unset")
    observed: list[str] = []
    done = threading.Event()

    cfg = LivingHermesConfig(mode="shadow", tick_interval_seconds=10)
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, lambda _q: "")

    class DummyDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=False, relevance=0.1, urgency="ignore")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    def sweep_corpus() -> str:
        observed.append(profile_var.get())
        done.set()
        return ""

    sweeper = MemorySweeper(repo, loops, sweep_corpus, lambda _p: "{}")
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", lambda _n, _a: {})
    probe_runner = ProbeRunner(repo, lambda _n, _a: {}, compiler)
    bus = SignalBus(repo)
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, ReadOnlyAgentInvestigator(None, None))
    executor = ActionExecutor(cfg, repo, lambda _n, _a: {})
    router = OmnichannelRouter(cfg, repo, lambda *_a: True)
    feedback = FeedbackInterpreter(repo, loops, executor)

    sched = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, DummyDecision(), gate, investigator, executor, router, feedback,
        memory_sweeper=sweeper,
    )

    tok = profile_var.set("hermes-default-profile")
    try:
        sched.start_background(lambda: [], initial_delay_seconds=0.0)
        assert done.wait(timeout=3.0)
    finally:
        profile_var.reset(tok)
        sched.stop_background(timeout=2.0)

    assert observed and observed[0] == "hermes-default-profile"


def test_conversation_signal_keeps_full_current_turn_before_recent_context_and_cleans_reply_title(
    repo: StorageRepository,
):
    bus = SignalBus(repo)
    sig = bus.from_conversation_turn(
        channel_id="agent:main:whatsapp:dm:5598",
        platform="whatsapp",
        user_text=(
            '[Replying to your previous message: "⚠️ Cron \'HJ Soluções — métricas diárias\' failed: '
            'execution unverified"] Verifica o que houve com esse cron por favor'
        ),
        assistant_text="Já identifiquei o problema e corrigi o cron da HJ Soluções. Está validado e funcionando.",
        recent_context="U: Conversa anterior longa " + ("sobre outro assunto " * 25),
    )

    assert not sig.title.startswith("[Replying to")
    assert "Verifica o que houve com esse cron" in sig.title
    assert sig.body.startswith("Usuário:")
    assert "Já identifiquei o problema e corrigi o cron" in sig.body

    # ContextPacker default (4000 chars) must keep the quote, user message, AND Hermes's fix intact
    packer = ContextPacker()
    state = packer.pack_gate1(sig, matched_loops=[], user_card="Henoc", preferences=[])
    snippet = state["signal"]["snippet"]
    assert "HJ Soluções" in snippet
    assert "Já identifiquei o problema e corrigi o cron" in snippet
    assert len(json.dumps(state, ensure_ascii=False)) <= 4000


def test_system2_auto_resolves_completed_open_loop_silently(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    from living_hermes.models import OpenLoop

    cfg = LivingHermesConfig(mode="live")
    now = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    repo.touch_channel(ChannelActivity(channel_id="whatsapp:5598", platform="whatsapp", last_seen_at=now))
    repo.upsert_loop(
        OpenLoop(
            loop_id="loop-cron-fix",
            topic="Erro no cron HJ Soluções",
            kind="deadline",
            summary="Falha reportada no cron de métricas",
            entities=["HJ Soluções", "cron"],
            next_check_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(days=30),
            status="open",
        )
    )

    sent: list[dict] = []

    def fake_tool_invoker(name: str, args: dict):
        return {"sessions": [{"snippet": "Já corrigi o cron da HJ Soluções e validei."}]}

    def fake_agent_llm(prompt: str) -> str:
        if '"tool_results_so_far": []' in prompt:
            return json.dumps({
                "action": "call_tool",
                "tool": "session_search",
                "args": {"query": "cron HJ Soluções"},
                "reason": "Verificar se o erro do cron já foi resolvido",
            })
        return json.dumps({
            "action": "final",
            "has_new_info": False,
            "resolve_loop": True,
            "topic": "Erro no cron HJ Soluções",
            "summary": "Confirmado em sessão anterior que o cron já foi corrigido.",
            "facts": ["Cron corrigido e validado anteriormente."],
        })

    class InvestigateDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(
                creates_or_updates_loop=False,
                loop_kind="deadline",
                worth_investigating=True,
                relevance=0.8,
                urgency="investigate_now",
            )

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=True, notification_value=0.9)

    tools = [ToolDescriptor(name="session_search", toolset="sessions", description="Search past sessions")]
    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, lambda _q: "")
    agent_step = ReadOnlyAgentInvestigator(fake_agent_llm, fake_tool_invoker, lambda: tools)
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", fake_tool_invoker)
    probe_runner = ProbeRunner(repo, fake_tool_invoker, compiler)
    bus = SignalBus(repo)
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, agent_step)
    executor = ActionExecutor(cfg, repo, fake_tool_invoker)
    router = OmnichannelRouter(cfg, repo, lambda cid, txt, btns: sent.append({"cid": cid, "txt": txt}))
    feedback = FeedbackInterpreter(repo, loops, executor)

    sched = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, InvestigateDecision(), gate, investigator, executor, router, feedback,
    )

    res = sched.run_tick(tools, now=now)
    assert res["signals_processed"] == 1
    assert res["outcomes"][0]["status"] == "loop_resolved"
    assert sent == []
    updated = repo.get_loop("loop-cron-fix")
    assert updated is not None and updated.status == "resolved"


def test_short_acknowledgement_derives_clean_title_and_merges_sequential_turns(
    repo: StorageRepository,
):
    bus = SignalBus(repo)
    loops = OpenLoopManager(repo)
    t0 = datetime(2026, 12, 7, 2, 24, tzinfo=timezone.utc)

    # Turn 1: substantive opener
    s1 = bus.from_conversation_turn(
        channel_id="desktop:main",
        platform="desktop",
        user_text="Excelente! Todos os 20 aprovados e autorizados a receber apresentação.",
        assistant_text="Combinado. Vou preparar a apresentação comercial para os 20 contatos.",
        now=t0,
    )
    assert s1.metadata["is_short_continuation"] is False
    g1 = Gate1Decision(
        creates_or_updates_loop=True,
        loop_kind="event_prep",
        worth_investigating=False,
        relevance=0.8,
        urgency="defer",
    )
    lp1 = loops.create_or_update_from_signal(s1, g1, now=t0)

    # Turn 2 (3 min later, same channel & kind, different wording): must merge into lp1
    s2 = bus.from_conversation_turn(
        channel_id="desktop:main",
        platform="desktop",
        user_text="Sabe, e se incluíssemos na abordagem que o custo dessa solução é muito menor?",
        assistant_text="Ótima ideia! Vou incluir esse argumento de custo na abordagem.",
        now=t0 + timedelta(minutes=3),
    )
    lp2 = loops.create_or_update_from_signal(s2, g1, now=t0 + timedelta(minutes=3))
    assert lp2.loop_id == lp1.loop_id

    # Turn 3 (4 min later, short confirmation): must derive clean title AND merge into lp1
    s3 = bus.from_conversation_turn(
        channel_id="desktop:main",
        platform="desktop",
        user_text="gostei da ideia. Faremos isso.",
        assistant_text="Fechado! Incluí o comparativo de custo na proposta comercial.",
        now=t0 + timedelta(minutes=4),
    )
    assert s3.metadata["is_short_continuation"] is True
    assert s3.title != "gostei da ideia. Faremos isso."
    assert "comparativo de custo" in s3.title
    lp3 = loops.create_or_update_from_signal(s3, g1, now=t0 + timedelta(minutes=4))
    assert lp3.loop_id == lp1.loop_id

    # Turn 4 (bare "Perfeito" in a fresh channel with recent_context only): clean title from recent_context
    s4 = bus.from_conversation_turn(
        channel_id="whatsapp:5598",
        platform="whatsapp",
        user_text="Perfeito",
        assistant_text="Combinado!",
        recent_context="U: Quero acompanhar o edital do DETRAN-MA. | A: Posso monitorar o edital do DETRAN-MA para você.",
        now=t0 + timedelta(hours=2),
    )
    assert s4.metadata["is_short_continuation"] is True
    assert "DETRAN-MA" in s4.title
    lp4 = loops.create_or_update_from_signal(s4, g1, now=t0 + timedelta(hours=2))
    assert lp4.loop_id != lp1.loop_id

    assert len(repo.list_loops(status="open")) == 2


def test_router_last_active_cascades_to_whatsapp_when_desktop_session_refused(
    repo: StorageRepository,
):
    cfg = LivingHermesConfig(mode="live")
    t0 = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    # WhatsApp seen earlier; Desktop local session seen most recently
    repo.touch_channel(
        ChannelActivity(channel_id="agent:main:whatsapp:dm:5598", platform="whatsapp", last_seen_at=t0)
    )
    repo.touch_channel(
        ChannelActivity(
            channel_id="agent:main:local:dm:local-ephemeral-123",
            platform="desktop",
            last_seen_at=t0 + timedelta(minutes=10),
        )
    )

    attempts: list[str] = []

    def send_fn(cid: str, body: str, buttons):
        attempts.append(cid)
        if ":local:" in cid:
            return False  # gateway refuses closed desktop session
        return True

    router = OmnichannelRouter(cfg, repo, send_fn=send_fn)
    delivered = router.deliver(topic="Domínio", text="Alerta", urgent=True, now=t0 + timedelta(minutes=20))
    assert attempts == [
        "agent:main:local:dm:local-ephemeral-123",
        "agent:main:whatsapp:dm:5598",
    ]
    assert delivered == ["agent:main:whatsapp:dm:5598"]
    assert repo.get_budget("2026-12-07")["notifications_sent"] == 1


def test_router_strict_pinned_never_falls_back_to_desktop_and_loads_from_flat_config(
    repo: StorageRepository,
):
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("living_hermes_pinned_cfg", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class FlatCfgCtx:
        def get_config(self, key, default=None):
            return {
                "mode": "live",
                "routing_strategy": "pinned",
                "pinned_channel": "agent:main:whatsapp:dm:559888103530",
            }.get(key, default)

    cfg = mod._load_config(FlatCfgCtx())
    assert cfg.delivery.routing_strategy == "pinned"
    assert cfg.delivery.pinned_channel == "agent:main:whatsapp:dm:559888103530"

    t0 = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    repo.touch_channel(
        ChannelActivity(channel_id="agent:main:local:dm:desktop-live", platform="desktop", last_seen_at=t0)
    )
    attempts: list[str] = []

    def fail_send(cid: str, body: str, buttons):
        attempts.append(cid)
        return False

    router = OmnichannelRouter(cfg, repo, send_fn=fail_send)
    delivered = router.deliver(topic="Teste", text="Oi", urgent=True, now=t0)
    assert attempts == ["agent:main:whatsapp:dm:559888103530"]
    assert delivered == []


def test_match_top_k_ignores_unrelated_loops_with_zero_overlap(repo: StorageRepository):
    from living_hermes.models import OpenLoop

    now = datetime(2026, 12, 8, 0, 26, tzinfo=timezone.utc)
    repo.upsert_loop(
        OpenLoop(
            loop_id="loop-cron",
            topic="Cron HJ Soluções métricas diárias",
            kind="deadline",
            summary="Erro no cron de prospecção",
            entities=["HJ Soluções", "cron"],
            due_at=now + timedelta(hours=2),
            status="open",
        )
    )
    loops = OpenLoopManager(repo)
    spotify_sig = Signal(
        signal_id="sig-spot-1",
        source="probe:gmail",
        kind="email",
        actor="Spotify <no-reply@spotify.com>",
        title="Novo login no Spotify",
        body="Detectamos um novo login na sua conta do Spotify.",
        entities=["spotify.com"],
        created_at=now,
    )
    assert loops.match_top_k(spotify_sig, k=5, now=now) == []


def test_coalesce_spotify_login_and_otp_and_filter_standalone_otp(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    from living_hermes.scheduler import _coalesce_probe_signals, _is_standalone_otp_signal

    now = datetime(2026, 12, 8, 0, 26, tzinfo=timezone.utc)
    otp_sig = Signal(
        signal_id="sig-otp",
        source="probe:gmail",
        kind="email",
        actor="Spotify <no-reply@alerts.spotify.com>",
        title="447206 – Seu código de login do Spotify",
        body="Use este código de login de uso único em até 20 minutos.",
        entities=["alerts.spotify.com"],
        created_at=now,
    )
    login_sig = Signal(
        signal_id="sig-login",
        source="probe:gmail",
        kind="email",
        actor="Spotify <no-reply@spotify.com>",
        title="Novo login no Spotify",
        body="Detectamos um novo login no Brasil às 21h24.",
        entities=["spotify.com"],
        created_at=now,
    )

    assert _is_standalone_otp_signal(otp_sig) is True
    assert _is_standalone_otp_signal(login_sig) is False

    # When both arrive in the same tick, coalesce into 1 signal led by the real login alert
    coalesced = _coalesce_probe_signals([otp_sig, login_sig])
    assert len(coalesced) == 1
    assert coalesced[0].title.startswith("Novo login no Spotify")
    assert "+1 relacionado" in coalesced[0].title
    assert "447206" in coalesced[0].body
    assert _is_standalone_otp_signal(coalesced[0]) is False

    # Standalone OTP in scheduler.process_signal must be skipped with 0 Jev calls
    cfg = LivingHermesConfig(mode="live")
    jev_calls = {"n": 0}

    class CountingDecision:
        def evaluate_gate1(self, state):
            jev_calls["n"] += 1
            return Gate1Decision(creates_or_updates_loop=False, worth_investigating=True, relevance=0.9, urgency="urgent_interrupt")

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=True, notification_value=0.9)

    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, lambda _q: "")
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", lambda _n, _a: {})
    probe_runner = ProbeRunner(repo, lambda _n, _a: {}, compiler)
    bus = SignalBus(repo)
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, ReadOnlyAgentInvestigator(None, None))
    executor = ActionExecutor(cfg, repo, lambda _n, _a: {})
    router = OmnichannelRouter(cfg, repo, lambda *_a: True)
    feedback = FeedbackInterpreter(repo, loops, executor)

    sched = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, CountingDecision(), gate, investigator, executor, router, feedback,
    )
    out = sched.process_signal(otp_sig, now=now)
    assert out["status"] == "ignore_otp"
    assert jev_calls["n"] == 0


def test_stale_non_watch_loop_auto_expires_after_two_deferred_checks(
    tmp_db: DatabaseManager,
    repo: StorageRepository,
):
    from living_hermes.models import OpenLoop

    cfg = LivingHermesConfig(mode="live")
    t0 = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    repo.upsert_loop(
        OpenLoop(
            loop_id="loop-stale-1",
            topic="Perfeito",
            kind="follow_up",
            summary="Turno antigo sem pendência real",
            next_check_at=t0 - timedelta(minutes=5),
            expires_at=t0 + timedelta(days=90),
            status="open",
            check_count=1,
        )
    )

    class DeferDecision:
        def evaluate_gate1(self, state):
            return Gate1Decision(
                creates_or_updates_loop=False,
                loop_kind="follow_up",
                worth_investigating=False,
                relevance=0.3,
                urgency="defer",
            )

        def evaluate_gate2(self, state):
            return Gate2Decision(should_notify_now=False, notification_value=0.1)

    loops = OpenLoopManager(repo)
    memory = MemoryBridge(repo, lambda _q: "")
    watcher = CapabilityWatcher(repo, cfg)
    compiler = ProbeCompiler(repo, lambda _p: "{}", lambda _n, _a: {})
    probe_runner = ProbeRunner(repo, lambda _n, _a: {}, compiler)
    bus = SignalBus(repo)
    packer = ContextPacker(cfg.jev.max_state_chars)
    gate = PolicyGate(cfg)
    investigator = HermesInvestigator(cfg, repo, memory, ReadOnlyAgentInvestigator(None, None))
    executor = ActionExecutor(cfg, repo, lambda _n, _a: {})
    router = OmnichannelRouter(cfg, repo, lambda *_a: True)
    feedback = FeedbackInterpreter(repo, loops, executor)

    sched = LivingScheduler(
        cfg, tmp_db, repo, watcher, compiler, probe_runner, bus, loops,
        memory, packer, DeferDecision(), gate, investigator, executor, router, feedback,
    )

    res = sched.run_tick([], now=t0)
    assert res["signals_processed"] == 1
    assert res["outcomes"][0]["status"] == "loop_expired_stale"
    updated = repo.get_loop("loop-stale-1")
    assert updated is not None and updated.status == "expired"


def test_select_readonly_tools_prioritizes_x_search_and_diversifies_families():
    tools = [
        ToolDescriptor(name="web_search", toolset="web", description="Search the web"),
        ToolDescriptor(name="web_extract", toolset="web", description="Extract page"),
        ToolDescriptor(name="x_search", toolset="x_search", description="Search X posts"),
        ToolDescriptor(name="a2a_list", toolset="a2a", description="List agents"),
        ToolDescriptor(name="whiteboard_list", toolset="whiteboard", description="List boards"),
    ] + [
        ToolDescriptor(
            name=f"composio::gmail::acct1::GMAIL_GET_ITEM_{i:02d}",
            toolset="composio:gmail:acct1",
            description="Get gmail item",
        )
        for i in range(25)
    ]

    selected = select_readonly_tools(tools, max_tools=10)
    names = [t.name for t in selected]
    assert names[:3] == ["web_search", "web_extract", "x_search"]
    assert "a2a_list" in names
    assert "whiteboard_list" in names
    assert len(selected) == 10
