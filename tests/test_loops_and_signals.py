# tests/test_loops_and_signals.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.models import Gate1Decision, Signal
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.repositories import StorageRepository


def test_open_loop_can_spawn_from_email_signal_and_match_top_k(repo: StorageRepository):
    now = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)
    loops = OpenLoopManager(repo)

    cinema_email = Signal(
        signal_id="sig-cine-1",
        source="probe:gmail",
        kind="email",
        actor="ingresso@cinema.com",
        title="Confirmação Ingresso 16/12 - São José de Ribamar",
        body="Sessão às 18h30 no Shopping Pátio Norte.",
        entities=["16/12", "São José de Ribamar"],
        created_at=now,
    )
    dec = Gate1Decision(
        creates_or_updates_loop=True,
        loop_kind="event_prep",
        worth_investigating=True,
        relevance=0.92,
        urgency="investigate_now",
    )
    created = loops.create_or_update_from_signal(
        cinema_email, dec, due_at=now + timedelta(days=10), next_check_at=now + timedelta(days=7)
    )
    assert created.origin_source == "probe:gmail"
    assert created.kind == "event_prep"

    # Unrelated loop
    other_sig = Signal(
        signal_id="sig-detran",
        source="conversation",
        kind="conversation",
        channel_id="telegram:1",
        title="Concurso DETRAN-MA",
        body="Aguardando sair edital do DETRAN-MA",
        entities=["DETRAN-MA"],
        created_at=now,
    )
    loops.create_or_update_from_signal(
        other_sig,
        Gate1Decision(
            creates_or_updates_loop=True,
            loop_kind="web_watch",
            worth_investigating=False,
            relevance=0.7,
            urgency="defer",
        ),
        next_check_at=now - timedelta(minutes=5),
    )

    # Top-K matching prioritizes DETRAN-MA for a DETRAN signal
    query_sig = Signal(
        signal_id="sig-q",
        source="conversation",
        kind="conversation",
        title="Saiu algo do DETRAN-MA?",
        entities=["DETRAN-MA"],
    )
    matched = loops.match_top_k(query_sig, k=1)
    assert len(matched) == 1
    assert "DETRAN-MA" in matched[0].topic

    # Due loops detection
    due = loops.get_due_loops(now=now)
    assert len(due) == 1
    assert "DETRAN-MA" in due[0].topic


def test_signal_bus_normalizes_conversation_across_channels(repo: StorageRepository):
    bus = SignalBus(repo)
    sig = bus.from_conversation_turn(
        channel_id="discord:999",
        platform="discord",
        user_text="Estou esperando o dólar baixar pra renovar hjsolucoes.cloud",
        assistant_text="Anotado, vamos acompanhar.",
    )
    assert sig.kind == "conversation"
    assert sig.channel_id == "discord:999"
    assert "hjsolucoes.cloud" in sig.entities


def test_memory_bridge_caches_user_card_within_250_chars(repo: StorageRepository):
    reads = 0
    memory_blob = "Usuário Henoc mora em São Bento-MA. Trabalha com HJ Soluções e produto PAES. Estudando para concursos no Maranhão."

    def reader(query: str = "") -> str:
        nonlocal reads
        reads += 1
        return memory_blob * 5  # intentionally huge to test strict truncation

    bridge = MemoryBridge(repo=repo, memory_reader_fn=reader)
    card1 = bridge.get_user_card(max_chars=250)
    card2 = bridge.get_user_card(max_chars=250)
    assert len(card1) <= 250
    assert card1 == card2
    assert "São Bento-MA" in card1
    # Reader still checked for hash drift, summarizer/card stays cached
    assert reads == 2


def test_create_or_update_merges_without_urgency_bias_and_keeps_newest_summary_tail(repo: StorageRepository):
    now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    loops = OpenLoopManager(repo)
    dec = Gate1Decision(
        creates_or_updates_loop=True,
        loop_kind="follow_up",
        worth_investigating=True,
        relevance=0.8,
        urgency="defer",
    )

    target = loops.create_or_update_from_signal(
        Signal(
            signal_id="sig-domain",
            source="conversation",
            kind="conversation",
            title="Renovação domínio",
            body="Acompanhar renovação anual.",
            entities=["hjsolucoes.cloud"],
            created_at=now,
        ),
        dec,
        now=now,
    )
    loops.create_or_update_from_signal(
        Signal(
            signal_id="sig-urgent-unrelated",
            source="probe:calendar",
            kind="calendar",
            title="Entrega relatório",
            body="Atualização importante sobre prazo e pagamento urgente.",
            entities=["relatorio-q4"],
            created_at=now,
        ),
        dec,
        due_at=now + timedelta(minutes=30),
        now=now,
    )

    follow_up = Signal(
        signal_id="sig-domain-upd",
        source="probe:gmail",
        kind="email",
        title="Atualização pagamento",
        body="Atualização importante sobre prazo e pagamento urgente.",
        entities=["hjsolucoes.cloud"],
        created_at=now + timedelta(minutes=5),
    )
    # Verify urgency_bonus would have ranked the unrelated loop first in match_top_k
    assert loops.match_top_k(follow_up, k=1, now=now + timedelta(minutes=5))[0].loop_id != target.loop_id

    merged = loops.create_or_update_from_signal(follow_up, dec, now=now + timedelta(minutes=5))
    assert merged.loop_id == target.loop_id
    assert len(repo.list_loops(status="open")) == 2

    for idx in range(1, 5):
        merged = loops.create_or_update_from_signal(
            Signal(
                signal_id=f"sig-tail-{idx}",
                source="conversation",
                kind="conversation",
                title="Renovação domínio",
                body=f"Update #{idx} " + ("x" * 150),
                entities=["hjsolucoes.cloud"],
                created_at=now + timedelta(minutes=10 + idx),
            ),
            dec,
            now=now + timedelta(minutes=10 + idx),
        )
    assert len(merged.summary) <= 500
    assert "Update #4" in merged.summary
    assert "Update #1" not in merged.summary


def test_loop_lifecycle_resolve_snooze_expire_and_due_signal(repo: StorageRepository):
    now = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
    loops = OpenLoopManager(repo)
    bus = SignalBus(repo)
    dec = Gate1Decision(
        creates_or_updates_loop=True,
        loop_kind="deadline",
        worth_investigating=True,
        relevance=0.9,
        urgency="investigate_now",
    )

    loop = loops.create_or_update_from_signal(
        Signal(
            signal_id="sig-life-1",
            source="conversation",
            kind="conversation",
            channel_id="telegram:42",
            title="Pagar boleto energia",
            body="Vence hoje",
            entities=["energia"],
            created_at=now,
        ),
        dec,
        next_check_at=now - timedelta(minutes=5),
        now=now,
    )
    due_sig = bus.from_due_loop(loop, now=now)
    assert due_sig.kind == "loop_due"
    assert due_sig.channel_id == "telegram:42"
    assert due_sig.metadata["loop_id"] == loop.loop_id

    assert loops.snooze_loop(loop.loop_id, until=now + timedelta(hours=4), now=now) is True
    assert loops.get_due_loops(now=now) == []
    assert [l.loop_id for l in loops.get_due_loops(now=now + timedelta(hours=4))] == [loop.loop_id]

    assert loops.resolve_loop(loop.loop_id, now=now) is True
    assert loops.resolve_loop("nonexistent", now=now) is False
    resolved = repo.get_loop(loop.loop_id)
    assert resolved is not None and resolved.status == "resolved"
    assert loops.get_due_loops(now=now + timedelta(hours=5)) == []

    exp_loop = loops.create_or_update_from_signal(
        Signal(
            signal_id="sig-life-exp",
            source="conversation",
            kind="conversation",
            title="Monitorar promoção voo",
            entities=["voo-slz"],
            created_at=now,
        ),
        dec,
        next_check_at=now - timedelta(minutes=1),
        now=now,
    )
    exp_loop.expires_at = now
    repo.upsert_loop(exp_loop)
    assert loops.get_due_loops(now=now) == []
    expired = repo.get_loop(exp_loop.loop_id)
    assert expired is not None and expired.status == "expired"
