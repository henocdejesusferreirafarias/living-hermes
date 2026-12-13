from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import json
import re
from typing import Any, Callable

from pydantic import ValidationError

from living_hermes.continuity import Goals
from living_hermes.behavior import Behavior
from living_hermes.config import AutonomyCategoryConfig, LivingHermesConfig
from living_hermes.cognition import mind_status
from living_hermes.delivery.feedback import FeedbackInterpreter
from living_hermes.investigator.executor import ActionExecutor
from living_hermes.loops.manager import OpenLoopManager
from living_hermes.models import ProbeFieldMap, ProbeRecipe, ProbeRecord, utc_now
from living_hermes.probes.cli_sources import CLI_TOOL_PREFIX, execute_cli_probe, validate_cli_argv
from living_hermes.probes.sensors import report
from living_hermes.probes.schema import extract_by_path
from living_hermes.storage.repositories import StorageRepository


class LivingCommands:
    def __init__(
        self,
        config: LivingHermesConfig,
        repo: StorageRepository,
        loops: OpenLoopManager,
        executor: ActionExecutor,
        set_config_fn: Callable[[str, Any], None] | None = None,
        cli_runner_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.loops = loops
        self.executor = executor
        self.set_config_fn = set_config_fn
        self.cli_runner_fn = cli_runner_fn

    def _sync_host_config(self, key: str, value: Any) -> None:
        if callable(self.set_config_fn):
            try:
                self.set_config_fn(key, value)
            except Exception:
                pass

    def _sync_runtime(self) -> None:
        self.config.apply_runtime_settings(self.repo.list_runtime_settings())

    def _persist_autonomy_category(self, category: str, cat_cfg: AutonomyCategoryConfig) -> None:
        existing = self.repo.get_runtime_setting("autonomy_categories")
        updated = dict(existing) if isinstance(existing, dict) else {}
        updated[category] = cat_cfg.model_dump()
        self.repo.set_runtime_setting("autonomy_categories", updated)

    def handle_slash(self, raw_args: str = "", channel_id: str = "") -> str:
        self._sync_runtime()
        parts = raw_args.strip().split()
        sub = parts[0].lower() if parts else "status"

        if sub == "objetivos":
            return Goals(self.repo, self.config).command(parts[1:], channel_id)

        if sub in {"perfil", "feedback"}:
            return Behavior(self.repo, self.config).command(sub, [x.lower() for x in parts[1:]], channel_id)

        if sub == "mind":
            return mind_status(self.repo, self.config, parts[1:], channel_id)

        if sub == "queues":
            with self.repo.db.connect() as db:
                lines = []
                for label, table in (("Entrada", "event_inbox"), ("Saída", "message_outbox")):
                    rows = db.execute(f"SELECT state,count(*) FROM {table} GROUP BY state")
                    lines.append(label + " · " + (", ".join(f"{k}={v}" for k, v in rows) or "vazia"))
                rows = db.execute("SELECT reason,count(*) FROM message_outbox "
                                  "WHERE state='pending' GROUP BY reason")
                lines.extend(f"{k or 'aguardando'} · {v}" for k, v in rows)
                return "\n".join(lines)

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
            items = [lp for lp in self.repo.list_loops() if channel_id in ("", "cli") or self.repo.in_channel(lp, channel_id)]
            if not items:
                return "Nenhum fio solto (Open Loop) ativo no momento."
            zone = ZoneInfo(self.config.delivery.timezone)
            lines = []
            for lp in items[:20]:
                at = lp.next_check_at.astimezone(zone).strftime("%d/%m %H:%M") if lp.next_check_at else "-"
                kind = "retomada" if lp.origin_source == "initiative" else lp.kind
                lines.append(f"- [{lp.loop_id}] ({kind}) {lp.topic} · {at}")
            return "Open Loops ativos:\n" + "\n".join(lines)

        if sub == "sensors":
            if parts[1:]:
                return "Gerencie fontes pelo terminal com hermes living sensors sources."
            return report(self.repo, self.config, channel_id)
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
            self._sync_host_config("mode", self.config.mode)
            return f"Living Hermes agora está em modo `{self.config.mode}`."

        if sub == "pause":
            self.config.paused = True
            self.repo.set_runtime_setting("paused", True)
            self._sync_host_config("paused", True)
            return "Living Hermes pausado."

        if sub == "resume":
            self.config.paused = False
            self.repo.set_runtime_setting("paused", False)
            self._sync_host_config("paused", False)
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

        if sub in {"approve", "reject"} and len(parts) == 2:
            return FeedbackInterpreter(self.repo, self.loops, self.executor).decide(
                parts[1], channel_id, sub == "approve", datetime.now(timezone.utc)
            )
        if sub in {"resolve", "mute"} and len(parts) == 2:
            phrase = "done" if sub == "resolve" else "mute"
            return FeedbackInterpreter(self.repo, self.loops, self.executor).handle_user_message(
                channel_id, "", f"{phrase} {parts[1]}"
            ) or "Assunto indisponível neste canal."

        return "Uso: `/living <status|sensors|objetivos|perfil|feedback|mind|queues|loops|probes|shadow|audit|mode shadow|live|autonomy|approve ID|reject ID|resolve ID|mute ID|pause|resume>`"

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

    def handle_tool_register_cli_probe(self, params: dict[str, Any] | None = None, **kwargs: Any) -> str:
        payload = params or {}
        raw_id = str(payload.get("probe_id") or "").strip()
        probe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_id).strip("-").lower()
        if not probe_id:
            return json.dumps({"registered": False, "error": "Missing or invalid 'probe_id'."})

        argv = payload.get("argv")
        try:
            validated_argv = validate_cli_argv(argv)  # type: ignore[arg-type]
        except Exception as exc:
            return json.dumps({"registered": False, "error": str(exc)})

        raw_fm = payload.get("field_map")
        if not isinstance(raw_fm, dict):
            return json.dumps({"registered": False, "error": "Missing 'field_map' object with at least 'id' and 'title'."})

        items_path = str(payload.get("items_path") or "")
        try:
            recipe = ProbeRecipe(
                probe_id=probe_id,
                tool_name=f"{CLI_TOOL_PREFIX}{probe_id}",
                source_kind=payload.get("source_kind", "custom"),
                args_template={"argv": validated_argv},
                items_path=items_path,
                field_map=ProbeFieldMap.model_validate(raw_fm),
                cursor_strategy=payload.get("cursor_strategy", "id_set"),
                poll_interval_seconds=int(payload.get("poll_interval_seconds", 300)),
            )
        except Exception as exc:
            return json.dumps({"registered": False, "error": f"Invalid probe recipe: {exc}"})

        # Mandatory live read-only dry-run before activating
        try:
            raw_out = execute_cli_probe(
                validated_argv,
                runner_fn=self.cli_runner_fn,
                resolve_bin=(self.cli_runner_fn is None),
            )
        except Exception as exc:
            return json.dumps({"registered": False, "error": f"Dry-run execution failed: {exc}"})

        items = extract_by_path(raw_out, recipe.items_path)
        if not isinstance(items, list):
            return json.dumps({
                "registered": False,
                "error": f"items_path='{recipe.items_path}' did not resolve to a JSON list (got {type(items).__name__}).",
                "sample_output": json.dumps(raw_out, ensure_ascii=False, default=str)[:600],
            })

        first_title = None
        if items:
            sample = items[0]
            if not isinstance(sample, dict):
                return json.dumps({"registered": False, "error": "Items in list must be JSON objects."})
            if extract_by_path(sample, recipe.field_map.id) is None or extract_by_path(sample, recipe.field_map.title) is None:
                return json.dumps({
                    "registered": False,
                    "error": f"field_map id='{recipe.field_map.id}' or title='{recipe.field_map.title}' missing in sample item.",
                    "sample_keys": list(sample.keys())[:25],
                })
            first_title = str(extract_by_path(sample, recipe.field_map.title))[:120]

        record = ProbeRecord(
            probe_id=recipe.probe_id,
            tool_name=recipe.tool_name,
            source_kind=recipe.source_kind,
            recipe=recipe,
            status="active",
            updated_at=utc_now(),
        )
        self.repo.upsert_probe(record)
        return json.dumps({
            "registered": True,
            "probe_id": record.probe_id,
            "tool_name": record.tool_name,
            "poll_interval_seconds": recipe.poll_interval_seconds,
            "sample_items_count": len(items),
            "sample_first_title": first_title,
        }, ensure_ascii=False)
