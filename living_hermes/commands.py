from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from pydantic import ValidationError

from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ActionProposal
from living_hermes.storage.repositories import StorageRepository


class LivingCommands:
    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        loops: OpenLoopManager,
        executor: ActionExecutor,
    ) -> None:
        self.config = config
        self.repo = repo
        self.loops = loops
        self.executor = executor

    def _sync_runtime(self) -> None:
        self.config.apply_runtime_settings(self.repo.list_runtime_settings())

    def _persist_autonomy_category(self, category: str, cat_cfg: AutonomyCategoryConfig) -> None:
        existing = self.repo.get_runtime_setting("autonomy_categories")
        updated = dict(existing) if isinstance(existing, dict) else {}
        updated[category] = cat_cfg.model_dump()
        self.repo.set_runtime_setting("autonomy_categories", updated)

    def handle_slash(self, raw_args: str = "") -> str:
        self._sync_runtime()
        parts = raw_args.strip().split()
        sub = parts[0].lower() if parts else "status"

        if sub == "status":
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            budget = self.repo.get_budget(today)
            probes = self.repo.list_probes()
            open_loops = self.repo.list_loops(status="open")
            last_ch = self.repo.get_last_active_channel()
            return (
                f"Living Hermes (`living-hermes`)\n"
                f"- Mode: {self.config.mode} ({'paused' if self.config.paused else 'running'})\n"
                f"- Probes: {len(probes)} total ({sum(1 for p in probes if p.status == 'active')} active)\n"
                f"- Open Loops: {len(open_loops)}\n"
                f"- Last active channel: {last_ch.channel_id if last_ch else 'none'}\n"
                f"- Today budget: Jev={budget['jev_calls']}/{self.config.budgets.max_jev_calls_per_day}, "
                f"Investigations={budget['llm_investigations']}/{self.config.budgets.max_investigations_per_day}, "
                f"Notifications={budget['notifications_sent']}/{self.config.budgets.max_notifications_per_day}"
            )

        if sub == "loops":
            items = self.repo.list_loops(status="open")
            if not items:
                return "Nenhum fio solto (Open Loop) ativo no momento."
            lines = [f"- [{lp.loop_id}] ({lp.kind}) {lp.topic}" for lp in items[:20]]
            return "Open Loops ativos:\n" + "\n".join(lines)

        if sub == "probes":
            probes = self.repo.list_probes()
            if not probes:
                return "Nenhum probe compilado ainda. Rode `hermes living setup`."
            return "\n".join(f"- {p.probe_id} ({p.tool_name}): {p.status}" for p in probes)

        if sub == "shadow":
            events = self.repo.list_shadow_events(limit=15)
            if not events:
                return "Nenhum evento registrado em Shadow Mode ainda."
            return "\n".join(f"- [{e['event_type']}] {e['topic']}: {e['rendered_text'][:120]}" for e in events)

        if sub == "audit":
            logs = self.repo.list_audit_log(limit=15)
            if not logs:
                return "Audit log vazio."
            return "\n".join(f"- [{r.audit_id}] {r.outcome} {r.category}/{r.tool_name} (conf={r.jev_confidence:.2f})" for r in logs)

        if sub == "mode" and len(parts) >= 2 and parts[1] in {"shadow", "live"}:
            self.config.mode = parts[1]  # type: ignore[assignment]
            self.repo.set_runtime_setting("mode", self.config.mode)
            return f"Living Hermes agora está em modo `{self.config.mode}`."

        if sub == "pause":
            self.config.paused = True
            self.repo.set_runtime_setting("paused", True)
            return "Living Hermes pausado."

        if sub == "resume":
            self.config.paused = False
            self.repo.set_runtime_setting("paused", False)
            return "Living Hermes retomado."

        if sub == "autonomy":
            if len(parts) >= 3:
                cat = parts[1]
                pol = parts[2]
                if pol not in {"auto", "ask", "deny"}:
                    return f"Política inválida `{pol}`. Use `auto`, `ask` ou `deny`."
                try:
                    thresh = float(parts[3]) if len(parts) >= 4 else 0.90
                    cat_cfg = AutonomyCategoryConfig(policy=pol, min_confidence=thresh)
                except (ValueError, ValidationError):
                    return "Valor de `min_confidence` inválido. Informe um número entre 0.0 e 1.0."
                self.config.autonomy.categories[cat] = cat_cfg
                self._persist_autonomy_category(cat, cat_cfg)
                return f"Autonomia atualizada: `{cat}` -> `{pol}` (min_confidence={thresh:.2f})."
            lines = [
                f"- {k}: {v.policy} (min_conf={v.min_confidence:.2f})"
                for k, v in self.config.autonomy.categories.items()
            ]
            return "Políticas de autonomia:\n" + "\n".join(lines)

        if sub == "approve" and len(parts) >= 2:
            apr = self.repo.get_approval(parts[1])
            if apr is None or apr.status != "pending":
                return f"Aprovação `{parts[1]}` não encontrada ou já processada."
            now = datetime.now(timezone.utc)
            if apr.expires_at is not None and apr.expires_at <= now:
                apr.status = "expired"
                self.repo.save_approval(apr)
                return f"Aprovação `{parts[1]}` expirou e não pode mais ser executada."
            apr.status = "approved"
            self.repo.save_approval(apr)
            audit = self.executor.execute(
                ActionProposal(
                    category=apr.category,
                    tool_name=apr.tool_name,
                    target=str(apr.args.get("target", apr.tool_name)),
                    args=apr.args,
                    summary=apr.summary,
                ),
                jev_confidence=apr.jev_confidence,
                approval_id=apr.approval_id,
                now=now,
            )
            return f"Aprovado e executado ({audit.audit_id}): {audit.result_summary}"

        if sub == "reject" and len(parts) >= 2:
            apr = self.repo.get_approval(parts[1])
            if apr is None or apr.status != "pending":
                return f"Aprovação `{parts[1]}` não encontrada ou já processada."
            apr.status = "rejected"
            self.repo.save_approval(apr)
            return f"Aprovação `{parts[1]}` cancelada."

        return "Uso: `/living <status|loops|probes|shadow|audit|mode shadow|live|autonomy|approve ID|reject ID|pause|resume>`"

    def handle_tool_status(self, params: dict[str, Any] | None = None, **kwargs: Any) -> str:
        return json.dumps({"status": self.handle_slash("status")})

    def handle_tool_loops(self, params: dict[str, Any] | None = None, **kwargs: Any) -> str:
        payload = params or {}
        action = payload.get("action", "list")
        if action == "resolve" and payload.get("loop_id"):
            ok = self.loops.resolve_loop(payload["loop_id"])
            return json.dumps({"resolved": ok})
        return json.dumps({"loops": [lp.model_dump(mode="json") for lp in self.repo.list_loops(status="open")]})

    def handle_tool_autonomy(self, params: dict[str, Any] | None = None, **kwargs: Any) -> str:
        self._sync_runtime()
        payload = params or {}
        cat = payload.get("category")
        pol = payload.get("policy")
        if cat and pol is not None:
            if pol not in {"auto", "ask", "deny"}:
                return json.dumps({"error": f"Invalid policy '{pol}'. Expected auto, ask, or deny."})
            try:
                thresh = float(payload.get("min_confidence", 0.90))
                cat_cfg = AutonomyCategoryConfig(policy=pol, min_confidence=thresh)
            except (TypeError, ValueError, ValidationError):
                return json.dumps({"error": "Invalid min_confidence. Must be a float between 0.0 and 1.0."})
            self.config.autonomy.categories[cat] = cat_cfg
            self._persist_autonomy_category(cat, cat_cfg)
        return json.dumps({k: v.model_dump() for k, v in self.config.autonomy.categories.items()})
