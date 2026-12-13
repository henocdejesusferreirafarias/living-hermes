"""Goal-bound public indexes. Discovery is separate from deterministic HTTPS reads."""
from datetime import timedelta
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import urljoin, urlsplit, urlunsplit

from living_hermes.behavior import private_channel
from living_hermes.continuity import Goals, terms
from living_hermes.models import OpenLoop
from living_hermes.probes.sensors import measure

# Only these public keywords, never conversation excerpts, go to the discovery provider.
KEYWORDS = set("edital editais bolsa bolsas intercâmbio graduação inscrição inscrições calendário "
               "auxílio auxílios pesquisa concurso seletivo divulgação resultado resultados seleção "
               "versão versões releases atualização lançamento vagas estágio extensão publicação".split())


def source(topic, domains):
    for alias, domain in domains.items():
        if (re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", domain) and
                re.search(r"\b"+re.escape(alias)+r"\b", topic, re.I)):
            return domain
    return None


def public_url(url, domain):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.netloc.lower() != host or
                not (host == domain or host.endswith("."+domain)) or
                not re.fullmatch(r"[a-z0-9.-]+", host) or len(url) > 500 or
                re.search(r"[\s\\\x00-\x1f]", url) or parts.query):
            return ""
        return urlunsplit(("https", host, parts.path or "/", "", ""))
    except ValueError:
        return ""


def fetch(url):
    parts = urlsplit(url)
    host = parts.hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or not all(ipaddress.ip_address(a[4][0]).is_global and
                                not ipaddress.ip_address(a[4][0]).is_multicast for a in addresses):
        raise ValueError("non-public address")
    # Pin the vetted IP and retain hostname verification and TLS SNI. Never follow redirects.
    class Direct(http.client.HTTPSConnection):
        def connect(self):
            raw = socket.create_connection((addresses[0][4][0], 443), self.timeout)
            self.sock = self._context.wrap_socket(raw, server_hostname=host)
    conn = Direct(host, timeout=8, context=ssl.create_default_context())
    try:
        conn.request("GET", parts.path, headers={"User-Agent": "LivingHermes/0.1", "Accept": "text/html"})
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "text/html":
            raise ValueError("invalid index")
        body = response.read(1_000_001)
        if len(body) > 1_000_000:
            raise ValueError("index too large")
        return body.decode(response.headers.get_content_charset() or "utf-8", "replace")
    finally:
        conn.close()


class Index(HTMLParser):
    def __init__(self, url, domain, words):
        super().__init__()
        self.url, self.domain, self.words = url, domain, words
        self.href, self.text, self.items = "", [], {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = public_url(urljoin(self.url, dict(attrs).get("href") or ""), self.domain)
            self.text = []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            label = " ".join(" ".join(self.text).split())[:180]
            if (len(self.items) < 500 and self.href != self.url and
                    self.words & terms(label+" "+urlsplit(self.href).path.replace("-", " "))):
                self.items[sha256((self.href+" "+label.casefold()).encode()).hexdigest()] = self.href
            self.href = ""


def discover(invoke, domain, keywords):
    query = "site:"+domain+" "+" ".join(sorted(keywords)[:5])
    result = invoke("web_search", {"query": query, "limit": 5})
    if isinstance(result, str):
        result = json.loads(result)
    rows = result.get("data", {}).get("web") or result.get("results") or []
    choices = []
    for row in rows[:5]:
        url = public_url(row.get("url") or row.get("link") or "", domain)
        if url and not url.lower().endswith((".pdf", ".zip", ".docx")):
            score = len(terms(str(row.get("title"))+" "+urlsplit(url).path) & keywords)
            choices.append((score, url))
    return [url for score, url in sorted(choices, reverse=True) if score]


def capture(repo, config, signal, text, now):
    """An explicit waiting statement can start a bounded public watch immediately."""
    cid = private_channel(config)
    if (not cid or cid != signal.channel_id or config.mode != "live" or config.paused
            or not config.budgets.max_reflections_per_day or repo.get_runtime_setting("mind_enabled") is False
            or not re.match(r"(?i)^\s*(?:eu )?(?:estou|tô|to) (?:esperando|aguardando)\b", text)
            or re.search(r"(?i)\b(não|nao|nunca|senha|token|cpf|pix)\b|@|https?://", text)):
        return
    domain = source(text, config.goal_domains)
    tags = sorted(terms(text) & KEYWORDS)
    if not domain or not tags or not config.budgets.max_planning_calls_per_day:
        return
    alias = next(a for a,d in config.goal_domains.items() if d == domain)
    topic = (alias.upper()+" · "+" ".join(tags[:5]))[:70]
    key = sha256(topic.encode()).hexdigest()[:8]
    with repo.db.connect() as db:
        db.execute("INSERT OR IGNORE INTO living_goals(channel,id,topic,progress,updated,signal_id) "
                   "SELECT ?,?,?,?,?,? WHERE (SELECT count(*) FROM living_goals WHERE channel=?)<20",
                   (cid, key, topic, "Aguardando publicação oficial", now.timestamp(), signal.signal_id, cid))


def permitted(repo, config, loop, now):
    if not loop.loop_id.startswith("loop-mind-web-"):
        return True
    data = json.loads(loop.summary)
    for g in Goals(repo, config).list(now):
        if g["id"] == data.get("goal_id"):
            domain = source(g["topic"]+" "+g["progress"], config.goal_domains)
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
    goals = Goals(repo, config).list(now)
    eligible = {}
    for g in goals:
        topic = g["topic"]+" "+g["progress"]
        domain = source(topic, config.goal_domains)
        keywords = terms(topic) & KEYWORDS
        if domain and keywords and not scheduler.router.muted(g["topic"], None):
            eligible[g["id"]] = (g, domain, keywords)
    eligible = dict(list(eligible.items())[:5])
    with repo.db.connect() as db:
        for row in db.execute("SELECT goal,url FROM goal_monitors WHERE channel=?", (cid,)).fetchall():
            key = row["goal"]
            if key not in eligible or (row["url"] and not public_url(row["url"], eligible[key][1])):
                db.execute("DELETE FROM goal_monitors WHERE channel=? AND goal=?", (cid, key))
        for key in list(eligible)[:5]:
            db.execute("INSERT OR IGNORE INTO goal_monitors(channel,goal,ready,state) VALUES(?,?,?,'discovery')",
                       (cid, key, ts))
        watch = db.execute("SELECT * FROM goal_monitors WHERE channel=? AND ready<=? ORDER BY ready,rowid LIMIT 1",
                           (cid, ts)).fetchone()
    if not watch:
        return
    key = watch["goal"]
    goal, domain, keywords = eligible[key]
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
        words = terms(goal["topic"]) | keywords
        words |= {word.rstrip("s") for word in keywords}
        words.discard(domain.split(".")[0])
        for candidate in ([] if via_search else candidates):
            try:
                index = Index(candidate, domain, words)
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
            index = Index(url, domain, words)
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
                          evidence=[goal["signal_id"]], official_index=url, new_link=link, goal_id=key)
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
