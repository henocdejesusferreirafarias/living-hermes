from datetime import timedelta
from types import SimpleNamespace

from test_intentions import CID, NOW, build
from living_hermes.models import ChannelActivity, InvestigationResult, OpenLoop, Signal
from living_hermes.scheduler import _coalesce_probe_signals
from living_hermes.signals.inbox import Inbox
from living_hermes.storage.repositories import StorageRepository


def signal(key, kind="email", title="Projeto ABC-123"):
    return Signal(signal_id=key, source="probe:"+key, kind=kind, title=title, created_at=NOW)


def setup_delivery(tmp_db, repo, sent):
    repo.touch_channel(ChannelActivity(channel_id=CID, platform="telegram", last_seen_at=NOW))
    return build(tmp_db, repo, [], sent)


def test_inbox_dedup_recovery_and_correlated_work(tmp_db, repo):
    first, second = signal("a"), signal("b", "repo")
    assert repo.enqueue_signal(first, ("a", "one"))
    assert not repo.enqueue_signal(first, ("a", "one"))
    assert repo.enqueue_signal(second)
    inbox = Inbox(repo)
    combined, = _coalesce_probe_signals(inbox.ready(NOW))
    assert "probe:a" in combined.body and "probe:b" in combined.body
    assert inbox.claim(combined, NOW)
    assert not inbox.claim(combined, NOW)
    restarted = Inbox(StorageRepository(tmp_db))
    assert not restarted.ready(NOW + timedelta(minutes=9))
    later = NOW + timedelta(minutes=11)
    combined, = _coalesce_probe_signals(restarted.ready(later))
    worker = SimpleNamespace(process_signal=lambda *a, **kw: {"status": "ok"})
    assert restarted.process(worker, combined, later)["status"] == "ok"
    assert restarted.ready(later) == []


def test_no_cross_channel_or_weak_correlation():
    a, b = signal("a"), signal("b", "repo")
    b.channel_id = "private"
    assert len(_coalesce_probe_signals([a, b])) == 2
    b.channel_id = None
    b.created_at += timedelta(minutes=16)
    assert len(_coalesce_probe_signals([a, b])) == 2
    c, d = signal("c", title="Contas"), signal("d", title="Viagem")
    c.actor = d.actor = "team@example.com"
    assert len(_coalesce_probe_signals([c, d])) == 2


def test_event_retry_and_no_replay_of_external_action(tmp_db, repo):
    item = signal("a")
    repo.enqueue_signal(item)
    inbox = Inbox(repo)

    def failure(*args, **kwargs):
        raise RuntimeError("offline")

    inbox.process(SimpleNamespace(process_signal=failure), item, NOW)
    assert not inbox.ready(NOW)
    later = NOW + timedelta(minutes=3)
    assert inbox.ready(later) == [item]
    token = inbox.claim(item, later)
    inbox.fence(token)
    assert not inbox.ready(later + timedelta(days=2))


def test_quiet_to_morning_recheck_and_restart(tmp_db, repo):
    sent = []
    s = setup_delivery(tmp_db, repo, sent)
    quiet = NOW + timedelta(hours=12)
    review = InvestigationResult(signal_id="a", topic="tema", summary="notícia", facts=["ok"])
    assert not s.outbox.submit("a", "tema", "notícia", quiet, review=review)
    restarted = build(tmp_db, StorageRepository(tmp_db), [], sent)
    morning = quiet + timedelta(hours=10)
    assert restarted.outbox.flush(morning) == [CID]
    assert not restarted.outbox.flush(morning + timedelta(minutes=10))
    assert not restarted.outbox.submit("a", "tema", "notícia", morning)
    assert len(sent) == 1 and sent[0]["txt"] == "notícia"


def test_newest_only_and_cancel_closed(tmp_db, repo):
    sent = []
    s = setup_delivery(tmp_db, repo, sent)
    loop = OpenLoop(loop_id="loop-one", topic="tema", origin_channel=CID, updated_at=NOW)
    repo.upsert_loop(loop)
    quiet = NOW + timedelta(hours=12)
    for key in ["old", "new"]:
        s.outbox.submit(key, loop.topic, key, quiet, loop=loop)
    assert s.outbox.flush(quiet + timedelta(hours=10)) == [CID]
    assert [v["txt"] for v in sent] == ["new"]
    s.outbox.submit("3", loop.topic, "cancel", quiet + timedelta(hours=11), loop=repo.get_loop(loop.loop_id))
    s.loops.resolve_loop(loop.loop_id)
    assert not s.outbox.flush(quiet + timedelta(hours=23))


def test_pacing_urgency_and_route_change(tmp_db, repo):
    sent = []
    s = setup_delivery(tmp_db, repo, sent)
    assert s.outbox.submit("a", "A", "first", NOW) == [CID]
    assert not s.outbox.submit("b", "B", "second", NOW)
    assert s.outbox.submit("c", "C", "urgent", NOW, urgent=True) == [CID]
    assert not s.outbox.flush(NOW + timedelta(minutes=4))
    assert s.outbox.flush(NOW + timedelta(minutes=5)) == [CID]
    s.outbox.submit("d", "D", "private", NOW + timedelta(minutes=6))
    repo.touch_channel(ChannelActivity(channel_id="other", platform="telegram", last_seen_at=NOW+timedelta(hours=1)))
    assert not s.outbox.flush(NOW + timedelta(hours=1))
    assert [v["txt"] for v in sent] == ["first", "urgent", "second"]


def test_pause_cap_expiration_and_uncertain_send(tmp_db, repo):
    sent = []
    s = setup_delivery(tmp_db, repo, sent)
    s.config.budgets.max_notifications_per_day = 1
    s.outbox.submit("first", "A", "first", NOW)
    s.outbox.submit("cap", "B", "cap", NOW)
    assert not s.outbox.flush(NOW + timedelta(minutes=15))
    s.config.paused = True
    assert not s.outbox.flush(NOW + timedelta(hours=21))
    s.config.paused = False
    assert not s.outbox.flush(NOW + timedelta(hours=25))
    attempts = []

    def ambiguous(*args):
        attempts.append(args)
        raise TimeoutError()

    s.router.send_fn = ambiguous
    s.outbox.submit("unknown", "X", "x", NOW + timedelta(hours=26))
    assert not s.outbox.flush(NOW + timedelta(hours=27))
    assert len(attempts) == 1
    with tmp_db.connect() as db:
        assert {r[0] for r in db.execute("select state from message_outbox")} == {"sent", "expired", "uncertain"}


def test_cross_source_tick_to_single_deferred_message(tmp_db, repo):
    from living_hermes.models import Gate1Decision, Gate2Decision

    delivered, calls = [], []
    s = setup_delivery(tmp_db, repo, delivered)
    s.decision_engine = SimpleNamespace(
        evaluate_gate1=lambda _: Gate1Decision(creates_or_updates_loop=False,
            worth_investigating=True, relevance=.9, urgency="investigate_now"),
        evaluate_gate2=lambda ctx: Gate2Decision(
            should_notify_now=not ctx["delivery_ctx"]["quiet"], notification_value=.95)
    )

    def investigate(signal, *args, **kwargs):
        calls.append(signal)
        return InvestigationResult(signal_id=signal.signal_id, topic="ABC-123",
                                   summary="Deploy confirmado", facts=["pedido recebido"])

    s.investigator.investigate = investigate
    quiet = NOW + timedelta(hours=12)
    for sig in (signal("1"), signal("2", "repo")):
        sig.created_at = quiet
        repo.enqueue_signal(sig)
    assert s.run_tick([], now=quiet)["signals_processed"] == 1
    assert len(calls) == 1 and not delivered
    assert s.run_tick([], now=quiet + timedelta(hours=10))["outbox_deliveries"] == 1
    assert len(calls) == len(delivered) == 1


def test_changed_intention_cancels_old_message(tmp_db, repo):
    s = setup_delivery(tmp_db, repo, [])
    loop = OpenLoop(loop_id="loop-social", topic="visita", origin_channel=CID,
                    origin_source="initiative", updated_at=NOW)
    repo.upsert_loop(loop)
    quiet = NOW + timedelta(hours=12)
    s.outbox.submit("old", "visita", "Como foi?", quiet, loop=loop)
    loop.updated_at = quiet + timedelta(minutes=10)
    repo.upsert_loop(loop)
    assert not s.outbox.flush(quiet + timedelta(hours=10))
    assert not s.outbox.waiting(loop)
