"""Readings from every file -> one Design Pack. Disagreement is reported, never averaged or settled."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.packs.schema import FIELDS, Check, DesignPack, FieldState, LineItem, Reading, empty_pack

# Drawings and scans can hint at a value but can never carry one alone.
WEAK_DOCUMENTS = {"single_line_diagram", "layout_drawing", "marketing", "unknown"}
WEAK_CONFIDENCE = 0.6
REASON_MISSING = "Not found in the uploaded documents."


def is_weak(r: Reading) -> bool:
    return r.source.document in WEAK_DOCUMENTS or r.source.method == "ocr"


def _agree(a: Reading, b: Reading) -> bool:
    kind = FIELDS[a.field][0]
    if kind == "number":
        # 66 and 66.2 agree if 66 is just 66.2 printed with fewer digits
        return abs(Decimal(str(a.value)) - Decimal(str(b.value))) <= Decimal(a.tolerance) + Decimal(b.tolerance)
    if kind == "text":
        return " ".join(str(a.value).casefold().split()) == " ".join(str(b.value).casefold().split())
    return a.value == b.value


def _settle(name: str, readings: list[Reading]) -> FieldState:
    kind, unit, label = FIELDS[name]
    state = FieldState(unit=unit, label=label)
    if not readings:
        state.note = REASON_MISSING
        return state
    strong = [r for r in readings if not is_weak(r)]
    if kind == "pairs":     # several roof faces are normal, so they are listed rather than treated as a dispute
        used = strong or readings
        state.value = [list(p) for p in dict.fromkeys(tuple(r.value) for r in used)]
        state.sources = _unique(used)
        state.status = "found" if strong else "unconfirmed"
        state.confidence = max(r.confidence for r in used)
        return state

    precise = min(strong or readings, key=lambda r: Decimal(r.tolerance))
    state.sources = _unique(readings)
    if not all(_agree(precise, r) for r in readings):
        state.status = "conflict"
        state.candidates = list(dict.fromkeys(str(r.value) for r in readings))
        state.note = "The documents give more than one value. Choose the right one."
        return state
    state.value = precise.value
    if not strong:
        state.status, state.confidence = "unconfirmed", min(WEAK_CONFIDENCE, precise.confidence)
        state.note = "Seen only in a drawing or a scan. Check it against the document."
        return state
    state.status = "found"
    places = {(r.source.file_id, r.source.page, r.source.text) for r in strong}
    state.confidence = 0.99 if len(places) > 1 else precise.confidence
    return state


def _unique(readings: list[Reading]) -> list[Any]:
    seen = {(r.source.file_id, r.source.page, r.source.cell, r.source.text): r.source for r in readings}
    return list(seen.values())[:8]


def merge(readings: list[Reading], items: list[LineItem]) -> DesignPack:
    pack = empty_pack()
    for name in FIELDS:
        pack.fields[name] = _settle(name, [r for r in readings if r.field == name])
    pack.line_items = items
    pack.checks = run_checks(pack)
    return pack


def run_checks(pack: DesignPack) -> list[Check]:
    """Arithmetic a correct design must satisfy. It catches a value read from the wrong place."""
    checks = []

    def close(code: str, a: Decimal, b: Decimal, share: str, message: str) -> None:
        ok = abs(a - b) <= max(abs(a), abs(b)) * Decimal(share)
        checks.append(Check(code=code, ok=ok, blocks=True, message=message if ok else message + " They don't match."))

    n = pack.number
    kwp, count, wp = n("system_kwp"), n("module_count"), n("module_wp")
    if kwp and count and wp:
        close("modules_match_size", count * wp / 1000, kwp, "0.01", f"{count} modules of {wp} Wp make {count * wp / 1000} kWp; "
              f"the system size is {kwp} kWp.")
    energy, specific = n("annual_yield_kwh"), n("specific_yield")
    if kwp and energy and specific:
        close("yield_matches_size", kwp * specific, energy, "0.01", f"{kwp} kWp at {specific} kWh/kWp gives {kwp * specific:.0f} kWh; "
              f"the yearly production is {energy} kWh.")
    if energy and (p50 := n("p50_kwh")):
        close("p50_matches_yield", p50, energy, "0.01", f"P50 is {p50} kWh; the yearly production is {energy} kWh.")
    if (p50 := n("p50_kwh")) and (p90 := n("p90_kwh")):
        checks.append(Check(code="p90_below_p50", ok=p90 <= p50, blocks=True, message="P90 must not be above P50."))
    if kwp and (ac := n("inverter_kwac")):
        ratio = kwp / ac
        checks.append(Check(code="dc_ac_ratio", ok=Decimal("0.6") <= ratio <= Decimal("1.6"), blocks=False,
                            message=f"The DC to AC ratio is {ratio:.2f}. Usual designs fall between 0.6 and 1.6."))
    return checks
