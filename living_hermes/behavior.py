"""Channel-local preferences and bounded evidence from accepted notifications."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import logging
import re
from zoneinfo import ZoneInfo

log = logging.getLogger("living_hermes.behavior")

OPTIONS = {
    "natural": "tone", "informal": "tone", "formal": "tone",
    "curto": "detail", "detalhado": "detail", "auto": "detail",
    "leve": "pace", "normal": "pace",
}
REACTIONS = {"util": "useful", "útil": "useful", "menos": "less", "curto": "short", "detalhes": "details"}
PHRASES = {
    "isso foi útil": "useful", "isso foi util": "useful", "esse aviso ajudou": "useful",
    "menos avisos assim": "less", "esse aviso foi longo": "short",
    "quero mais detalhes": "details", "me conta mais": "details",
}
STYLE = {
    "natural": "Acompanhe o registro do usuário com naturalidade, sem imitar bordões.",
    "formal": "Use português formal e direto, sem gírias.",
    "informal": "Use português brasileiro de conversa, sem formalidades nem intimidade forçada.",
    "curto": "Prefira uma ou duas frases. Preserve prazos, incertezas e decisões necessárias.",
    "detalhado": "Explique o motivo, a evidência e o impacto com detalhes relevantes.",
    "auto": "Ajuste o tamanho à novidade. Uma confirmação simples pode ter uma frase.",
}


def private_channel(config):
    d = config.delivery
    return d.pinned_channel if d.routing_strategy == "pinned" and ":dm:" in (d.pinned_channel or "") else None


def _terms(text):
    return set(re.findall(r"[^\W\d_]{4,}", text.casefold())) - {
        "sobre", "mais", "esse", "essa", "hoje", "como", "qual", "para", "isso", "quando",
        "depois", "aviso", "ainda", "agora", "projeto", "quero", "pode", "preciso", "você",
    }


def _topic(text):
    if re.search(r"(?i)@|https?://|[0-9]{6}|[a-z0-9_-]{28,}|\b(senha|otp|token|pix|cpf|password)\b", text):
        return ""
    return " ".join(text.split())[:90]


class Behavior:
    def __init__(self, repo, config):
        self.repo, self.config = repo, config
        self.cid = private_channel(config)
        self.zone = ZoneInfo(config.delivery.timezone)

    def settings(self):
        with self.repo.db.connect() as db:
            row = db.execute("SELECT * FROM communication_settings WHERE channel=?", (self.cid,)).fetchone()
        return dict(row) if row else dict(detail="auto", tone="natural", pace="normal", learning=1)

    def recent(self, now, seconds=30*86400):
        with self.repo.db.connect() as db:
            return db.execute(
                "SELECT * FROM communication_history WHERE channel=? AND sent BETWEEN ? AND ? "
                "ORDER BY sent DESC,id DESC LIMIT 80",
                (self.cid, now.timestamp()-seconds, now.timestamp()),
            ).fetchall()

    def record(self, channels, topic, loop, now):
        if not self.cid or self.cid not in channels or self.config.mode != "live":
            return
        try:
            if not self.settings()["learning"]:
                return
            kind = "spontaneous" if loop and loop.loop_id.startswith("loop-mind-") else "update"
            with self.repo.db.connect() as db:
                db.execute("DELETE FROM communication_history WHERE sent<?", (now.timestamp()-30*86400,))
                db.execute("INSERT INTO communication_history(channel,sent,topic,kind) VALUES(?,?,?,?)",
                           (self.cid, now.timestamp(), _topic(topic), kind))
        except Exception as exc:
            # A metrics error must never make the gateway resend a notification.
            log.warning("Communication history unavailable: %s", type(exc).__name__)

    def _rate(self, row, value, now, explicit):
        with self.repo.db.connect() as db:
            db.execute("UPDATE communication_history SET reaction=?,responded=? WHERE id=? AND channel=? "
                       "AND (? OR reaction IS NULL)", (value, now.timestamp(), row["id"], self.cid, explicit))

    def candidates(self, channel, turns):
        """Only the first user reply per eligible notification, scoped before inference."""
        if not self.cid or channel != self.cid or self.config.mode != "live" or self.config.paused:
            return []
        if not self.settings()["learning"]:
            return []
        result = []
        with self.repo.db.connect() as db:
            for i, turn in enumerate(turns):
                text = turn.body.partition("\nHermes:")[0].removeprefix("Usuário: ").strip()
                if turn.channel_id != channel or not text or text.startswith(("/", "[Living Hermes")):
                    continue
                ts = turn.created_at.timestamp()
                rows = db.execute(
                    "SELECT id,topic FROM communication_history h WHERE channel=? AND reaction IS NULL "
                    "AND sent BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM signals s WHERE "
                    "s.channel_id=h.channel AND s.kind='conversation' AND s.signal_id<>? "
                    "AND julianday(s.created_at)>julianday(h.sent,'unixepoch') "
                    "AND julianday(s.created_at)<julianday(?,'unixepoch')) ORDER BY sent DESC LIMIT 4",
                    (channel, ts-1800, ts, turn.signal_id, ts))
                result.extend(dict(turn=i, id=r["id"], topic=r["topic"]) for r in rows)
        return result

    def interpret(self, channel, turns, candidates, reaction):
        if not isinstance(reaction, dict) or not candidates:
            return
        value = reaction.get("value")
        if value not in ("related", "useful", "less", "short", "details"):
            return
        allowed = [r for r in candidates if r["turn"] == reaction.get("turn") and r["id"] == reaction.get("id")]
        if len(allowed) != 1 or allowed[0] not in self.candidates(channel, turns):
            return
        row = allowed[0]
        self._rate(row, value, turns[row["turn"]].created_at, False)

    def observe(self, channel, text, now):
        if not self.cid or self.cid != channel or self.config.mode != "live" or self.config.paused:
            return
        if not self.settings()["learning"] or text.startswith(("/", "[Living Hermes")):
            return
        rows = self.recent(now, 1800)
        if not rows:
            return
        with self.repo.db.connect() as db:
            if db.execute("SELECT 1 FROM signals WHERE kind='conversation' AND channel_id=? "
                          "AND julianday(created_at)>julianday(?, 'unixepoch') LIMIT 1",
                          (channel, rows[0]["sent"])).fetchone():
                return
        phrase = text.strip().casefold().rstrip("!.?")
        value = PHRASES.get(phrase)
        if value and len(rows) == 1:
            self._rate(rows[0], value, now, False)
            return
        if re.search(r"\b(não|nao|pare|para de|ignora|chega|nunca)\b", phrase):
            return
        hits = [r for r in rows if len(_terms(r["topic"]) & _terms(phrase)) >= 2]
        if len(hits) == 1:
            self._rate(hits[0], "related", now, False)

    def profile(self, now):
        prefs = self.settings()
        rows = self.recent(now) if self.cid and prefs["learning"] else []
        reacted = [r for r in rows if r["reaction"]]
        votes = Counter(r["reaction"] for r in reacted[:10])
        detail = prefs["detail"]
        if detail == "auto":
            delta = votes["details"] - votes["short"]
            if abs(delta) >= 2:
                detail = "detalhado" if delta > 0 else "curto"
        periods = Counter()
        for row in reacted:
            if row["reaction"] in {"related", "useful", "details"}:
                hour = datetime.fromtimestamp(row["responded"], self.zone).hour
                periods["manhã" if hour < 12 else "tarde" if hour < 18 else "noite"] += 1
        timing = ""
        if periods:
            period, count = periods.most_common(1)[0]
            if count >= 3 and count > sum(periods.values())/2:
                timing = period
        eligible = [r for r in rows if r["kind"] == "spontaneous" and
                    86400 <= now.timestamp()-r["sent"] <= 7*86400]
        quiet = len(eligible) >= 3 and not any(r["reaction"] for r in eligible[:3]) and not any(
            r["reaction"] for r in rows if r["sent"] > eligible[0]["sent"])
        reduced = prefs["pace"] == "leve" or (prefs["pace"] == "normal" and quiet)
        return {
            "tone": prefs["tone"], "detail": detail, "timing": timing,
            "style": STYLE[prefs["tone"]] + " " + STYLE[detail],
            "limit": min(self.config.budgets.max_spontaneous_per_day, 1 if reduced else 2),
            "recent_topics": [r["topic"] for r in rows[:5] if r["topic"]],
            "liked": [r["topic"] for r in reacted if r["reaction"] in {"useful","details"} and r["topic"]][:4],
            "less": [r["topic"] for r in reacted if r["reaction"] == "less" and r["topic"]][:6],
            "responses": len(reacted),
        }

    def delivery_delay(self, now):
        """Space spontaneous sends even when several older plans mature together."""
        local = now.astimezone(self.zone)
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        with self.repo.db.connect() as db:
            count, latest = db.execute(
                "SELECT sum(sent>=?),max(sent) FROM message_outbox WHERE channel=? AND state='sent' "
                "AND loop_id LIKE 'loop-mind-%' AND sent>=?",
                (start.timestamp(), self.cid, start.timestamp()-14400),
            ).fetchone()
        if (count or 0) >= self.profile(now)["limit"]:
            return max(60, int((start+timedelta(days=1)).timestamp()-now.timestamp()))
        return max(0, int(latest + 14400 - now.timestamp())) if latest else 0

    def command(self, command, args, channel, now=None):
        if not self.cid or channel not in (self.cid, "", "cli"):
            return "Use o canal privado fixado."
        now = now or datetime.now(timezone.utc)
        if command == "feedback":
            rows = self.recent(now, 86400)
            if not self.settings()["learning"]:
                return "Aprendizado pausado. Use /living perfil on para retomar."
            if not rows:
                return "Nenhum aviso elegível nas últimas 24 horas."
            if args and len(args) <= 2 and args[0] in REACTIONS:
                matches = [r for r in rows if len(args) == 1 or str(r["id"]) == args[1]]
                if len(matches) == 1:
                    self._rate(matches[0], REACTIONS[args[0]], now, True)
                    return f"Feedback registrado para o aviso {matches[0]['id']}."
            return "Use /living feedback util|menos|curto|detalhes ID\n" + "\n".join(
                f"{r['id']} · {datetime.fromtimestamp(r['sent'], self.zone):%H:%M} · {r['topic'] or 'aviso'}"
                for r in rows[:10])
        if args:
            option = args[0]
            if len(args) != 1 or option not in {*OPTIONS, "on", "off", "reset"}:
                return "Use /living perfil " + "|".join([*OPTIONS, "on", "off", "reset"])
            with self.repo.db.connect() as db:
                db.execute("INSERT OR IGNORE INTO communication_settings(channel) VALUES(?)", (self.cid,))
                if option == "reset":
                    db.execute("DELETE FROM communication_history WHERE channel=?", (self.cid,))
                    db.execute("UPDATE communication_settings SET detail='auto',tone='natural',pace='normal' "
                               "WHERE channel=?", (self.cid,))
                elif option in {"on", "off"}:
                    db.execute("UPDATE communication_settings SET learning=? WHERE channel=?", (option=="on",self.cid))
                else:
                    db.execute(f"UPDATE communication_settings SET {OPTIONS[option]}=? WHERE channel=?",
                               (option, self.cid))
        p = self.profile(now)
        learning = "ativo" if self.settings()["learning"] else "pausado"
        return (f"Tom {p['tone']} · detalhe {p['detail']} · aprendizado {learning}\n"
                f"Até {p['limit']} iniciativas espontâneas por dia · {p['responses']} reações em 30 dias\n"
                f"Período com mais respostas · {p['timing'] or 'sem padrão'}\n"
                "Use /living feedback para avaliar avisos ou /living perfil reset para limpar o aprendizado.")
