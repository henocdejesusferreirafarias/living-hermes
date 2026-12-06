from __future__ import annotations

from typing import Any, Protocol

from living_hermes.models import Gate1Decision, Gate2Decision


class DecisionEngine(Protocol):
    def evaluate_gate1(self, state: dict[str, Any]) -> Gate1Decision: ...
    def evaluate_gate2(self, state: dict[str, Any]) -> Gate2Decision: ...
