from __future__ import annotations

from living_hermes.models import InvestigationResult


def render_proactive_message(
    result: InvestigationResult,
    action_note: str = "",
    approval_prompt: str = "",
    detail: str = "auto",
) -> str:
    """Render an InvestigationResult into concise, honest, actionable proactive prose."""
    paragraphs: list[str] = [result.summary.strip()]

    if result.facts:
        seen = {result.summary.strip().casefold().rstrip(".")}
        facts = []
        for fact in result.facts:
            key = fact.strip().casefold().rstrip(".")
            if key and key not in seen:
                seen.add(key)
                facts.append(fact.strip())
        paragraphs.append(("\n" if detail == "detalhado" else " ").join(facts))

    if result.unconfirmed_gaps:
        paragraphs.append(" ".join(g.strip() for g in result.unconfirmed_gaps if g.strip()))

    action_bits: list[str] = []
    if result.recommended_next_step:
        action_bits.append(result.recommended_next_step.strip())
    if action_note:
        action_bits.append(action_note.strip())
    if result.opt_out_hint:
        action_bits.append(result.opt_out_hint.strip())
    if result.next_check_at is not None:
        action_bits.append(f"Se ainda estiver pendente, eu confiro de novo em {result.next_check_at.strftime('%d/%m')}.")
    if action_bits:
        paragraphs.append(" ".join(action_bits))

    if result.links:
        link_str = " · ".join(f"{lk.get('label') or 'Link'}: {lk.get('url', '')}" for lk in result.links if lk.get("url"))
        if link_str:
            paragraphs.append(link_str)

    if approval_prompt:
        paragraphs.append(approval_prompt.strip())

    return "\n\n".join(p for p in paragraphs if p)
