"""Durable compilation jobs and local monitoring telemetry."""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from living_hermes.behavior import private_channel


def compile_due(scheduler, tools, now, force):
    repo = scheduler.repo
    catalog = {t.name: t for t in tools}
    ts = now.timestamp()

    def queue(added, changed, removed):
        if added and scheduler.selector:
            added = scheduler.selector.select(added, whitelisted=set(scheduler.config.whitelisted_probe_tools))
        existing = {p.tool_name: p for p in repo.list_probes()}
        with repo.db.connect() as db:
            for name in removed:
                db.execute("DELETE FROM sensor_jobs WHERE tool=?", (name,))
            for candidate in added:
                db.execute("INSERT OR IGNORE INTO sensor_jobs(tool,ready) VALUES(?,?)", (candidate.name, ts))
            for name in changed:
                p = existing.get(name)
                if p and p.status in {"active", "healing", "disabled_error"}:
                    db.execute("INSERT OR REPLACE INTO sensor_jobs(tool,existing,ready) VALUES(?,?,?)",
                               (name, p.probe_id, ts))

    diff = scheduler.watcher.scan(tools, force=force, before_save=queue)
    with repo.db.connect() as db:
        if force:
            db.execute("UPDATE sensor_jobs SET ready=?,attempts=0", (ts,))
        jobs = db.execute("SELECT * FROM sensor_jobs WHERE ready<=? ORDER BY ready,rowid", (ts,)).fetchall()
    compiled, errors = [], {}
    for job in [j for j in jobs if j["tool"] in catalog][:scheduler.max_compiles_per_tick]:
        name = job["tool"]
        tool = catalog[name]
        old = repo.get_probe(job["existing"]) if job["existing"] else None
        try:
            if not scheduler.watcher.is_read_candidate(tool):
                raise ValueError("unsafe_tool")
            if not old and any(p.tool_name == name for p in repo.list_probes()):
                record = None  # A prior attempt committed the recipe before a restart.
            else:
                record = scheduler.compiler.compile_for_tool(
                    tool, persist=False, probe_id_override=old.probe_id if old else None,
                    last_error="Tool parameters changed. Regenerate the mapping." if old else None)
                if record is None:
                    raise ValueError("dry_run_validation_failed")
                collision = repo.get_probe(record.probe_id)
                if collision and collision.tool_name != name:
                    raise ValueError("probe_id_conflict")
                if old and old.recipe.cursor_strategy == record.recipe.cursor_strategy:
                    record.cursor_value = old.cursor_value
                repo.upsert_probe(record)
                compiled.append(record.probe_id)
            with repo.db.connect() as db:
                db.execute("DELETE FROM sensor_jobs WHERE tool=?", (name,))
        except Exception as exc:
            errors[name] = str(exc)[:200] if isinstance(exc, ValueError) and str(exc) in (
                "unsafe_tool", "dry_run_validation_failed", "probe_id_conflict") else type(exc).__name__
            delay = min(86400, 300 * 2**min(job["attempts"], 9))
            with repo.db.connect() as db:
                db.execute("UPDATE sensor_jobs SET ready=?,attempts=attempts+1,error=? WHERE tool=?",
                           (ts+delay, errors[name], name))
    return diff, compiled, errors


def measure(repo, key, now, changes, failed=False):
    with repo.db.connect() as db:
        db.execute("INSERT INTO sensor_daily VALUES(?,?,1,?,?) ON CONFLICT(day,probe) DO UPDATE SET "
                   "polls=polls+1,changes=changes+excluded.changes,errors=errors+excluded.errors",
                   (now.astimezone(timezone.utc).date().isoformat(), key, changes, int(failed)))
        if failed:
            return 0
        ts = now.timestamp()
        db.execute("INSERT INTO sensor_health VALUES(?,?,?,?) ON CONFLICT(probe) DO UPDATE SET "
                   "success=excluded.success,changed=coalesce(excluded.changed,changed),"
                   "idle=CASE WHEN excluded.changed IS NULL THEN idle+1 ELSE 0 END",
                   (key, ts, ts if changes else None, 0 if changes else 1))
        return db.execute("SELECT idle FROM sensor_health WHERE probe=?", (key,)).fetchone()[0]


def interval(base, now, config, idle, urgent):
    if not config:
        return base
    hour = now.astimezone(ZoneInfo(config.delivery.timezone)).hour
    if urgent:
        return max(60, base//2)
    factor = 1 if 7 <= hour < 22 else 4
    if idle >= 24:
        factor *= 2
    return min(86400, base*factor)


def configure_sources(repo, config, channel, args):
    if channel != "cli":
        return "Gerencie fontes pelo terminal com hermes living sensors sources."
    domains = dict(config.goal_domains)
    if args == ["sources"]:
        return "\n".join(f"{k} · {v}" for k, v in domains.items()) or "Sem fontes públicas autorizadas."
    if (len(args) == 3 and args[0] == "add" and re.fullmatch(r"[a-z0-9-]{2,40}", args[1])
            and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", args[2])):
        domains[args[1]] = args[2]
    elif len(args) == 2 and args[0] == "remove" and args[1] in domains:
        del domains[args[1]]
    else:
        return "Use hermes living sensors add ALIAS DOMINIO ou hermes living sensors remove ALIAS"
    repo.set_runtime_setting("goal_domains", domains)
    config.goal_domains = domains
    return "Fontes atualizadas."


def report(repo, config, channel, now=None):
    cid = private_channel(config)
    if channel not in ("cli", cid) or not channel:
        return "Use o canal privado fixado ou hermes living sensors."
    now = now or datetime.now(timezone.utc)
    day = now.astimezone(timezone.utc).date().isoformat()
    zone = ZoneInfo(config.delivery.timezone)
    def stamp(ts):
        return datetime.fromtimestamp(ts, zone).strftime("%d/%m %H:%M") if ts else "—"
    with repo.db.connect() as db:
        daily = {r["probe"]: r for r in db.execute("SELECT * FROM sensor_daily WHERE day=?", (day,))}
        calls, tokens = db.execute("SELECT coalesce(sum(calls),0),coalesce(sum(tokens),0) FROM model_usage "
                                   "WHERE day=?", (now.astimezone(zone).date().isoformat(),)).fetchone()
        health = {r["probe"]: r["success"] for r in db.execute("SELECT * FROM sensor_health")}
        blocked = {r[0] for r in db.execute("SELECT existing FROM sensor_jobs")}
        jobs = db.execute("SELECT count(*),sum(attempts>0) FROM sensor_jobs").fetchone()
        watches = db.execute("SELECT goal,state,checked,ready FROM goal_monitors WHERE channel=?", (cid,)).fetchall()
    lines = ["Sensores · horários locais · totais de hoje em UTC"]
    for p in repo.list_probes():
        due = p.next_run_at.timestamp() if p.next_run_at else None
        state = "limite da fonte" if p.last_error == "rate_limited" else p.status
        if p.probe_id in blocked:
            state = "revalidando"
        if state == "active" and due and due < now.timestamp()-2*config.tick_interval_seconds:
            state = "atrasado"
        if p.consecutive_failures:
            state += f" · {p.consecutive_failures} falhas"
        count = daily[p.probe_id]["changes"] if p.probe_id in daily else 0
        lines.append(f"{p.source_kind} · {p.probe_id} · {state} · {count} mudanças\n"
                     f"Sucesso {stamp(health.get(p.probe_id))} · próxima {stamp(due)}")
    for w in watches:
        lines.append(f"Objetivo {w['goal']} · {w['state']} · última {stamp(w['checked'])} · próxima {stamp(w['ready'])}")
    lines.append(f"Compilação · {jobs[0]} na fila · {jobs[1] or 0} com falha")
    usage = repo.get_budget(day)
    lines.append(" · ".join(f"{label} {sum(r[k] for r in daily.values())}" for k, label in
                           [("polls","Consultas"),("changes","mudanças"),("errors","erros")]))
    with repo.db.connect() as db:
        reactions = db.execute("SELECT count(*),sum(reaction='useful') FROM communication_history "
                               "WHERE channel=? AND sent>=?", (cid, now.timestamp()-30*86400)).fetchone()
    lines.append(f"Plugin · {usage['llm_investigations']} investigações · {usage['notifications_sent']} envios")
    lines.append(f"Hermes · dia local · {calls} chamadas registradas · {tokens} tokens informados")
    lines.append(f"30 dias · {reactions[1] or 0} marcados úteis em {reactions[0]} avisos com histórico")
    return "\n".join(lines)
