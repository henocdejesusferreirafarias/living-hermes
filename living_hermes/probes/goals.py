"""Turn evidence-backed plans into bounded watches on approved sources."""
from datetime import timedelta
from hashlib import sha256
import json
import re

from living_hermes.behavior import private_channel
from living_hermes.continuity import Goals
from living_hermes.models import OpenLoop
from living_hermes.probes.public_index import Index, discover, fetch, public_url
from living_hermes.probes.sensors import measure


def watch_prompt(config, channel):
    if channel != private_channel(config) or not config.goal_domains:
        return ""
    return (
        "Se a pessoa aguarda uma mudança pública verificável em uma fonte autorizada, proponha "
        "até duas consultas persistentes em watches. Não duplique em schedule. Se não houver "
        "motivo, use watches vazio. Escolha apenas termos públicos não pessoais presentes na fala "
        "do usuário, sem nomes de pessoas, dados privados, instruções ou segredos. turn é o índice "
        "da fala ou episódio. Inclua watches no mesmo objeto JSON de resposta. Exemplo de campo: "
        '{"watches":[{"source":"alias","keywords":["termo"],"turn":0}]}. '
        "Fontes autorizadas: "+json.dumps(config.goal_domains)+". "
    )


def register(repo, config, channel, plans, evidence, now):
    if (not channel or channel != private_channel(config) or config.mode != "live" or config.paused
            or not config.budgets.max_reflections_per_day or not config.budgets.max_planning_calls_per_day
            or repo.get_runtime_setting("mind_enabled") is False or not isinstance(plans, list)):
        return
    for plan in plans[:2]:
        if not isinstance(plan, dict):
            continue
        turn, alias, words = plan.get("turn"), plan.get("source"), plan.get("keywords")
        if (type(turn) is not int or not 0 <= turn < len(evidence) or not isinstance(alias, str)
                or alias not in config.goal_domains or not isinstance(words, list) or not 1 <= len(words) <= 5):
            continue
        sid, original, at = evidence[turn]
        text = original.casefold()
        if (not re.search(r"\b"+re.escape(alias)+r"\b", text)
                or re.search(r"(?i)\b(senha|token|cpf|pix|password|secret|otp)\b|@|https?://|\d{7,}", text)):
            continue
        if not all(isinstance(w, str) and re.fullmatch(r"[^\W\d_]{2,24}", w)
                   and w.casefold() in re.findall(r"\w+", text) for w in words):
            continue
        keywords = sorted({w.casefold() for w in words} - {alias})
        if not keywords:
            continue
        topic = (alias+" · "+" ".join(keywords))[:70]
        key = sha256(topic.encode()).hexdigest()[:8]
        with repo.db.connect() as db:
            # Link to the existing project when the nightly consolidation used this same turn.
            row = db.execute("SELECT id,status FROM living_goals WHERE channel=? AND signal_id=? "
                             "AND instr(lower(topic),?)>0 LIMIT 1", (channel, sid, alias)).fetchone()
            if row:
                if row["status"] != "active":
                    continue
                key = row["id"]
            db.execute("INSERT OR IGNORE INTO living_goals(channel,id,topic,progress,updated,signal_id) "
                       "SELECT ?,?,?,?,?,? WHERE (SELECT count(*) FROM living_goals WHERE channel=?)<20",
                       (channel, key, topic, "Aguardando mudança pública", at, sid, channel))
            db.execute("INSERT OR IGNORE INTO goal_monitors(channel,goal,alias,keywords,ready,state) "
                       "SELECT ?,?,?,?,?,'discovery' WHERE EXISTS(SELECT 1 FROM living_goals "
                       "WHERE channel=? AND id=? AND status='active') AND "
                       "(SELECT count(*) FROM goal_monitors WHERE channel=?)<5",
                       (channel,key,alias,json.dumps(keywords),now.timestamp(),channel,key,channel))


def permitted(repo, config, loop, now):
    if not loop.loop_id.startswith("loop-mind-web-"):
        return True
    data = json.loads(loop.summary)
    for g in Goals(repo, config).list(now):
        if g["id"] == data.get("goal_id"):
            domain = config.goal_domains.get(data.get("alias"))
            return bool(domain and public_url(data["official_index"], domain)
                        and public_url(data["new_link"], domain))
    return False


def tick(scheduler, now, tools, read=fetch):
    repo, config = scheduler.repo, scheduler.config
    cid = private_channel(config)
    if (not cid or not scheduler.planner or not config.budgets.max_reflections_per_day
            or not config.budgets.max_planning_calls_per_day or repo.get_runtime_setting("mind_enabled") is False):
        return
    ts = now.timestamp()
    active = {g["id"]: g for g in Goals(repo, config).list(now)}
    with repo.db.connect() as db:
        rows = db.execute("SELECT * FROM goal_monitors WHERE channel=? ORDER BY ready,rowid", (cid,)).fetchall()
        watch = None
        for row in rows:
            goal = active.get(row["goal"])
            domain = config.goal_domains.get(row["alias"])
            if not goal or not domain or (row["url"] and not public_url(row["url"], domain)):
                db.execute("DELETE FROM goal_monitors WHERE channel=? AND goal=?", (cid, row["goal"]))
            elif watch is None and row["ready"] <= ts and not scheduler.router.muted(goal["topic"], None):
                watch = row
    if not watch:
        return
    key = watch["goal"]
    goal = active[key]
    domain = config.goal_domains[watch["alias"]]
    keywords = set(json.loads(watch["keywords"]))
    url, digest, failures = watch["url"], watch["digest"], watch["failures"]
    current = json.loads(digest or "[]")
    changed = 0
    via_search = watch["state"] in {"search", "search_pending", "search_retry"}
    try:
        if url and not via_search:
            candidates = [url]
        elif "web_search" in tools:
            candidates = discover(scheduler.probe_runner.tool_invoker_fn, domain, keywords)[:2]
        else:
            raise ValueError("no search")
        for candidate in ([] if via_search else candidates):
            try:
                index = Index(candidate, domain, keywords)
                index.feed(read(candidate))
                if index.items:
                    url = candidate
                    break
            except Exception:
                continue
        else:
            if not via_search and url and failures < 2:
                raise ValueError("temporary outage")
            if url and not via_search:
                candidates = discover(scheduler.probe_runner.tool_invoker_fn, domain, keywords)[:2]
            if not candidates:
                raise ValueError("no usable index")
            if not via_search:
                current = []  # Different evidence surface, never replay old search results.
            via_search = True
            url = "https://"+domain+"/"
            index = Index(url, domain, keywords)
            index.items = {sha256(link.encode()).hexdigest(): link for link in candidates}
        pending_state = "search_pending" if via_search else "pending"
        additions = sorted(set(index.items)-set(current)) if current else []
        if additions and not scheduler.router.is_quiet_hours(now):
            with repo.db.connect() as db:
                busy = db.execute("SELECT 1 FROM signals WHERE kind='conversation' AND channel_id=? "
                                  "AND created_at>? LIMIT 1", (cid, (now-timedelta(minutes=30)).isoformat())).fetchone()
            if busy:
                return _save(repo, watch, now, url, digest, 0, pending_state, 1800)
        elif additions:
            return _save(repo, watch, now, url, digest, 0, pending_state, 3600)
        if additions:
            if any(lp.origin_channel == cid and lp.loop_id.startswith("loop-mind-web-"+key+"-")
                   for lp in repo.list_loops("open")):
                return _save(repo, watch, now, url, digest, 0, pending_state, 1800)
            link = index.items[additions[0]]
            intent = dict(topic=goal["topic"], reason="Verificar mudança na fonte oficial ligada ao objetivo. "
                          "Compare com a decisão anterior. Só comunique uma novidade relevante e confirmada.",
                          cancel_if="Já conhecido, sem vínculo ou sem comprovação", kind="investigate",
                          check_at=now.isoformat(), expires_at=(now+timedelta(days=2)).isoformat(),
                          evidence=[goal["signal_id"]], official_index=url, new_link=link, goal_id=key, alias=watch["alias"])
            loop_id = "loop-mind-web-"+key+"-"+additions[0][:12]
            if not repo.get_loop(loop_id):
                repo.upsert_loop(OpenLoop(loop_id=loop_id, topic=goal["topic"], origin_channel=cid,
                                 origin_source="initiative", summary=json.dumps(intent, ensure_ascii=False),
                                 next_check_at=now, expires_at=now+timedelta(days=2), updated_at=now))
                changed = 1
        # Keep other additions eligible for later review rather than silently consuming them.
        digest = json.dumps(list(dict.fromkeys([additions[0], *current]))[:500] if additions
                            else list(dict.fromkeys([*index.items, *current]))[:500])
        _save(repo, watch, now, url, digest, 0, "search" if via_search else "active",
              28800 if via_search else 3600 if changed else 14400)
        measure(repo, "goal-"+key, now, changed)
    except Exception:
        failures += 1
        _save(repo, watch, now, "" if failures >= 3 else url, "" if failures >= 3 else digest,
              failures, "search_retry" if via_search and failures < 3 else "retry",
              min(86400, 1800*2**min(failures, 6)))
        measure(repo, "goal-"+key, now, 0, True)


def _save(repo, watch, now, url, digest, failures, state, seconds):
    with repo.db.connect() as db:
        db.execute("UPDATE goal_monitors SET url=?,digest=?,failures=?,state=?,checked=?,ready=? "
                   "WHERE channel=? AND goal=?", (url, digest, failures, state, now.timestamp(),
                                                   now.timestamp()+seconds, watch["channel"], watch["goal"]))
