from __future__ import annotations

import contextvars
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import time
from living_hermes.probes.sensors import compile_due
from living_hermes.probes import goals as goal_sensors
import logging
import os
import re
import threading
from typing import Any, Callable
import uuid
from zoneinfo import ZoneInfo

from living_hermes.behavior import Behavior
from living_hermes.capability_watcher.selector import StreamToolSelector
from living_hermes.capability_watcher.watcher import CapabilityWatcher, ToolDescriptor
from living_hermes.config import LivingHermesConfig
from living_hermes.cognition import Mind
from living_hermes.decision.context_packer import ContextPacker
from living_hermes.decision.engine import DecisionEngine
from living_hermes.decision.policy_gate import PolicyGate
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.delivery.outbox import Outbox
from living_hermes.signals.inbox import Inbox
from living_hermes.delivery.router import OmnichannelRouter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.investigator.formatter import render_proactive_message
from living_hermes.investigator.runner import HermesInvestigator
from living_hermes.loops.intentions import Planner
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.memory_bridge.bridge import MemoryBridge
from living_hermes.memory_bridge.sweeper import MemorySweeper
from living_hermes.models import ChannelActivity, OpenLoop, PendingApproval, Signal
from living_hermes.probes.compiler import ProbeCompiler
from living_hermes.probes.runner import ProbeRunner
from living_hermes.signals.bus import SignalBus
from living_hermes.storage.db import DatabaseManager
from living_hermes.storage.repositories import StorageRepository


logger = logging.getLogger("living_hermes.scheduler")

_EMAIL_DOMAIN_RE = re.compile(r"@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")
_OTP_PATTERN_RE = re.compile(
    r"(?:c[oó]digo\s+de\s+(?:login|verifica[cç][aã]o|acesso|seguran[cç]a|uso\s+[uú]nico)"
    r"|(?:login|verification|security|one[\s-]?time|pass)\s*code"
    r"|\botp\b|\b2fa\b)",
    re.IGNORECASE,
)
_REAL_SECURITY_EVENT_RE = re.compile(
    r"(?:novo\s+login|new\s+(?:login|sign[\s-]?in)|acesso\s+detectado|senha\s+alterada"
    r"|password\s+changed|unauthorized|suspicious\s+activity|conta\s+bloqueada)",
    re.IGNORECASE,
)


def _extract_brand_key(signal: Signal) -> str:
    actor = (signal.actor or "").strip()
    m = _EMAIL_DOMAIN_RE.search(actor)
    if m:
        host = m.group(1).lower().strip(".")
        parts = host.split(".")
        if len(parts) >= 3 and parts[-2] in {"com", "org", "net", "gov", "edu", "co"} and len(parts[-1]) == 2:
            return ".".join(parts[-3:])
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        return host
    clean_actor = re.sub(r"[^a-z0-9]+", " ", actor.lower()).strip()
    return clean_actor[:40] if clean_actor else ""


def _is_standalone_otp_signal(signal: Signal) -> bool:
    if signal.kind != "email":
        return False
    if int(signal.metadata.get("coalesced_count", 1)) > 1:
        return False
    haystack = f"{signal.title} {signal.body[:400]}"
    if not _OTP_PATTERN_RE.search(haystack):
        return False
    if _REAL_SECURITY_EVENT_RE.search(haystack):
        return False
    return True


def _coalesce_probe_signals(signals: list[Signal]) -> list[Signal]:
    """Correlate pending events by explicit reference, keeping channel boundaries."""
    if len(signals) <= 1:
        return signals
    grouped: dict[tuple, list[Signal]] = {}
    order = []
    passthrough: list[Signal] = []

    for sig in signals:
        brand = _extract_brand_key(sig)
        if sig.kind not in {"email", "calendar", "repo", "tasks", "feed"}:
            passthrough.append(sig)
            continue
        refs = set(re.findall(
            r"\b[A-Z][A-Z0-9]{1,14}-\d{1,9}\b|github\.com/[\w.-]+/[\w.-]+/(?:pull|issues)/\d+\b",
            f"{sig.title} {sig.url} {sig.body[:800]}",
        ))
        if len(refs) == 1 and not _is_standalone_otp_signal(sig):
            group = ("reference", next(iter(refs)).casefold())
        elif brand and sig.kind == "email" and (
            _is_standalone_otp_signal(sig) or _REAL_SECURITY_EVENT_RE.search(sig.title)
        ):
            group = ("security", brand)
        else:
            passthrough.append(sig)
            continue
        key = (sig.channel_id, group)
        # Bound both the time span and the size of a single investigation.
        if key in grouped and (len(grouped[key]) >= 4 or
                               abs((sig.created_at - grouped[key][0].created_at).total_seconds()) > 900):
            passthrough.append(sig)
            continue
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(sig)

    merged_out: list[Signal] = []
    for key in order:
        bucket = grouped[key]
        if len(bucket) == 1:
            merged_out.append(bucket[0])
            continue
        # Prioritize non-OTP signal as primary so e.g. "Novo login no Spotify" leads over the OTP code
        if all(_is_standalone_otp_signal(s) for s in bucket):
            merged_out.extend(bucket)
            continue
        bucket_sorted = sorted(bucket, key=lambda s: (_is_standalone_otp_signal(s), s.signal_id))
        primary = bucket_sorted[0]
        extra = len(bucket_sorted) - 1
        combined_parts = [
            f"[Evento {idx} {s.kind}] {s.title[:100]} ({s.source[:50]}): {s.body[:340]}"
            for idx, s in enumerate(bucket_sorted, start=1)
        ]
        merged_entities = list(dict.fromkeys(e for s in bucket_sorted for e in s.entities))[:12]
        digest = hashlib.sha256(
            "|".join(s.signal_id for s in bucket_sorted).encode("utf-8")
        ).hexdigest()[:16]
        merged_out.append(
            Signal(
                signal_id=f"coal-{digest}",
                source=primary.source,
                kind=primary.kind,
                channel_id=primary.channel_id,
                actor=primary.actor,
                title=f"{primary.title} (+{extra} relacionado{'s' if extra > 1 else ''})"[:120],
                body="\n\n".join(combined_parts)[:3500],
                url=primary.url,
                entities=merged_entities,
                metadata={
                    **primary.metadata,
                    "coalesced_count": len(bucket_sorted),
                    "coalesced_signal_ids": [s.signal_id for s in bucket_sorted],
                },
                created_at=primary.created_at,
            )
        )
    return [*merged_out, *passthrough]


class LivingScheduler:
    """Orchestrates Layer 0 -> Layer 1 (Jev) -> Layer 2 (Investigator & Delivery)."""

    def __init__(
        self,
        config: LivingHermesConfig,
        db: DatabaseManager,
        repo: StorageRepository,
        watcher: CapabilityWatcher,
        compiler: ProbeCompiler,
        probe_runner: ProbeRunner,
        signal_bus: SignalBus,
        loops: OpenLoopManager,
        memory_bridge: MemoryBridge,
        packer: ContextPacker,
        decision_engine: DecisionEngine,
        policy_gate: PolicyGate,
        investigator: HermesInvestigator,
        executor: ActionExecutor,
        router: OmnichannelRouter,
        feedback: FeedbackInterpreter,
        selector: StreamToolSelector | None = None,
        memory_sweeper: MemorySweeper | None = None,
        max_compiles_per_tick: int = 12,
        planner: Planner | None = None,
        mind: Mind | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.repo = repo
        self.watcher = watcher
        self.compiler = compiler
        self.probe_runner = probe_runner
        self.signal_bus = signal_bus
        self.loops = loops
        self.memory_bridge = memory_bridge
        self.packer = packer
        self.decision_engine = decision_engine
        self.policy_gate = policy_gate
        self.investigator = investigator
        self.executor = executor
        self.router = router
        self.inbox = Inbox(repo)
        self.outbox = Outbox(router, self._recheck)
        self.feedback = feedback
        self.selector = selector
        self.memory_sweeper = memory_sweeper
        self.planner = planner
        self.mind = mind
        self.max_compiles_per_tick = max_compiles_per_tick
        self.owner_id = f"living-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._stop_event = threading.Event()
        self._bg_lock = threading.Lock()
        self._bg_thread: threading.Thread | None = None
        self._exec_ctx: contextvars.Context | None = None

    def capture_execution_context(self) -> None:
        """Capture current thread's ContextVars (e.g. Hermes profile/secret scope) for background ticks."""
        current_ctx = contextvars.copy_context()
        if self._exec_ctx is None or len(current_ctx) >= len(self._exec_ctx):
            self._exec_ctx = current_ctx

    def start_background(
        self,
        tools_provider_fn: Callable[[], list[ToolDescriptor]],
        initial_delay_seconds: float = 0.0,
        profile_scope: Callable[[], Any] = nullcontext,
    ) -> bool:
        """Start an idempotent background daemon loop ticking every tick_interval_seconds."""
        with self._bg_lock:
            self.capture_execution_context()
            if self._bg_thread is not None and self._bg_thread.is_alive():
                return False
            self._stop_event.clear()

            cached_tools: list[ToolDescriptor] | None = None
            scan_at = 0.0
            fast_retries = 0
            core_web_tools = {"web_search", "web_extract"}

            def _cycle() -> None:
                nonlocal cached_tools, scan_at, fast_retries
                # Registration may run before the first authenticated gateway turn.
                with profile_scope():
                    if cached_tools is not None:
                        latest = self.repo.get_latest_capability_snapshot()
                        latest_tools = latest.get("tools") if isinstance(latest, dict) else None
                        if isinstance(latest_tools, dict) and len(latest_tools) > len(cached_tools):
                            # Another hook (e.g. on_session_end after warmup) saw a richer registry;
                            # do not overwrite it with a stale cold-start snapshot.
                            cached_tools = None
                    if cached_tools is None or time.monotonic() >= scan_at:
                        cached_tools = list(tools_provider_fn() or [])
                        names = {t.name for t in cached_tools}
                        latest = self.repo.get_latest_capability_snapshot()
                        latest_tools = latest.get("tools") if isinstance(latest, dict) else None
                        prev_count = len(latest_tools) if isinstance(latest_tools, dict) else 0
                        incomplete = (
                            not cached_tools
                            or not (core_web_tools <= names)
                            or prev_count > len(cached_tools)
                        )
                        if incomplete and fast_retries < 3:
                            fast_retries += 1
                            retry_delay = min(self.config.capability_scan_interval_seconds, 60)
                            scan_at = time.monotonic() + retry_delay
                        else:
                            fast_retries = 0
                            scan_at = time.monotonic() + self.config.capability_scan_interval_seconds
                    self.run_tick(cached_tools, owner=self.owner_id)

            def _worker() -> None:
                if initial_delay_seconds > 0:
                    if self._stop_event.wait(timeout=initial_delay_seconds):
                        return
                while not self._stop_event.is_set():
                    try:
                        exec_ctx = self._exec_ctx
                        if exec_ctx is not None:
                            exec_ctx.copy().run(_cycle)
                        else:
                            _cycle()
                    except Exception:
                        logger.exception("Background tick failed")
                    self._stop_event.wait(timeout=self.config.tick_interval_seconds)

            self._bg_thread = threading.Thread(
                target=_worker,
                name=f"living-hermes-{self.owner_id}",
                daemon=True,
            )
            self._bg_thread.start()
            return True

    def stop_background(self, timeout: float = 5.0) -> None:
        with self._bg_lock:
            self._stop_event.set()
            thread = self._bg_thread
            self._bg_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _advance_due_loop(
        self,
        loop: OpenLoop,
        current: datetime,
        next_check_at: datetime | None = None,
    ) -> None:
        loop.check_count += 1
        loop.next_check_at = next_check_at if next_check_at is not None else (current + timedelta(hours=24))
        loop.updated_at = current
        self.repo.upsert_loop(loop)

    def _local_hour(self, current: datetime) -> int:
        try:
            return current.astimezone(ZoneInfo(self.config.delivery.timezone)).hour
        except Exception:
            return current.hour

    def process_signal(
        self,
        signal: Signal,
        now: datetime | None = None,
        loops_only: bool = False,
        claim: str | None = None,
    ) -> dict[str, Any]:
        current = now or datetime.now(timezone.utc)
        date_key = current.strftime("%Y-%m-%d")

        is_due_loop = signal.kind == "loop_due" and bool(signal.metadata.get("loop_id"))
        due_loop = self.repo.get_loop(str(signal.metadata["loop_id"])) if is_due_loop else None

        if is_due_loop and (not due_loop or due_loop.status != "open" or due_loop.origin_source == "initiative"):
            return {"signal_id": signal.signal_id, "status": "stale_loop"}

        scheduled = signal.metadata.get("scheduled")
        if scheduled and due_loop and (not due_loop.next_check_at or due_loop.next_check_at.isoformat() != scheduled):
            return {"signal_id": signal.signal_id, "status": "rescheduled"}

        if _is_standalone_otp_signal(signal):
            self.repo.save_signal(signal, status="ignore_otp")
            return {"signal_id": signal.signal_id, "status": "ignore_otp"}

        if self.repo.get_budget(date_key)["jev_calls"] >= self.config.budgets.max_jev_calls_per_day:
            return {"signal_id": signal.signal_id, "status": "jev_budget_exhausted"}

        matched_loops = [due_loop] if due_loop else self.loops.match_top_k(signal, k=5, now=current)
        user_card = self.memory_bridge.get_user_card(now=current)
        prefs = self.repo.list_preferences()

        # Layer 1 — Gate 1
        candidates = list(matched_loops)
        if signal.kind == "conversation" and signal.channel_id and len(candidates) < 5:
            recent = [lp for lp in self.repo.list_loops("open") if lp.origin_channel == signal.channel_id
                      and lp.origin_source == signal.source and lp not in candidates
                      and current-timedelta(hours=24) <= lp.updated_at <= current]
            candidates.extend(recent[:5-len(candidates)])
        g1_state = self.packer.pack_gate1(signal, candidates, user_card, prefs, now=current)
        self.repo.increment_budget(date_key, jev_calls=1)
        g1 = self.decision_engine.evaluate_gate1(g1_state)
        if g1.merge_target is None and g1.engine_used in {"jev", "fallback_llm"} and not is_due_loop:
            g1.merge_target = "new"
        if g1.merge_target is not None:
            visible = g1_state.get("matched_loops", [])
            selected = next((lp for i, lp in enumerate(candidates) if g1.merge_target == f"item{i}"
                             and i < len(visible) and visible[i].startswith(lp.loop_id+"|")
                             and lp.origin_channel == signal.channel_id), None)
            g1.merge_target = selected.loop_id if selected else "new"
            if selected and selected not in matched_loops:
                matched_loops.insert(0, selected)
        self.repo.save_signal(signal, gate1=g1, status=g1.urgency)

        active_loop: OpenLoop | None
        if is_due_loop:
            active_loop = due_loop
        else:
            active_loop = None
            if g1.creates_or_updates_loop:
                active_loop = self.loops.create_or_update_from_signal(signal, g1, now=current)

        if loops_only:
            return {
                "signal_id": signal.signal_id,
                "status": "loop_tracked" if g1.creates_or_updates_loop else g1.urgency,
                "loop_id": active_loop.loop_id if active_loop else None,
            }

        should_check_web_watch = (
            is_due_loop
            and active_loop is not None
            and active_loop.kind in {"web_watch", "price_watch"}
            and g1.urgency != "ignore"
        )
        skip_investigation = (
            not should_check_web_watch
            and g1.urgency != "urgent_interrupt"
            and (not g1.worth_investigating or g1.urgency in {"ignore", "defer"})
        )
        if skip_investigation:
            final_status: str = g1.urgency
            if is_due_loop and active_loop is not None:
                self._advance_due_loop(active_loop, current)
                has_future_due = active_loop.due_at is not None and active_loop.due_at > current
                if (
                    active_loop.kind not in {"web_watch", "price_watch"}
                    and not g1.creates_or_updates_loop
                    and active_loop.check_count >= 2
                    and not has_future_due
                ):
                    active_loop.status = "expired"
                    active_loop.updated_at = current
                    self.repo.upsert_loop(active_loop)
                    final_status = "loop_expired_stale"
            return {
                "signal_id": signal.signal_id,
                "status": final_status,
                "loop_id": active_loop.loop_id if active_loop else None,
            }

        # Layer 2 — System 2 Investigation
        urgent = g1.urgency == "urgent_interrupt"
        finding = self.investigator.investigate(signal, matched_loops, urgent=urgent, now=current)
        if finding is None:
            return {"signal_id": signal.signal_id, "status": "investigation_budget_exhausted"}

        if finding.next_check_at and (not finding.next_check_at.tzinfo or finding.next_check_at <= current):
            finding.next_check_at = None
        if active_loop and is_due_loop:
            latest = self.repo.get_loop(active_loop.loop_id)
            if not latest or latest.status != "open" or latest.updated_at != active_loop.updated_at:
                return {"signal_id": signal.signal_id, "status": "stale_loop"}
        if finding.resolve_loop and active_loop is not None:
            self.loops.resolve_loop(active_loop.loop_id, now=current)
            if not finding.has_new_info and finding.proposed_action is None:
                return {
                    "signal_id": signal.signal_id,
                    "status": "loop_resolved",
                    "delivered_to": [],
                    "loop_id": active_loop.loop_id,
                }
        elif not is_due_loop and finding.next_check_at is not None and active_loop is not None:
            self.loops.snooze_loop(active_loop.loop_id, until=finding.next_check_at, now=current)

        if not finding.has_new_info and finding.proposed_action is None:
            if is_due_loop and active_loop:
                self._advance_due_loop(active_loop, current, next_check_at=finding.next_check_at)
            return {
                "signal_id": signal.signal_id,
                "status": "no_new_info",
                "delivered_to": [],
                "loop_id": active_loop.loop_id if active_loop else None,
            }

        # Layer 1 — Gate 2 (Policy & Delivery)
        g2 = self._gate2(finding, active_loop, current)
        if signal.metadata.get("coalesced_count", 1) > 1:
            g2.auto_execute_safe = False
        outcome = self.policy_gate.evaluate_action(finding.proposed_action, g2)
        action_note = ""
        pending_approval: PendingApproval | None = None

        if outcome.decision == "auto_execute" and finding.proposed_action is not None:
            if claim:
                self.inbox.fence(claim)
            audit = self.executor.execute(finding.proposed_action, jev_confidence=outcome.confidence, now=current)
            action_note = f"Ação executada automaticamente ({audit.audit_id}): {audit.result_summary}"
        elif outcome.decision == "ask_approval" and finding.proposed_action is not None:
            target_channels = self.router.resolve_target_channels(urgent=urgent)
            pending_approval = PendingApproval(
                approval_id=f"apr-{uuid.uuid4().hex[:8]}",
                loop_id=active_loop.loop_id if active_loop else None,
                category=finding.proposed_action.category,
                tool_name=finding.proposed_action.tool_name,
                args=finding.proposed_action.args,
                summary=finding.proposed_action.summary or finding.topic,
                jev_confidence=outcome.confidence,
                channel_id=target_channels[0].channel_id if target_channels else "cli",
                created_at=current,
            )
            pending_approval.expires_at = current + timedelta(hours=24)

        delivered: list[str] = []
        target_loop = None if finding.resolve_loop else active_loop
        blocked = self.router.blocked(current, target_loop, urgent)
        review = (not g2.should_notify_now and not urgent and not pending_approval and
                  blocked and finding.has_new_info and not finding.proposed_action)
        if g2.should_notify_now or pending_approval is not None or urgent or review:
            detail = "auto"
            if not urgent and finding.proposed_action is None:
                detail = Behavior(self.repo, self.config).profile(current)["detail"]
            rendered = render_proactive_message(finding, action_note=action_note, detail=detail)
            delivered = self.outbox.submit(
                signal.signal_id, finding.topic, rendered, current, urgent=urgent,
                approval=pending_approval, loop=target_loop, review=finding if review else None,
            )

        if is_due_loop and active_loop and not finding.resolve_loop:
            latest = self.repo.get_loop(active_loop.loop_id)
            if latest and latest.status == "open" and latest.next_check_at == active_loop.next_check_at:
                self._advance_due_loop(latest, current, next_check_at=finding.next_check_at)

        return {
            "signal_id": signal.signal_id,
            "status": "processed",
            "policy_decision": outcome.decision,
            "delivered_to": delivered,
            "loop_id": active_loop.loop_id if active_loop else None,
        }

    def _recheck(self, finding, loop, current):
        usage = self.repo.get_budget(current.date().isoformat())
        if usage["jev_calls"] >= self.config.budgets.max_jev_calls_per_day:
            return None
        return self._gate2(finding, loop, current).should_notify_now

    def _gate2(self, finding, active_loop, current):
        date_key = current.date().isoformat()
        usage = self.repo.get_budget(date_key)
        last_ch = self.repo.get_last_active_channel()
        hrs_since = None
        if active_loop and active_loop.last_notified_at:
            hrs_since = round((current - active_loop.last_notified_at).total_seconds() / 3600.0, 1)
        g2_state = self.packer.pack_gate2(
            finding=finding,
            delivery_ctx={
                "local_hour": self._local_hour(current),
                "in_quiet_hours": self.router.is_quiet_hours(current),
                "sent_today": usage["notifications_sent"],
                "daily_cap": self.config.budgets.max_notifications_per_day,
                "hrs_since_topic_msg": hrs_since,
                "last_channel": last_ch.channel_id if last_ch else "",
            },
            preferences=self.repo.list_preferences(),
        )
        self.repo.increment_budget(date_key, jev_calls=1)
        return self.decision_engine.evaluate_gate2(g2_state)

    def ingest_conversation(
        self,
        channel_id: str,
        platform: str,
        user_text: str,
        assistant_text: str = "",
        supports_buttons: bool = False,
        recent_context: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = now or datetime.now(timezone.utc)
        if channel_id:
            self.repo.touch_channel(
                ChannelActivity(
                    channel_id=channel_id,
                    platform=platform,
                    last_seen_at=current,
                    supports_buttons=supports_buttons,
                )
            )
        self.config.apply_runtime_settings(self.repo.list_runtime_settings())
        fb_reply = self.feedback.handle_user_message(channel_id, platform, user_text, now=current)
        if fb_reply is not None:
            return {"handled_as_feedback": True, "reply": fb_reply}

        try:
            if not self.planner or not self.config.budgets.max_planning_calls_per_day:
                Behavior(self.repo, self.config).observe(channel_id, user_text, current)
        except Exception as exc:
            logger.warning("Reaction unavailable: %s", type(exc).__name__)
        sig = self.signal_bus.from_conversation_turn(
            channel_id,
            platform,
            user_text,
            assistant_text,
            recent_context=recent_context,
            now=current,
        )
        if self.config.paused:
            return {"handled_as_feedback": False, "status": "paused"}
        self.repo.enqueue_signal(sig)
        result = self.inbox.process(self, sig, current)
        return {"handled_as_feedback": False, **result}

    def run_tick(
        self,
        tools: list[ToolDescriptor],
        now: datetime | None = None,
        owner: str | None = None,
        force_rescan: bool = False,
    ) -> dict[str, Any]:
        self.config.apply_runtime_settings(self.repo.list_runtime_settings())
        if self.config.paused:
            return {"skipped": "paused"}
        current = now or datetime.now(timezone.utc)
        lease_owner = f"{owner or self.owner_id}-{uuid.uuid4().hex[:8]}"
        lease_ttl = max(
            self.config.tick_interval_seconds, 600 if self.planner else 0,
            int(self.config.budgets.investigation_timeout_seconds) + 30,
        )
        if not self.db.acquire_lease(lease_owner, ttl_seconds=lease_ttl, now=current):
            return {"skipped": "lease_held"}

        try:
            released = self.outbox.flush(current)
            diff, compiled, compile_errors = compile_due(self, tools, current, force_rescan)

            swept_loops: list[str] = []
            if self.memory_sweeper is not None:
                try:
                    swept = self.memory_sweeper.sweep(now=current, force=force_rescan)
                    swept_loops = [lp.topic for lp in swept]
                except Exception as exc:
                    logger.warning("MemorySweeper tick error: %s", exc)
                    swept_loops = []

            tools_by_name = {t.name: t for t in tools}
            # Built-in probes enqueue atomically. External runners may only return signals.
            for signal in self.probe_runner.run_due_probes(now=current, tools_by_name=tools_by_name):
                self.repo.enqueue_signal(signal)
            if self.mind and self.planner:
                try:
                    goal_sensors.tick(self, current, tools_by_name)
                except Exception as exc:
                    logger.warning("Goal sensor failed: %s", type(exc).__name__)
            due = self.loops.get_due_loops(now=current)
            for loop in due:
                if loop.origin_source != "initiative":
                    self.repo.enqueue_signal(self.signal_bus.from_due_loop(loop, now=current))
            pending = _coalesce_probe_signals(self.inbox.ready(current))
            outcomes = [self.inbox.process(self, sig, current) for sig in pending]
            reflection = "idle"
            if self.planner and self.config.budgets.max_planning_calls_per_day:
                for loop in sorted((lp for lp in due if lp.origin_source == "initiative"),
                                   key=lambda lp: lp.next_check_at)[:3]:
                    try:
                        status = self.planner.review(loop, current, self)
                    except Exception as exc:
                        from pydantic import ValidationError
                        if isinstance(exc, ValidationError):
                            errs = [(e["loc"], e["type"]) for e in exc.errors(include_input=False)[:5]]
                            logger.warning("Review failed for %s: ValidationError %s", loop.loop_id, errs)
                        else:
                            logger.warning("Review failed for %s: %s", loop.loop_id, type(exc).__name__)
                        status = "error"
                    if status in {"invalid", "error", "blocked", "budget"}:
                        fresh = self.repo.get_loop(loop.loop_id)
                        if fresh and fresh.status == "open" and fresh.updated_at == loop.updated_at:
                            self._advance_due_loop(loop, current, current + timedelta(minutes=30))
                    outcomes.append({"loop_id": loop.loop_id, "status": status})
                    logger.info("initiative=%s result=%s", loop.loop_id, status)
                self.planner.batch(current)
                if self.mind and not outcomes and not released and not swept_loops:
                    try:
                        reflection = self.mind.tick(current, self)
                    except Exception as exc:
                        logger.warning("Reflection failed: %s", type(exc).__name__)
                        reflection = "error"
            result: dict[str, Any] = {
                "capabilities_changed": diff.changed,
                "compiled_probes": compiled,
                "paused_probes": diff.paused_probes,
                "memory_swept_loops": swept_loops,
                "signals_processed": len(outcomes),
                "outbox_deliveries": len(released),
                "reflection": reflection,
                "outcomes": outcomes,
            }
            if compile_errors:
                result["compile_errors"] = compile_errors
            return result
        finally:
            self.db.release_lease(lease_owner)
