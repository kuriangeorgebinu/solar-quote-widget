"""TEST-ONLY reference implementation of the rules-engine contract (CONTRACT.md).

This is the test oracle, NOT production code. Claude owns the production engine
(solar_widget.engine). The oracle exists so the test suite can run and prove the
hand-calculated expectations are self-consistent BEFORE Claude's engine lands.
Conformance tests (test_contract_conformance.py) run the same suite against
Claude's engine when SOLAR_ENGINE_IMPL=claude and solar_widget.engine is
importable. If oracle and production engine ever disagree, the CONTRACT wins.
"""
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime

RANGE_FRACTION = 0.15
STALE_AFTER_DAYS = 90


def _parse_date(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


@dataclass
class RuleSet:
    version: str
    verification_date: date
    data: dict
    published: bool = False
    _frozen: bool = False

    def publish(self):
        self.published = True
        self._frozen = True

    def is_stale(self, as_of: date) -> bool:
        return (as_of - self.verification_date).days > STALE_AFTER_DAYS

    def set_rule(self, key, value):
        if self._frozen:
            raise ValueError("published rule versions are immutable")
        self.data[key] = value


def load_rules(path) -> RuleSet:
    with open(path) as f:
        raw = json.load(f)
    version = raw["rule_version"]
    verification_date = _parse_date(raw["verification_date"])
    if raw.get("provinces", {}).get("Ontario", {}).get("rebate_cost_cap_fraction", 0.5) <= 0:
        raise ValueError("rebate_cost_cap_fraction must be > 0")
    for prov, cfg in raw.get("provinces", {}).items():
        if cfg.get("rebate_per_kw", 0) < 0 or cfg.get("rebate_cap", 0) < 0:
            raise ValueError(f"negative rebate figures in {prov}")
    return RuleSet(version=version, verification_date=verification_date,
                   data=raw, published=bool(raw.get("published", False)))


@dataclass
class Estimate:
    rule_version: str
    province: str
    city: str
    system_kw: float
    system_kw_low: float
    system_kw_high: float
    cost_cad: float
    cost_low: float
    cost_high: float
    provisional: bool
    warnings: list = field(default_factory=list)
    savings: dict | None = None
    paths: dict | None = None
    ledger_cad: list | None = None
    year_end_payout_cad: float | None = None
    export_credit_cad: float | None = None
    rates_used: dict | None = None


def _import_rate_cents(province, as_of, rules):
    if province == "Alberta":
        r = rules.data["provinces"]["Alberta"]["rates"]
        eff = _parse_date(r["enmax_default_import_effective"])
        if as_of >= eff:
            return r["enmax_default_import_cents_per_kwh"]
        return r["enmax_default_import_previous_cents_per_kwh"]
    return None


def estimate(req, rules: RuleSet) -> Estimate:
    province = req["province"]
    city = req["city"]
    annual_kwh = float(req["annual_kwh"])
    cpw = float(req.get("cost_per_watt_cad", 2.75))
    as_of = req.get("as_of") or date.today()
    if isinstance(as_of, str):
        as_of = _parse_date(as_of)
    if annual_kwh <= 0 or cpw <= 0:
        raise ValueError("annual_kwh and cost_per_watt_cad must be > 0")
    if province not in rules.data["provinces"]:
        raise ValueError(f"unknown province: {province}")
    yields = rules.data["yields_kwh_per_kw"]
    if city not in yields:
        raise ValueError(f"unknown city (no yield data): {city}")

    y = yields[city]
    yv = float(y["value"])
    system_kw = annual_kwh / yv
    cost = system_kw * 1000 * cpw
    warnings = []
    provisional = False
    if not y.get("verified", False):
        provisional = True
        warnings.append(f"{city} yield ({yv} kWh/kW) is UNVERIFIED — sizing provisional")
    if rules.is_stale(as_of):
        provisional = True
        warnings.append("Rule set stale (verification > 90 days old) — savings withheld")

    est = Estimate(
        rule_version=rules.version, province=province, city=city,
        system_kw=round(system_kw, 3),
        system_kw_low=round(system_kw * (1 - RANGE_FRACTION), 3),
        system_kw_high=round(system_kw * (1 + RANGE_FRACTION), 3),
        cost_cad=round(cost, 2),
        cost_low=round(system_kw * (1 - RANGE_FRACTION) * 1000 * cpw, 2),
        cost_high=round(system_kw * (1 + RANGE_FRACTION) * 1000 * cpw, 2),
        provisional=provisional, warnings=warnings,
    )

    if provisional:
        # Booking-only mode: no savings figures from unverified/stale rules.
        est.savings = None
        est.paths = None
        return est

    if province == "Ontario":
        ont = rules.data["provinces"]["Ontario"]
        rebate = min(ont["rebate_per_kw"] * system_kw, ont["rebate_cap"],
                     ont["rebate_cost_cap_fraction"] * cost)
        rebate = round(rebate, 2)
        est.paths = {
            "hrs": {"rebate_cad": rebate, "net_cost_cad": round(cost - rebate, 2),
                    "requires_written_approval_before_purchase": True},
            "net_metering": {"rebate_cad": 0.0, "net_cost_cad": round(cost, 2),
                             "note": "Payback can be roughly half the rebate path (TAF)"},
        }
        est.savings = {"paths": est.paths}
    elif province == "Alberta":
        monthly = req.get("monthly_net_kwh")
        import_c = _import_rate_cents("Alberta", as_of, rules)
        export_c = float(req.get("export_rate_cents", import_c))
        est.rates_used = {"import_cents_per_kwh": import_c,
                          "export_cents_per_kwh": export_c}
        if monthly is not None:
            if len(monthly) != 12:
                raise ValueError("monthly_net_kwh must have 12 entries")
            ledger = []
            for net in monthly:
                # Dollar ledger: exports credit at export rate, imports debit at
                # import rate. kWh are NEVER banked across months.
                ledger.append(round(net * (export_c if net >= 0 else import_c) / 100, 2))
            est.ledger_cad = ledger
            est.year_end_payout_cad = round(sum(ledger), 2) if sum(ledger) > 0 else 0.0
            est.savings = {"ledger_cad": ledger,
                           "year_end_payout_cad": est.year_end_payout_cad}
    elif province == "BritishColumbia":
        monthly = req.get("monthly_net_kwh")
        rate = rules.data["provinces"]["BritishColumbia"]["export_rate_cents_per_kwh"]
        est.rates_used = {"export_cents_per_kwh": rate}
        if monthly is not None:
            # Settled every billing cycle: only positive (export) months credit.
            credits = [round(max(0.0, net) * rate / 100, 2) for net in monthly]
            est.export_credit_cad = round(sum(credits), 2)
            est.savings = {"export_credit_cad": est.export_credit_cad,
                           "per_cycle_credits_cad": credits}
    return est
