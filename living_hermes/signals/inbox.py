"""SQLite event claims. Only retry work that hasn't crossed an external side effect."""
from datetime import timedelta
import hashlib
import logging
import uuid

from living_hermes.models import Signal

log = logging.getLogger("living_hermes.inbox")


class Inbox:
    def __init__(self, repo):
        self.repo = repo

    def ready(self, now):
        ts = now.timestamp()
        with self.repo.db.connect() as db:
            db.execute("UPDATE event_inbox SET state='failed' WHERE state='working' AND ready<=? "
                       "AND attempts>=4", (ts,))
            rows = db.execute(
                "SELECT s.payload_json FROM event_inbox i JOIN signals s USING(signal_id) "
                "WHERE i.state IN ('pending','working') AND i.ready<=? "
                "ORDER BY i.ready,i.rowid LIMIT 32", (ts,),
            ).fetchall()
        return [Signal.model_validate_json(row[0]) for row in rows]

    def claim(self, signal, now):
        ids = signal.metadata.get("coalesced_signal_ids") or [signal.signal_id]
        token = uuid.uuid4().hex
        with self.repo.db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for key in ids:
                if not db.execute(
                    "UPDATE event_inbox SET state='working',claim=?,ready=?,attempts=attempts+1 "
                    "WHERE signal_id=? AND state IN ('pending','working') AND ready<=?",
                    (token, now.timestamp()+600, key, now.timestamp()),
                ).rowcount:
                    db.rollback()
                    return None
        return token

    def fence(self, token):
        with self.repo.db.connect() as db:
            if not db.execute("UPDATE event_inbox SET state='uncertain' WHERE claim=? AND state='working'",
                              (token,)).rowcount:
                raise RuntimeError("Event claim expired")

    def process(self, scheduler, signal, now):
        token = self.claim(signal, now)
        if not token:
            return {"status": "duplicate", "signal_id": signal.signal_id}
        try:
            # A restart after persisting the finding must not repeat its investigation.
            digest = hashlib.sha256(signal.signal_id.encode()).hexdigest()
            with self.repo.db.connect() as db:
                if db.execute("SELECT 1 FROM message_outbox WHERE message_id=?", (digest,)).fetchone():
                    db.execute("UPDATE event_inbox SET state='done' WHERE claim=?", (token,))
                    return {"signal_id": signal.signal_id, "status": "already_queued"}
            conversation = signal.kind == "conversation"
            result = scheduler.process_signal(signal, now, loops_only=conversation, claim=token)
            if conversation and scheduler.planner:
                tracked = self.repo.get_loop(result["loop_id"]) if result.get("loop_id") else None
                if not tracked or tracked.kind not in {"web_watch", "price_watch"}:
                    scheduler.planner.enqueue(signal, tracked.loop_id if tracked else None)
        except Exception as exc:
            log.warning("Signal %s failed: %s", signal.signal_id, type(exc).__name__)
            with self.repo.db.connect() as db:
                db.execute("UPDATE event_inbox SET state=CASE WHEN attempts>=4 THEN 'failed' ELSE 'pending' END,"
                           "ready=? + attempts*120 WHERE claim=? AND state='working'", (now.timestamp(), token))
            return {"status": "error", "signal_id": signal.signal_id}
        retry = result["status"] in {"jev_budget_exhausted", "investigation_budget_exhausted"}
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
        with self.repo.db.connect() as db:
            if retry and signal.kind != "conversation":
                db.execute("UPDATE event_inbox SET state='pending',ready=?,attempts=0 WHERE claim=?",
                           (tomorrow.timestamp(), token))
            else:
                db.execute("UPDATE event_inbox SET state='done' WHERE claim=?", (token,))
        return result
