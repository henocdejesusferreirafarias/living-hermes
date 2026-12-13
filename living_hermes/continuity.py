"""Private, evidence-backed interests. Never dispatch tools or messages here."""
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from living_hermes.behavior import private_channel
from living_hermes.memory_bridge.sources import _clean
from living_hermes.models import Signal


class Progress(BaseModel):
    id: str = Field(default="", max_length=16)
    topic: str = Field(min_length=4, max_length=70)
    progress: str = Field(min_length=5, max_length=180)
    sources: list[int] = Field(min_length=1, max_length=5)
    status: Literal["active", "done"] = "active"


def terms(text):
    return set(re.findall(r"[^\W\d_]{4,}", text.casefold())) - set(
        "para como sobre quero vamos ainda hoje agora projeto fazer melhorar preciso estou mais esse essa isso você".split())


def prior_answer(sig):
    answer = sig.body.partition("\nHermes:")[2].split("\n[Contexto recente]", 1)[0]
    if re.search(r"(?i)\b(senha|token|password|otp|pix|cpf|2fa)\b|\d{7,}|@", answer):
        return ""
    return _clean(re.sub(r"https?://\S+", "", answer)[:1100]).strip()


def recall(repo, loop):
    ids = json.loads(loop.summary).get("evidence", [])[:3]
    result = []
    with repo.db.connect() as db:
        for sid in ids:
            row = db.execute("SELECT payload_json FROM signals WHERE signal_id=? AND channel_id=? "
                             "AND kind='conversation'", (sid, loop.origin_channel)).fetchone()
            if row:
                sig = Signal.model_validate_json(row[0])
                result.append({"day": sig.created_at.date().isoformat(),
                               "asked": _clean(sig.body.split("\n", 1)[0][:350]),
                               "answered": prior_answer(sig)})
    return result


def repeats(message, history):
    if re.search(r"\b(?:esse|este|nesse|neste) (?:aviso|alerta|lembrete)|"
                 r"\b(?:confirma|repete) o que já (?:vimos|sabíamos)", message, re.I):
        return True
    text = re.sub(r"https?://\S+", "", message)
    words = terms(text)
    def numbers(value):
        return set(re.findall(r"\d+(?:[.,]\d+)?", value.replace(",", ".")))
    for entry in history:
        answer = entry["answered"]
        if not answer:
            continue
        old = terms(answer)
        nums = numbers(text)
        if nums - numbers(answer):
            continue
        # A paraphrase can repeat the same measurements with very few shared words.
        measures = r"\d+(?:[.,]\d+)?\s*(?:[kmgt]b|fps|%|×)"
        def units(value):
            return {m.replace(" ", "").replace(",", ".") for m in re.findall(measures, value.casefold())}
        values = units(text)
        if len(values) >= 2 and values <= units(answer) and words & old and len(words-old) <= 3:
            return True
        if text.strip().casefold() in answer.casefold() or (
            len(words) >= 4 and len(words & old) >= len(words)*0.8
        ) or (len(nums) >= 3 and len(words & old) >= 3 and len(words-old) <= 6):
            return True
    return False


class Goals:
    def __init__(self, repo, config):
        self.repo, self.cid = repo, private_channel(config)

    def list(self, now, include_closed=False):
        with self.repo.db.connect() as db:
            rows = db.execute("SELECT * FROM living_goals WHERE channel=? AND updated>? "
                              "ORDER BY updated DESC", (self.cid, now.timestamp()-90*86400)).fetchall()
        return [dict(r) for r in rows if include_closed or r["status"] == "active"]

    def update(self, changes, episodes, now, safe):
        if not self.cid:
            return
        with self.repo.db.connect() as db:
            for change in changes:
                if not safe(change.topic+" "+change.progress) or any(
                        i < 0 or i >= len(episodes) for i in change.sources):
                    continue
                sources = [episodes[i] for i in change.sources]
                key = terms(change.topic)
                if not key or not all(key & terms(e["text"]) for e in sources):
                    continue
                rows = db.execute("SELECT * FROM living_goals WHERE channel=?", (self.cid,)).fetchall()
                existing = next((r for r in rows if r["id"] == change.id), None)
                latest = max(sources, key=lambda e: e["at"])
                if existing:
                    if (existing["status"] != "active" or latest["at"] <= existing["updated"]
                            or not key & terms(existing["topic"])):
                        continue
                    db.execute("UPDATE living_goals SET previous=progress,progress=?,updated=?,status=?,"
                               "signal_id=? WHERE channel=? AND id=?",
                               (change.progress, latest["at"], change.status, latest["sid"], self.cid, change.id))
                elif (not change.id and change.status == "active" and len(rows) < 20 and
                      len({e["day"] for e in sources}) >= 2 and
                      not any(key & terms(r["topic"]) for r in rows)):
                    db.execute("INSERT INTO living_goals(channel,id,topic,progress,updated,signal_id) "
                               "VALUES(?,?,?,?,?,?)", (self.cid, uuid.uuid4().hex[:8], change.topic,
                                                       change.progress, latest["at"], latest["sid"]))

    def closed(self, topic, now):
        return any(g["status"] == "done" and terms(g["topic"]) & terms(topic)
                   for g in self.list(now, include_closed=True))

    def command(self, args, channel):
        if not self.cid or channel not in (self.cid, "cli"):
            return "Use o canal privado fixado."
        if args:
            if len(args) != 2 or args[0] != "encerrar":
                return "Use /living objetivos encerrar ID"
            with self.repo.db.connect() as db:
                changed = db.execute("UPDATE living_goals SET status='done' WHERE channel=? AND id=? "
                                     "AND status='active'", (self.cid, args[1])).rowcount
            return "Objetivo encerrado." if changed else "Objetivo indisponível."
        rows = self.list(datetime.now(timezone.utc))
        return "\n".join(f"{r['id']} · {r['topic']} — {r['progress']}" for r in rows) or "Sem objetivos ativos."
