from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Any, Callable
import uuid
from zoneinfo import ZoneInfo

from living_hermes.config import LivingHermesConfig
from living_hermes.models import ChannelActivity, OpenLoop, PendingApproval
from living_hermes.storage.repositories import StorageRepository

GatewaySendFn = Callable[[str, str, list[dict[str, str]] | None], Any]


def _parse_hhmm(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


class OmnichannelRouter:
    """Channel-agnostic delivery across every Hermes Gateway platform."""

    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        send_fn: GatewaySendFn,
    ) -> None:
        self.config = config
        self.repo = repo
        self.send_fn = send_fn

    def is_quiet_hours(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        try:
            local_dt = current.astimezone(ZoneInfo(self.config.delivery.timezone))
        except Exception:
            local_dt = current
        t = local_dt.time()
        start = _parse_hhmm(self.config.delivery.quiet_hours_start)
        end = _parse_hhmm(self.config.delivery.quiet_hours_end)
        if start <= end:
            return start <= t <= end
        return t >= start or t <= end

    def resolve_target_channels(self, urgent: bool = False) -> list[ChannelActivity]:
        all_channels = self.repo.list_channels()
        by_id = {c.channel_id: c for c in all_channels}

        if urgent and self.config.delivery.urgent_channels:
            targets = [
                by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))
                for cid in self.config.delivery.urgent_channels
            ]
            return targets

        strategy = self.config.delivery.routing_strategy
        if strategy == "pinned" and self.config.delivery.pinned_channel:
            cid = self.config.delivery.pinned_channel
            return [by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))]

        if strategy == "broadcast" and self.config.delivery.broadcast_channels:
            return [
                by_id.get(cid, ChannelActivity(channel_id=cid, platform=cid.split(":")[0]))
                for cid in self.config.delivery.broadcast_channels
            ]

        last = self.repo.get_last_active_channel()
        return [last] if last else []

    def destinations(self, urgent, loop):
        delivery = self.config.delivery
        if loop and loop.origin_source == "initiative" and not (
            delivery.routing_strategy == "pinned" and delivery.pinned_channel
        ):
            return [ch for ch in self.repo.list_channels() if ch.channel_id == loop.origin_channel]
        return self.resolve_target_channels(urgent)

    def muted(self, topic, loop):
        return any(rule.rule_type == "mute" and rule.match_pattern and
                   any(t.casefold().startswith(rule.match_pattern.casefold())
                       for t in (topic, loop.topic if loop else ""))
                   for rule in self.repo.list_preferences())

    def blocked(self, current, loop, urgent):
        date_key = current.strftime("%Y-%m-%d")
        # Quiet hours check
        if self.is_quiet_hours(current) and not (urgent and self.config.delivery.urgent_bypasses_quiet_hours):
            return "quiet"

        # Per-topic cooldown check
        if loop is not None and loop.last_notified_at is not None and not urgent:
            elapsed_hours = (current - loop.last_notified_at).total_seconds() / 3600.0
            if elapsed_hours < self.config.delivery.min_hours_between_topic_messages:
                return "cooldown"

        # Daily cap check (with urgent safety quota)
        usage = self.repo.get_budget(date_key)
        cap = self.config.budgets.max_notifications_per_day + (
            self.config.budgets.urgent_reserved_quota if urgent else 0
        )
        if usage["notifications_sent"] >= cap:
            return "daily_cap"

        return None

    def deliver(
        self,
        topic: str,
        text: str,
        urgent: bool = False,
        approval: PendingApproval | None = None,
        loop: OpenLoop | None = None,
        now: datetime | None = None,
        allow_fallback: bool = True,
    ) -> list[str]:
        current = now or datetime.now(timezone.utc)
        date_key = current.strftime("%Y-%m-%d")

        if self.muted(topic, loop) or self.blocked(current, loop, urgent):
            return []

        strategy = self.config.delivery.routing_strategy
        is_multi_target = (
            (urgent and bool(self.config.delivery.urgent_channels))
            or (strategy == "broadcast" and bool(self.config.delivery.broadcast_channels))
        )
        is_strict_pinned = strategy == "pinned" and bool(self.config.delivery.pinned_channel)
        targets = self.resolve_target_channels(urgent=urgent)
        if allow_fallback and not is_multi_target and not is_strict_pinned:
            # Build ordered fallback list for last_active mode so if an ephemeral local/desktop session is refused
            # by the gateway (send_fn returns False), delivery automatically cascades to the next active channel.
            seen_ids = {t.channel_id for t in targets}
            for ch in self.repo.list_channels():
                if ch.channel_id not in seen_ids:
                    targets.append(ch)
                    seen_ids.add(ch.channel_id)

        if approval:
            is_multi_target = False
        if loop and loop.origin_source == "initiative" and not is_strict_pinned:
            targets = [ch for ch in self.repo.list_channels() if ch.channel_id == loop.origin_channel]

        if self.config.mode == "shadow":
            self.repo.record_shadow_event(
                event_id=f"shd-{uuid.uuid4().hex[:10]}",
                event_type="approval_request" if approval else "notification",
                channel_id=targets[0].channel_id if targets else None,
                topic=topic,
                rendered_text=text,
                metadata={"urgent": urgent, "approval_id": approval.approval_id if approval else None},
                created_at=current,
            )
            return []

        delivered_ids: list[str] = []
        for ch in targets:
            buttons = None
            body = text
            if approval is not None:
                if ch.supports_buttons:
                    buttons = [
                        {"label": "Aprovar", "callback": f"/living approve {approval.approval_id}"},
                        {"label": "Cancelar", "callback": f"/living reject {approval.approval_id}"},
                    ]
                body = (f"{text}\n\n{approval.summary} ({approval.tool_name})\n"
                        f"Para confirmar: pode fazer {approval.approval_id}\n"
                        f"Para recusar: cancelar {approval.approval_id}")
            res = self.send_fn(ch.channel_id, body, buttons)
            if res is not False:
                delivered_ids.append(ch.channel_id)
                if not is_multi_target:
                    break

        if delivered_ids:
            self.repo.increment_budget(date_key, notifications_sent=1)
            if loop is not None:
                loop.last_notified_at = current
                loop.updated_at = current
                self.repo.record_delivery(loop.loop_id, delivered_ids, current)
        return delivered_ids
