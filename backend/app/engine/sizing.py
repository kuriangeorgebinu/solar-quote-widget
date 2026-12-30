"""Bill -> annual kWh -> system size. Pure functions, Decimal only."""
from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

DAYS = Decimal(365)
KW_STEP = Decimal("0.1")


def sun_hours(yield_kwh_per_kw: Decimal, performance_ratio: Decimal) -> Decimal:
    """Peak sun-hours a day implied by a yield figure."""
    return yield_kwh_per_kw / (DAYS * performance_ratio)


def size_from_sun_hours(annual_kwh: Decimal, hours: Decimal, performance_ratio: Decimal,
                        offset: Decimal = Decimal(1)) -> Decimal:
    """kW = annual kWh x offset / (sun-hours x 365 x system losses). Not rounded."""
    return annual_kwh * offset / (hours * DAYS * performance_ratio)


def size_from_yield(annual_kwh: Decimal, yield_kwh_per_kw: Decimal,
                    offset: Decimal = Decimal(1)) -> Decimal:
    """The same formula: yield is sun-hours x 365 x system losses."""
    return annual_kwh * offset / yield_kwh_per_kw


def round_kw(kw: Decimal) -> Decimal:
    """Always down, so rounding can never pass the roof limit or the home's own use."""
    return kw.quantize(KW_STEP, rounding=ROUND_DOWN)


def roof_capacity_kw(area_m2: Decimal, usable_fraction: Decimal, kw_per_m2: Decimal) -> Decimal:
    return area_m2 * usable_fraction * kw_per_m2


def annual_kwh_from_bill(monthly_bill: Decimal, multiplier: Decimal, fixed: Decimal,
                         variable_rate: Decimal) -> Decimal:
    """Strip tax and rebate, then fixed charges, then divide by the all-in per-kWh rate."""
    usage_charge = monthly_bill / multiplier - fixed
    return max(usage_charge, Decimal(0)) / variable_rate * 12
