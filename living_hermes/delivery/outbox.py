"""Durable delivery. Never re-run a proposed action when retrying a message."""
from datetime import datetime, timedelta
import hashlib
import json
import logging

from living_hermes.probes.goals import permitted
from living_hermes.continuity import Goals
from living_hermes.behavior import Behavior
from living_hermes.models import InvestigationResult, PendingApproval

log = logging.getLogger("living_hermes.outbox")


class Outbox:
    def __init__(self, router, recheck):
        self.recheck = recheck
        self.router = router
        self.repo = router.repo
        self.config = router.config

    def submit(self, key, topic, text, now, *, loop=None, urgent=False, approval=None, review=None):
        if self.config.mode == "shadow":
            return self.router.deliver(topic, text, urgent, approval, loop, now) if not review else []
        uid = hashlib.sha256(key.encode()).hexdigest()
        targets = self.router.destinations(urgent, loop)
        channel = targets[0].channel_id if targets else None
        deadline = now + timedelta(hours=24)
        if loop and loop.expires_at:
            deadline = min(deadline, loop.expires_at)
        if approval and approval.expires_at:
            deadline = min(deadline, approval.expires_at)
        payload = json.dumps({
            "topic": topic, "text": text,
            "targets": [c.channel_id for c in targets],
            "approval": approval.model_dump(mode="json") if approval else None,
            "review": review.model_dump(mode="json") if review else None,
            "version": loop.updated_at.isoformat() if loop and loop.origin_source == "initiative" else None,
        })
        with self.repo.db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "INSERT OR IGNORE INTO message_outbox(message_id,payload,loop_id,channel,urgent,created,ready,expires) "
                "VALUES(?,?,?,?,?,?,?,?)", (uid, payload, loop.loop_id if loop else None, channel,
                                            int(urgent), now.timestamp(), now.timestamp(), deadline.timestamp())
            ).rowcount:
                return []
            if loop and not approval:
                db.execute("UPDATE message_outbox SET state='cancelled',reason='superseded',payload='{}' "
                           "WHERE loop_id=? AND state='pending' AND message_id<>? AND urgent<=? "
                           "AND json_extract(payload,'$.approval') IS NULL",
                           (loop.loop_id, uid, int(urgent)))
        return self.dispatch(uid, now, initial=True)

    def waiting(self, loop):
        with self.repo.db.connect() as db:
            return bool(db.execute("SELECT 1 FROM message_outbox WHERE loop_id=? "
                                   "AND state IN ('pending','checking','sending','uncertain')",
                                   (loop.loop_id,)).fetchone())

    def flush(self, now):
        ts = now.timestamp()
        with self.repo.db.connect() as db:
            # A crash after calling the gateway may mean delivery succeeded. Don't send twice.
            db.execute("UPDATE message_outbox SET state='uncertain' WHERE state='sending' AND ready<=?", (ts,))
            db.execute("UPDATE message_outbox SET state='pending' WHERE state='checking' AND ready<=?", (ts,))
            db.execute("UPDATE message_outbox SET state='expired',payload='{}' "
                       "WHERE state='pending' AND expires<=?", (ts,))
            db.execute("UPDATE message_outbox SET payload='{}' WHERE state IN ('failed','uncertain') "
                       "AND expires<=? AND payload<>'{}'", (ts,))
            rows = db.execute("SELECT message_id FROM message_outbox WHERE state='pending' AND ready<=? "
                              "ORDER BY urgent DESC,ready,created LIMIT 20", (ts,)).fetchall()
        return [cid for row in rows for cid in self.dispatch(row[0], now)]

    def dispatch(self, uid, now, initial=False):
        if self.config.paused or self.config.mode != "live":
            return []
        ts = now.timestamp()
        with self.repo.db.connect() as db:
            if not db.execute("UPDATE message_outbox SET state='checking',ready=? "
                              "WHERE message_id=? AND state='pending' AND ready<=?",
                              (ts + 600, uid, ts)).rowcount:
                return []
            row = db.execute("SELECT * FROM message_outbox WHERE message_id=?", (uid,)).fetchone()

        def finish(state, reason, delay=0):
            with self.repo.db.connect() as conn:
                conn.execute("UPDATE message_outbox SET state=?,reason=?,ready=?,"
                             "sent=?,payload=CASE WHEN ? IN ('sent','cancelled','expired') THEN '{}' ELSE payload END "
                             "WHERE message_id=?", (state, reason, ts+delay, ts if state == "sent" else None,
                                                     state, uid))
            return []

        try:
            data = json.loads(row["payload"])
            urgent = bool(row["urgent"])
            if row["expires"] <= ts:
                return finish("expired", "ttl")
            loop = self.repo.get_loop(row["loop_id"]) if row["loop_id"] else None
            if row["loop_id"] and (not loop or loop.status != "open" or
                                   (loop.expires_at and loop.expires_at <= now)):
                return finish("cancelled", "closed")
            if loop and loop.loop_id.startswith("loop-mind-") and (
                self.config.delivery.routing_strategy != "pinned" or
                self.config.delivery.pinned_channel != loop.origin_channel or
                self.repo.get_runtime_setting("mind_enabled") is False or
                not self.config.budgets.max_reflections_per_day
            ):
                return finish("cancelled", "mind_disabled")
            if loop and loop.loop_id.startswith("loop-mind-"):
                if (not permitted(self.repo, self.config, loop, now)
                        or Goals(self.repo, self.config).closed(loop.topic, now)):
                    return finish("cancelled", "goal_closed")
                delay = Behavior(self.repo, self.config).delivery_delay(now)
                if delay:
                    return finish("pending", "spontaneous_spacing", delay)
            if data["version"] and loop.updated_at.isoformat() != data["version"]:
                return finish("cancelled", "rescheduled")
            if self.router.muted(data["topic"], loop):
                return finish("cancelled", "mute")
            targets = self.router.destinations(urgent, loop)
            ids = [c.channel_id for c in targets]
            if data["targets"] and data["targets"] != ids:
                return finish("cancelled", "route_changed")
            if not targets:
                return finish("pending", "no_channel", 300)
            if not data["targets"]:
                data["targets"] = ids
                with self.repo.db.connect() as db:
                    db.execute("UPDATE message_outbox SET channel=?,payload=? WHERE message_id=?",
                               (ids[0], json.dumps(data), uid))
            reason = self.router.blocked(now, loop, urgent)
            if reason:
                return finish("pending", reason, 60)
            with self.repo.db.connect() as db:
                if not urgent and db.execute(
                    "SELECT 1 FROM message_outbox WHERE channel=? AND sent>?",
                    (ids[0], ts-300),
                ).fetchone():
                    return finish("pending", "spacing", 60)
                if data["version"] and db.execute(
                    "SELECT 1 FROM signals WHERE channel_id=? AND kind='conversation' AND created_at>? LIMIT 1",
                    (loop.origin_channel, datetime.fromtimestamp(row["created"], now.tzinfo).isoformat()),
                ).fetchone():
                    return finish("cancelled", "new_conversation")
            if data["review"]:
                allowed = self.recheck(InvestigationResult.model_validate(data["review"]), loop, now)
                if allowed is None:
                    return finish("pending", "budget", 900)
                if not allowed:
                    return finish("cancelled", "gate2")
            approval = PendingApproval.model_validate(data["approval"]) if data["approval"] else None
            if approval:
                rule = self.config.autonomy.categories.get(approval.category)
                if (rule.policy if rule else self.config.autonomy.default_policy) == "deny":
                    return finish("cancelled", "policy")
            self.config.apply_runtime_settings(self.repo.list_runtime_settings())
            if self.config.mode != "live" or self.config.paused:
                return finish("pending", "paused", 60)
            with self.repo.db.connect() as db:
                if not db.execute("UPDATE message_outbox SET state='sending',attempts=attempts+1 "
                                  "WHERE message_id=? AND state='checking'", (uid,)).rowcount:
                    return []
            delivered = self.router.deliver(data["topic"], data["text"], urgent, approval, loop, now,
                                            allow_fallback=initial)
            if not delivered:
                return finish("failed" if row["attempts"] >= 3 else "pending",
                              "gateway", 120 * 2**row["attempts"])
            if approval:
                approval.channel_id = delivered[0]
                self.repo.save_approval(approval)
            if data["version"]:
                with self.repo.db.connect() as db:
                    db.execute("UPDATE open_loops SET status='resolved' WHERE loop_id=? AND status='open'",
                               (loop.loop_id,))
            finish("sent", "accepted")
            if not urgent and not approval:
                Behavior(self.repo, self.config).record(delivered, data["topic"], loop, now)
            return delivered
        except Exception as exc:
            log.warning("Outbox %s: %s", uid[:12], type(exc).__name__)
            with self.repo.db.connect() as db:
                db.execute("UPDATE message_outbox SET state=CASE WHEN state='sending' THEN 'uncertain' "
                           "ELSE 'pending' END,ready=?,reason=? WHERE message_id=?",
                           (ts+300, type(exc).__name__, uid))
            return []
