# tests/test_investigator.py
from __future__ import annotations

from datetime import datetime, timezone

from living_hermes.config import LivingHermesConfig
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_proactive_message
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import ActionProposal, InvestigationResult, Signal
from living_hermes.storage.repositories import StorageRepository


def test_proactive_formatter_renders_facts_honest_gaps_links_and_followup():
    res = InvestigationResult(
        signal_id="sig-1",
        topic="Renovação hjsolucoes.cloud",
        summary="hjsolucoes.cloud vence em 02/01, mas a Hostinger orienta desligar auto-renovação 27 dias antes (04/12).",
        facts=["DNS já aponta para a Cloudflare (US$ 20,20 vs R$ 136,08 na Hostinger)."],
        links=[{"label": "Hostinger", "url": "https://hostinger.com/policy"}],
        unconfirmed_gaps=["Não consegui confirmar se a renovação automática está ligada na sua conta."],
        recommended_next_step="Conferir em hPanel -> Faturamento -> Assinaturas.",
        next_check_at=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc),
    )
    msg = render_proactive_message(res)
    assert "02/01" in msg
    assert "Não consegui confirmar" in msg
    assert "21/12" in msg
    assert "https://hostinger.com/policy" in msg


def test_investigator_enforces_daily_budget_and_pulls_memory(repo: StorageRepository):
    cfg = LivingHermesConfig()
    cfg.budgets.max_investigations_per_day = 1
    memory = MemoryBridge(repo, memory_reader_fn=lambda q: "Mora em São Bento-MA.")

    seen_prompts: list[dict] = []

    def fake_agent(context: dict) -> InvestigationResult:
        seen_prompts.append(context)
        return InvestigationResult(
            signal_id=context["signal"].signal_id,
            topic="Cinema 16/12",
            summary="Último ônibus para São Bento sai às 20h30 e a sessão acaba depois das 21h.",
            facts=["Último ferry para Cujupe sai às 20h."],
            unconfirmed_gaps=["Não achei saída extra confirmada."],
            steps_taken=2,
        )

    inv = HermesInvestigator(cfg, repo, memory, agent_step_fn=fake_agent)
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    sig = Signal(signal_id="s1", source="probe:gmail", kind="email", title="Ingresso cinema 16/12")

    r1 = inv.investigate(sig, matched_loops=[], now=now)
    assert r1 is not None
    assert "São Bento-MA" in seen_prompts[0]["memory_context"]

    # Budget exhausted for normal signal
    r2 = inv.investigate(sig, matched_loops=[], now=now)
    assert r2 is None


def test_executor_writes_immutable_audit_log_and_blocks_in_shadow(repo: StorageRepository):
    executed: list[tuple[str, dict]] = []

    def tool_fn(name: str, args: dict):
        executed.append((name, args))
        return {"ok": True, "id": "draft-7"}

    proposal = ActionProposal(category="draft_reply", tool_name="gmail_create_draft", target="a@b.com", args={"to": "a@b.com"})

    # Shadow mode logs shadow_logged without calling tool
    rec_shadow = ActionExecutor(LivingHermesConfig(mode="shadow"), repo, tool_fn).execute(proposal, jev_confidence=0.95)
    assert rec_shadow.outcome == "shadow_logged"
    assert executed == []

    # Live mode executes and audits
    rec_live = ActionExecutor(LivingHermesConfig(mode="live"), repo, tool_fn).execute(proposal, jev_confidence=0.95)
    assert rec_live.outcome == "executed"
    assert len(executed) == 1
    assert len(repo.list_audit_log()) == 2
