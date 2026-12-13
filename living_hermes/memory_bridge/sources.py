"""Profile-local retrieval for background runs, independent of chat prompt injection."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3

log = logging.getLogger("living_hermes.memory")
PROFILE_CHARS = 900
INVESTIGATION_CHARS = 6000
REFLECTION_CHARS = 2400
PROFILE = "user profile location active projects preferences priorities"


def _terms(text):
    return set(re.findall(r"[\w-]{3,}", text.casefold()))


def _rank(lines, words):
    return sorted(lines, key=lambda line: -len(_terms(line) & words))


def _clean(text):
    try:
        from agent.redact import redact_approval_display
    except ImportError:
        return text
    return redact_approval_display(text, force=True, prose=True) or ""


class ProfileMemory:
    @classmethod
    def for_context(cls, ctx):
        try:
            from hermes_constants import get_hermes_home
            home = Path(get_hermes_home())
        except ImportError:
            home = Path(os.getenv("HERMES_HOME") or Path.home() / ".hermes")
        try:
            from hermes_cli.config import load_config_readonly
            cfg = load_config_readonly()
            if getattr(cfg, "read_error", None):
                raise ValueError("config")
        except ImportError:
            cfg = {}
        except Exception as exc:
            log.warning("Memory config unavailable: %s", type(exc).__name__)
            cfg = {"memory": {"memory_enabled": False, "user_profile_enabled": False}}
        return cls(home, ctx, cfg)

    def __init__(self, home, ctx, cfg):
        self.home, self.ctx = home, ctx
        memory = cfg.get("memory") or {}
        self.files = [name for name, flag in (("USER.md", "user_profile_enabled"),
                      ("MEMORY.md", "memory_enabled")) if memory.get(flag, True)]
        opts = (cfg.get("plugins") or {}).get("hermes-memory-store") or {}
        self.holo = memory.get("provider") == "holographic" and opts.get("scope", "profile") == "profile"
        self.local = self.holo and not opts.get("db_path")
        try:
            self.min_trust = float(opts.get("min_trust_threshold", 0.3)) if self.local else 0.3
        except (TypeError, ValueError):
            self.local = False

    def _native(self):
        for name in self.files:
            try:
                text = (self.home / "memories" / name).read_text(encoding="utf-8").strip()
            except OSError:
                continue
            yield name, text

    def _facts(self):
        db = self.home / "memory_store.db"
        if not self.local or not db.is_file():
            return []
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
                rows = conn.execute("SELECT content FROM facts WHERE trust_score >= ? "
                                    "ORDER BY updated_at DESC, fact_id DESC LIMIT 500", (self.min_trust,))
                return [row[0] for row in rows if row[0]]
        except sqlite3.Error as exc:
            log.warning("Facts unavailable: %s", type(exc).__name__)
            return []

    def _provider(self, query):
        dispatch = getattr(self.ctx, "dispatch_tool", None)
        if self.holo and callable(dispatch):
            try:
                raw = dispatch("fact_store", {"action": "search", "query": query, "limit": 5})
                data = json.loads(raw) if isinstance(raw, str) else raw
                facts = [r["content"] for r in data["results"] if r.get("content")]
                if facts:
                    return facts, "fact_store"
            except Exception as exc:
                log.debug("fact_store unavailable: %s", type(exc).__name__)
        reader = getattr(self.ctx, "read_memory", None)
        if callable(reader):
            try:
                value = reader(query)
                if value:
                    return [str(value)], "read_memory"
            except Exception as exc:
                log.debug("read_memory unavailable: %s", type(exc).__name__)
        return [], "none"

    def query(self, query, *, limit=None):
        profile = query == PROFILE
        words = _terms("nome prefere perfil projetos objetivos trabalho prioridade interesses" if profile else query)
        facts, source = self._provider("projetos objetivos prioridades interesses" if profile else query)
        if not facts:
            ranked = _rank(self._facts(), words)
            facts = [f for f in ranked if _terms(f) & words][:5]
            source = "sqlite" if facts else "none"
        parts = []
        for name, text in self._native():
            lines = [x.strip() for x in text.splitlines() if len(x.strip()) > 4]
            ranked = _rank(lines, words)
            hits = [x for x in ranked if profile or words & _terms(x)]
            if hits:
                parts.append((name, " ".join(dict.fromkeys(hits))))
        if facts:
            parts.append(("Facts", " ".join(dict.fromkeys(facts))))
        log.info("memory query profile=%s source=%s hits=%d", profile, source, len(facts))
        cap = PROFILE_CHARS if profile else INVESTIGATION_CHARS
        if limit is not None:
            cap = min(cap, max(0, limit))
        # Reserve a share for each source, then redistribute unused space.
        available = max(0, cap - sum(len(name)+2 for name, _ in parts))
        shares = [0] * len(parts)
        while available:
            active = [i for i, (_, value) in enumerate(parts) if shares[i] < len(value)]
            if not active:
                break
            chunk = max(1, available // len(active))
            for i in active:
                extra = min(chunk, available, len(parts[i][1])-shares[i])
                shares[i] += extra
                available -= extra
        return _clean("\n".join(name+" "+value[:n] for (name, value), n in zip(parts, shares)))[:cap]

    def corpus(self):
        blocks = [f"[{name}]\n{text[:10000]}" for name, text in self._native()]
        facts = self._facts()
        if not facts:
            facts, _ = self._provider("projetos ativos prazos compromissos pendências")
        if facts:
            blocks.append("[Holographic Facts]\n" + "\n".join(facts)[:11800])
        log.info("memory sweep sources=%d facts_available=%d", len(blocks), len(facts))
        return _clean("\n\n".join(blocks))[:32000]
