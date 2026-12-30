"""The only place that turns engine numbers into words. The agent never sees or writes them."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.engine.estimate import LABEL, Estimate, Path, Range

FR_LABEL = "Estimation approximative — ceci n'est pas une soumission."

T = {
    "en": {
        "size": "System size", "cost": "Cost before rebate", "rebate": "Rebate", "net": "Cost after rebate",
        "savings": "Savings in year one", "payback": "Simple payback", "break_even": "Break-even",
        "production": "Solar made in a year", "carbon": "Emissions avoided in a year",
        "self_use": "Solar used at home as it is made", "offset": "Purchased power replaced",
        "credited": "Solar credited or sold", "years": "years", "year": "year", "to": "to", "over": "more than",
        "never": "may not pay back",
        "roof": "The roof limits the size. A bigger system would be needed to cover the home's full use.",
        "booking_only": "We can't show a ballpark right now. A site assessment will give you real figures.",
        "on_rebate": "Ontario: take the rebate", "on_net_metering": "Ontario: use net metering",
        "ab_default_rate": "Alberta: default electricity rate", "ab_solar_club": "Alberta: two-rate solar plan",
        "ab_written_rate": "Alberta: your own written rate", "bc_rs2289": "B.C.: self-generation rate (RS 2289)",
    },
    "fr": {
        "size": "Taille du système", "cost": "Coût avant remise", "rebate": "Remise", "net": "Coût après remise",
        "savings": "Économies la première année", "payback": "Récupération simple", "break_even": "Seuil de rentabilité",
        "production": "Production solaire annuelle", "carbon": "Émissions évitées par an",
        "self_use": "Énergie solaire utilisée sur place", "offset": "Électricité achetée remplacée",
        "credited": "Énergie solaire créditée ou vendue", "years": "ans", "year": "an", "to": "à", "over": "plus de",
        "never": "pourrait ne pas être récupéré",
        "roof": "Le toit limite la taille. Il faudrait un plus grand système pour couvrir toute la consommation.",
        "booking_only": "Nous ne pouvons pas afficher d'estimation pour le moment. Une visite donnera de vrais chiffres.",
        "on_rebate": "Ontario : prendre la remise", "on_net_metering": "Ontario : facturation nette",
        "ab_default_rate": "Alberta : tarif par défaut", "ab_solar_club": "Alberta : forfait solaire à deux tarifs",
        "ab_written_rate": "Alberta : votre tarif écrit", "bc_rs2289": "C.-B. : tarif d'autoproduction (RS 2289)",
    },
}


def _number(value: Decimal, lang: str, step: str = "1") -> str:
    text = f"{(value / Decimal(step)).quantize(Decimal(1), ROUND_HALF_UP) * Decimal(step):,}"
    return text if lang == "en" else text.replace(",", "\u00a0").replace(".", ",")


def _span(r: Range, lang: str, step: str = "1", before: str = "", after: str = "") -> str:
    low, high = _number(r.low, lang, step), _number(r.high, lang, step)
    if lang == "fr" and before == "$":
        before, after = "", "\u00a0$"
    body = f"{before}{low}{after}" if low == high else f"{before}{low}{after} {T[lang]['to']} {before}{high}{after}"
    return body


def _until(best: Any, worst: Any, horizon: int, lang: str) -> str:
    t = T[lang]
    if best is None or best > horizon:
        return f"{t['over']} {horizon} {t['years']}"
    low = _number(Decimal(best), lang, "1")
    if worst is None or worst > horizon:
        return f"{low} {t['to']} {t['over']} {horizon} {t['years']}"
    high = _number(Decimal(worst), lang, "1")
    return f"{low} {t['years']}" if low == high else f"{low} {t['to']} {high} {t['years']}"


def path_card(p: Path, lang: str, horizon: int) -> dict[str, Any]:
    t = T[lang]
    rows = [("cost", _span(p.gross_cost, lang, "100", "$"))]
    if p.rebate.high > 0:
        rows += [("rebate", _span(p.rebate, lang, "100", "$")), ("net", _span(p.net_cost, lang, "100", "$"))]
    if p.annual_savings.high <= 0:
        rows.append(("payback", t["never"]))
    else:
        rows += [("savings", _span(p.annual_savings, lang, "10", "$")),
                 ("payback", _until(*p.payback_years, horizon, lang)),
                 ("break_even", _until(*p.break_even_year, horizon, lang))]
    rows.append(("offset", _span(p.offset_kwh, lang, "100", after=" kWh")))
    if p.credited_kwh.high > 0:
        rows.append(("credited", _span(p.credited_kwh, lang, "100", after=" kWh")))
    return {"key": p.key, "title": t[p.key], "rows": [{"key": k, "label": t[k], "text": v} for k, v in rows],
            "conditions": list(p.conditions)}


def card(e: Estimate, lang: str = "en", horizon: int = 25) -> dict[str, Any]:
    """Display-ready ballpark. Conditions and notes are English only until they are translated."""
    t = T[lang]
    out: dict[str, Any] = {"label": LABEL if lang == "en" else FR_LABEL, "language": lang, "mode": e.mode,
                           "rule_version": e.rule_version}
    if e.mode == "booking_only":
        return out | {"message": t["booking_only"], "rows": [], "paths": [], "notes": []}
    assert e.system_kw_range and e.annual_production_kwh and e.self_consumption_share and e.carbon_kg_per_year
    share = Range(e.self_consumption_share.low * 100, e.self_consumption_share.high * 100)
    rows = [("size", _span(e.system_kw_range, lang, "0.1", after=" kW")),
            ("production", _span(e.annual_production_kwh, lang, "100", after=" kWh")),
            ("self_use", _span(share, lang, "1", after="%")),
            ("carbon", _span(e.carbon_kg_per_year, lang, "10", after=" kg CO₂e"))]
    return out | {
        "message": t["roof"] if e.limited_by_roof else None,
        "rows": [{"key": k, "label": t[k], "text": v} for k, v in rows],
        "paths": [path_card(p, lang, horizon) for p in e.paths], "notes": list(e.notes)}
