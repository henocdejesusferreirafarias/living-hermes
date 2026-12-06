# living_hermes/probes/entities.py
from __future__ import annotations

import re

_DATE_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
]
_CURRENCY_PATTERN = re.compile(r"(?:R\$|US\$|\$|€)\s?\d[\d.,]*")
_DOMAIN_PATTERN = re.compile(r"\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.(?:com|net|org|io|cloud|dev|app|gov|br|ai)\b")
_ACRONYM_PATTERN = re.compile(r"\b[A-Z]{2,}(?:-[A-Z]{2,})?\b")


def extract_entities(text: str, max_items: int = 12) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        cleaned = val.strip()
        if cleaned and cleaned not in seen and len(found) < max_items:
            seen.add(cleaned)
            found.append(cleaned)

    for pat in _DATE_PATTERNS:
        for m in pat.findall(text):
            _add(m)
    for m in _CURRENCY_PATTERN.findall(text):
        _add(m)
    for m in _DOMAIN_PATTERN.findall(text):
        _add(m.lower())
    for m in _ACRONYM_PATTERN.findall(text):
        if m not in {"HTTP", "HTTPS", "UTF", "JSON", "YAML", "HTML", "BRL", "USD"}:
            _add(m)
    return found
