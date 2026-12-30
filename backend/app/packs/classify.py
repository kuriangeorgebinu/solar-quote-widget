"""What kind of document is this? Keyword rules, so the answer can always be explained."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

Kind = Literal["pvsyst_report", "single_line_diagram", "bill_of_materials", "calculation", "datasheet", "layout_drawing",
               "marketing", "unknown"]


class Classification(BaseModel):
    kind: Kind
    confidence: float
    reasons: list[str]


SIGNS: list[tuple[Kind, str, int]] = [
    ("pvsyst_report", r"\bpvsyst\b", 3),
    ("pvsyst_report", r"\bsimulation report\b", 3),
    ("pvsyst_report", r"\bspecific production\b", 2),
    ("pvsyst_report", r"\bloss diagram\b", 1),
    ("single_line_diagram", r"\b(?:single|one)[\s-]line\b|\bsld\b|\bschéma unifilaire\b", 5),
    ("single_line_diagram", r"\b(?:ac|dc) disconnect\b|\bbreaker\b|\bbusbar\b|\bawg\b", 2),
    ("single_line_diagram", r"\butility meter\b|\bmain panel\b", 1),
    ("bill_of_materials", r"\bbill of (?:materials|quantities)\b|\bb\.?o\.?[mq]\b", 4),
    ("bill_of_materials", r"\b(?:qty|quantity)\b", 3),
    ("bill_of_materials", r"\b(?:part (?:no|number)|sku|item code)\b", 2),
    ("calculation", r"\b(?:voltage drop|string sizing|load calculation|wind load|snow load|ampacity)\b", 4),
    ("datasheet", r"\b(?:data ?sheet|electrical characteristics|temperature coefficient|mechanical data)\b", 4),
    ("layout_drawing", r"\b(?:roof plan|site plan|array layout|module layout|setback)\b", 4),
    ("marketing", r"\b(?:brochure|why choose us|our story|testimonials?|about us)\b", 4),
]


def classify(text: str) -> Classification:
    plain = " ".join(text.casefold().split())
    scores: dict[Kind, int] = {}
    reasons: dict[Kind, list[str]] = {}
    for kind, pattern, weight in SIGNS:
        if match := re.search(pattern, plain):
            scores[kind] = scores.get(kind, 0) + weight
            reasons.setdefault(kind, []).append(match.group(0))
    if not scores:
        return Classification(kind="unknown", confidence=0.0, reasons=["no known wording found"])
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, score = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    if score < 3 or score == runner_up:
        return Classification(kind="unknown", confidence=0.3, reasons=[f"weak or mixed signs: {', '.join(k for k, _ in ranked[:3])}"])
    return Classification(kind=best, confidence=round(min(0.95, 0.5 + 0.1 * (score - runner_up)), 2), reasons=reasons[best])
