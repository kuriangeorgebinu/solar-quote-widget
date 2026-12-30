"""Builds a ballpark from one request and one rule version. Deterministic: no clock, no I/O, no LLM."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from itertools import product
from typing import Literal

from . import settlement as st
from . import sizing as sz
from .rules import RuleBook, RuleVersion

LABEL = "Ballpark estimate — not a quote."
CENT = Decimal("0.01")
ONE = Decimal(1)
ZERO = Decimal(0)
AlbertaPlan = Literal["unknown", "default_rate", "solar_club", "written_rate"]


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class Range:
    low: Decimal
    high: Decimal

    def __post_init__(self) -> None:
        if self.low > self.high:
            raise ValueError(f"range is upside down: {self.low} > {self.high}")

    @classmethod
    def of(cls, values: list[Decimal], step: Decimal = CENT) -> Range:
        q = [v.quantize(step, rounding=ROUND_HALF_UP) for v in values]
        return cls(min(q), max(q))


@dataclass(frozen=True)
class EstimateRequest:
    province: str
    roof_area_m2: Decimal
    annual_kwh: Decimal | None = None
    monthly_bill: Decimal | None = None
    city: str | None = None
    target_offset: Decimal = ONE
    battery_kwh: Decimal = ZERO          # Ontario rebate path only
    alberta_utility: str | None = None
    alberta_plan: AlbertaPlan = "unknown"
    written_import_rate: Decimal | None = None
    written_export_rate: Decimal | None = None
    price_per_watt: Range | None = None  # the installer's own prices

    def __post_init__(self) -> None:
        if (self.annual_kwh is None) == (self.monthly_bill is None):
            raise InputError("give either annual_kwh or monthly_bill")
        for name in ("roof_area_m2", "annual_kwh", "monthly_bill", "target_offset"):
            value = getattr(self, name)
            if value is not None and value <= 0:
                raise InputError(f"{name} must be above zero")
        if self.battery_kwh < 0:
            raise InputError("battery_kwh cannot be negative")
        if self.alberta_plan == "written_rate" and None in (self.written_import_rate, self.written_export_rate):
            raise InputError("a written rate needs both the import and the export rate")


@dataclass(frozen=True)
class Path:
    key: str
    gross_cost: Range
    rebate: Range
    net_cost: Range
    annual_savings: Range
    payback_years: tuple[Decimal | None, Decimal | None]     # best, worst; None = may never pay back
    break_even_year: tuple[int | None, int | None]   # best, worst; None = beyond the horizon
    offset_kwh: Range       # solar that replaces purchased power
    credited_kwh: Range     # solar credited or paid for as an export
    conditions: tuple[str, ...]


@dataclass(frozen=True)
class Estimate:
    label: str
    mode: Literal["ballpark", "booking_only"]
    reason: str | None
    rule_version: str
    rule_sha256: str | None
    province: str
    city: str | None = None
    annual_kwh: Range | None = None
    usage_from_bill: bool = False
    system_kw: Decimal | None = None
    system_kw_range: Range | None = None
    roof_capacity_kw: Decimal | None = None
    limited_by_roof: bool = False
    annual_production_kwh: Range | None = None
    self_consumption_share: Range | None = None
    carbon_kg_per_year: Range | None = None
    paths: tuple[Path, ...] = ()
    notes: tuple[str, ...] = field(default=())


def booking_only(req: EstimateRequest, rule: RuleVersion | None, reason: str) -> Estimate:
    return Estimate(LABEL, "booking_only", reason, rule.version_id if rule else "none",
                    rule.sha256 if rule else None, req.province)


@dataclass(frozen=True)
class _Case:
    """One combination of the uncertain inputs at one system size."""
    kwh: Decimal
    kw: Decimal
    solar: Decimal
    share: Decimal
    months: list[st.Month]


@dataclass(frozen=True)
class _Outcome:
    savings: Decimal
    offset: Decimal
    credited: Decimal


Valuer = Callable[[_Case], list[_Outcome]]
RebateFn = Callable[[Decimal, Decimal, Decimal], Decimal]   # (kW, gross cost, battery cost) -> rebate


class _Builder:
    def __init__(self, req: EstimateRequest, rule: RuleVersion):
        self.req, self.rule = req, rule
        self.load_shape = [Decimal(v) for v in rule.value("monthly_load_shape")]
        self.solar_shape = [Decimal(v) for v in rule.value("monthly_production_shape")]
        yields = rule.params["yields_kwh_per_kw"]
        asked = (req.city or "").strip().lower()
        self.city = asked if asked in yields else rule.params["default_city"]
        self.city_known = asked in yields
        self.yield_kwh = Decimal(yields[self.city]["value"])
        self.multiplier = rule.dec("bill_multiplier")

    # -- usage and size -------------------------------------------------------------------
    def _retail(self) -> tuple[Decimal, Decimal]:
        """Per-kWh cost of buying power, energy plus variable delivery, before tax."""
        if self.rule.province == "AB":
            energy = (self.default_rate, self.default_rate)
        else:
            energy = self.rule.pair("energy_rate")
        if "variable_delivery_rate" not in self.rule.params:
            return energy
        low, high = self.rule.pair("variable_delivery_rate")
        return energy[0] + low, energy[1] + high

    @property
    def default_rate(self) -> Decimal:
        rates = self.rule.value("default_energy_rate")
        utility = (self.req.alberta_utility or self.rule.params["default_utility"]).lower()
        if utility not in rates:
            raise InputError(f"unknown Alberta utility: {utility}")
        return Decimal(rates[utility])

    def usage(self) -> tuple[Decimal, Decimal, Decimal]:
        """Low, middle and high annual kWh. All equal when the homeowner gives kWh."""
        if self.req.annual_kwh is not None:
            return (self.req.annual_kwh,) * 3
        bill = self.req.monthly_bill
        assert bill is not None
        fixed, rate = self.rule.pair("fixed_monthly_charge"), self._retail()
        mid_fixed, mid_rate = sum(fixed) / 2, sum(rate) / 2
        return (
            sz.annual_kwh_from_bill(bill, self.multiplier, fixed[1], rate[1]),
            sz.annual_kwh_from_bill(bill, self.multiplier, mid_fixed, mid_rate),
            sz.annual_kwh_from_bill(bill, self.multiplier, fixed[0], rate[0]),
        )

    def cases(self, kwh: Decimal, kw: Decimal, production: tuple[Decimal, Decimal] | None = None) -> list[_Case]:
        shares = self.rule.value("self_consumption_share")
        found = []
        for solar in production or [kw * self.yield_kwh * f for f in self.rule.pair("yield_factor")]:
            for end in ("low", "high"):
                share = st.self_consumption_share(
                    solar / kwh, Decimal(shares["at_quarter_offset"][end]), Decimal(shares["at_full_offset"][end]))
                months = st.split_months(kwh, solar, self.load_shape, self.solar_shape, share)
                found.append(_Case(kwh, kw, solar, share, months))
        return found

    # -- provinces ------------------------------------------------------------------------
    def paths(self) -> list[tuple[str, Valuer, RebateFn, tuple[Decimal, Decimal], tuple[str, ...]]]:
        return {"ON": self._ontario, "AB": self._alberta, "BC": self._bc}[self.rule.province]()

    def _ontario(self):
        rule, battery = self.rule, self.req.battery_kwh
        rates = [r * self.multiplier for r in self._retail()]

        def net_metering(c: _Case) -> list[_Outcome]:
            used = sum((m.used for m in c.months), ZERO)
            return [_Outcome(st.ontario_net_metering(c.kwh, c.solar, r), used, c.solar - used) for r in rates]

        def displacement(c: _Case) -> list[_Outcome]:
            used = sum((m.used for m in c.months), ZERO)
            totals = [used]
            if battery:
                spare = min(c.solar - used, c.kwh - used)
                totals = [used + min(battery * cycles * rule.dec("battery_round_trip"), spare)
                          for cycles in rule.pair("battery_cycles_per_year")]
            return [_Outcome(st.ontario_load_displacement(t, r), t, ZERO) for t in totals for r in rates]

        solar, batt = rule.value("solar_rebate"), rule.value("battery_rebate")

        def rebate(kw: Decimal, gross: Decimal, battery_cost: Decimal = ZERO) -> Decimal:
            total = st.capped_rebate(kw, Decimal(solar["per_kw"]), Decimal(solar["max"]),
                                     gross - battery_cost, Decimal(solar["max_share_of_cost"]))
            total += st.capped_rebate(battery, Decimal(batt["per_kwh"]), Decimal(batt["max"]),
                                      battery_cost, Decimal(batt["max_share_of_cost"]))
            return min(total, rule.dec("combined_rebate_max"))

        batt_price = rule.pair("battery_price_per_kwh")
        extra = (battery * batt_price[0], battery * batt_price[1])
        return [
            ("on_rebate", displacement, rebate, extra, (
                "Written approval is required before anything is bought or installed.",
                "Taking the rebate rules out net metering for this system.",
                "Surplus solar sent to the grid earns nothing on this path.",
                "The rebate is limited to half of the eligible cost.")),
            ("on_net_metering", net_metering, lambda kw, gross, b=ZERO: ZERO, (ZERO, ZERO), (
                "Needs a net-metering agreement with the local utility.",
                "Not available if the Home Renovation Savings rebate is taken.",
                "Unused credits expire after 12 months and are not paid in cash.")),
        ]

    def _alberta(self):
        req, rule = self.req, self.rule
        default = self.default_rate
        deliveries = rule.pair("variable_delivery_rate")

        def valuer(rates_for: Callable[[_Case], tuple[list[Decimal], list[Decimal]]]) -> Valuer:
            def run(c: _Case) -> list[_Outcome]:
                buy, sell = rates_for(c)
                ledger = st.alberta_dollar_ledger(c.months, buy, sell)
                used = sum((m.used for m in c.months), ZERO)
                return [_Outcome(st.alberta_savings(c.months, ledger, default, d, self.multiplier),
                                 used, c.solar - used) for d in deliveries]
            return run

        no_rebate: RebateFn = lambda kw, gross, b=ZERO: ZERO
        ledger_note = "Credits are kept in dollars, not kWh. Leftover credits are paid out once a year."
        ceip = "CEIP, where a municipality offers it, is financing and not a rebate."
        found = []
        if req.alberta_plan in ("unknown", "default_rate"):
            flat = valuer(lambda c: ([default] * 12, [default] * 12))
            found.append(("ab_default_rate", flat, no_rebate, (ZERO, ZERO), (
                "Assumes the home is billed on the default rate and has no separate written export rate. "
                "It is not a guaranteed solar payout.", ledger_note, ceip)))
        if req.alberta_plan in ("unknown", "solar_club"):
            club = rule.value("solar_club")

            def club_rates(c: _Case) -> tuple[list[Decimal], list[Decimal]]:
                # The member picks the high rate only when the home sells more than it buys.
                rates = [Decimal(club["high"] if i in club["high_months"] and m.exported > m.imported else club["low"])
                         for i, m in enumerate(c.months, start=1)]
                return rates, rates

            found.append(("ab_solar_club", valuer(club_rates), no_rebate, (ZERO, ZERO), (
                "Needs a two-rate solar plan. The retailer sets both rates and can change them.",
                "The high rate also applies to power bought in high-rate months.",
                "Part of the saving comes from the plan's lower winter rate, compared with the default rate.",
                ledger_note, ceip)))
        if req.alberta_plan == "written_rate":
            found.append(("ab_written_rate", valuer(
                lambda c: ([req.written_import_rate] * 12, [req.written_export_rate] * 12)), no_rebate, (ZERO, ZERO), (
                "Uses the rates the homeowner entered from their retailer agreement.", ledger_note, ceip)))
        return found

    def _bc(self):
        rates, export = self._retail(), self.rule.dec("export_rate")

        def run(c: _Case) -> list[_Outcome]:
            billing = st.bc_billing_cycles(c.months)
            return [_Outcome(st.bc_savings(billing, r, export, self.multiplier),
                             billing.offset_kwh, billing.surplus_kwh) for r in rates]
        return [("bc_rs2289", run, lambda kw, gross, b=ZERO: ZERO, (ZERO, ZERO), (
            "For new BC Hydro customers since July 1, 2026. The older net-metering rate is closed to them.",
            "Surplus is credited in dollars every billing cycle and is not banked as kWh.",
            "Homes served by FortisBC or a municipal utility have different rules."))]


def _best_worst(values: list) -> tuple:
    known = [v for v in values if v is not None]
    return min(known, default=None), (max(known) if known and len(known) == len(values) else None)


def _make_path(key: str, value: Valuer, rebate_fn: RebateFn, conditions: tuple[str, ...],
               groups: list[tuple[list[_Case], list[tuple[Decimal, Decimal, Decimal]]]], rule: RuleVersion) -> Path:
    """groups: for each system size, its cases and its (kW, gross cost, battery cost) options."""
    horizon, degradation = int(rule.value("horizon_years")), rule.dec("annual_degradation")
    gross, rebates, net, outcomes = [], [], [], []
    paybacks: list[Decimal | None] = []
    breaks: list[int | None] = []
    for cases, costs in groups:
        found = [o for c in cases for o in value(c)]
        outcomes += found
        nets = []
        for kw, cost, battery_cost in costs:
            back = rebate_fn(kw, cost, battery_cost)
            gross.append(cost)
            rebates.append(back)
            nets.append(cost - back)
        net += nets
        # Payback pairs cost and savings of the same system size.
        for cost, o in product(nets, found):
            paybacks.append((cost / o.savings).quantize(Decimal("0.1"), ROUND_HALF_UP) if o.savings > 0 else None)
            breaks.append(st.break_even_year(cost, o.savings, degradation, horizon))
    return Path(key, Range.of(gross), Range.of(rebates), Range.of(net), Range.of([o.savings for o in outcomes]),
                _best_worst(paybacks), _best_worst(breaks), Range.of([o.offset for o in outcomes], ONE),
                Range.of([o.credited for o in outcomes], ONE), conditions)


@dataclass(frozen=True)
class Design:
    """A finished design with its own price, from the upload-to-quote flow."""
    kw: Decimal
    production: Range            # kWh a year
    price: Decimal               # before tax
    battery_price: Decimal = ZERO


def evaluate_design(req: EstimateRequest, design: Design, rule: RuleVersion, on: date) -> tuple[Path, ...]:
    """The same provincial paths as a ballpark, for one real design and price instead of a guess."""
    if req.annual_kwh is None:
        raise InputError("the home's yearly use is needed")
    if rule.province != req.province or not rule.is_effective(on) or rule.is_stale(on):
        raise InputError("no current rule for this province")
    b = _Builder(req, rule)
    cases = b.cases(req.annual_kwh, design.kw, (design.production.low, design.production.high))
    costs = [(design.kw, design.price, design.battery_price)]
    return tuple(_make_path(key, value, rebate_fn, conditions, [(cases, costs)], rule)
                 for key, value, rebate_fn, _, conditions in b.paths())


def build_estimate(req: EstimateRequest, rule: RuleVersion | None, on: date) -> Estimate:
    if rule is None:
        return booking_only(req, None, "no_current_rule")
    if rule.province != req.province or not rule.is_effective(on):
        raise InputError("rule version does not match the request")
    if rule.is_stale(on):
        return booking_only(req, rule, "rule_past_review_date")

    b = _Builder(req, rule)
    kwh_low, kwh_mid, kwh_high = b.usage()
    if kwh_low <= 0:
        return booking_only(req, rule, "bill_too_small")

    roof = rule.value("roof")
    capacity = sz.roof_capacity_kw(req.roof_area_m2, Decimal(roof["usable_fraction"]), Decimal(roof["kw_per_m2"]))
    offset = min(req.target_offset, rule.dec("max_offset"))

    def fit(kwh: Decimal) -> Decimal:
        return sz.round_kw(min(sz.size_from_yield(kwh, b.yield_kwh, offset), capacity))

    kw_low, kw, kw_high = fit(kwh_low), fit(kwh_mid), fit(kwh_high)
    if kw_low < rule.dec("min_system_kw"):
        return booking_only(req, rule, "system_too_small")

    price = req.price_per_watt or Range(*rule.pair("price_per_watt"))
    prices = (price.low * 1000, price.high * 1000)
    sizes = [(kwh_low, kw_low), (kwh_mid, kw), (kwh_high, kw_high)]
    grid = {k: b.cases(*k) for k in dict.fromkeys(sizes)}
    paths = []
    for key, value, rebate_fn, extra, conditions in b.paths():
        groups = [(cases, [(kw_, kw_ * per_kw + add_on, add_on) for per_kw, add_on in zip(prices, extra, strict=True)])
                  for (_, kw_), cases in grid.items()]
        paths.append(_make_path(key, value, rebate_fn, conditions, groups, rule))

    every = [c for cases in grid.values() for c in cases]
    factor = rule.dec("carbon_kg_per_kwh")
    notes = ["Before sales tax on the system. Roof direction, shade and snow change the result.",
             "Solar yield comes from a second-hand copy of a federal table, not a site study."]
    if req.monthly_bill is not None:
        notes.append("Yearly use is worked out from the bill. A yearly kWh figure gives a tighter range.")
    if not b.city_known:
        notes.append(f"No yield on file for this city, so {b.city.title()} was used.")
    return Estimate(
        LABEL, "ballpark", None, rule.version_id, rule.sha256, req.province, b.city,
        Range.of([kwh_low, kwh_high], ONE), req.monthly_bill is not None, kw, Range(kw_low, kw_high),
        capacity.quantize(CENT), sz.size_from_yield(kwh_mid, b.yield_kwh, offset) > capacity,
        Range.of([c.solar for c in every], ONE), Range.of([c.share for c in every], Decimal("0.0001")),
        Range.of([c.solar * factor for c in every], ONE), tuple(paths), tuple(notes))


def estimate(req: EstimateRequest, book: RuleBook, on: date) -> Estimate:
    return build_estimate(req, book.select(req.province, on), on)
