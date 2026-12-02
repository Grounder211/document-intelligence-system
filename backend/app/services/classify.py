"""Cheap heuristic document-type tagging. Phase 7 replaces invoice handling with real structured extraction."""
import re

_RULES = {
    "invoice": [r"\binvoice\b", r"\binvoice (no|number|#)", r"\bamount due\b", r"\bsubtotal\b", r"\bvat\b", r"\bdue date\b"],
    "contract": [r"\bagreement\b", r"\bhereinafter\b", r"\bparties\b", r"\bgoverning law\b", r"\bterm and termination\b", r"\bindemnif"],
}


def classify_document(text: str, min_hits: int = 2) -> str:
    sample = text[:20_000].lower()
    scores = {label: sum(bool(re.search(p, sample)) for p in pats) for label, pats in _RULES.items()}
    label, score = max(scores.items(), key=lambda kv: kv[1])
    return label if score >= min_hits else "other"
