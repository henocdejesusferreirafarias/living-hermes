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
