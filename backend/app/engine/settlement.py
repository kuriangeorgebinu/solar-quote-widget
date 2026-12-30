"""How each province values solar for one year. Pure functions, Decimal only."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal(0)


@dataclass(frozen=True)
class Month:
    load: Decimal
    solar: Decimal
    used: Decimal      # solar used in the home as it is made
    exported: Decimal
    imported: Decimal


def split_months(consumption: Decimal, production: Decimal, load_shape: Sequence[Decimal],
                 solar_shape: Sequence[Decimal], share: Decimal) -> list[Month]:
    months = []
    for l_share, s_share in zip(load_shape, solar_shape, strict=True):
        load, solar = consumption * l_share, production * s_share
        used = min(solar * share, load)
        months.append(Month(load, solar, used, solar - used, load - used))
    return months


def self_consumption_share(ratio: Decimal, at_quarter: Decimal, at_full: Decimal) -> Decimal:
    """Smaller systems use more of their own power. Linear between 25% and 100% offset."""
    quarter = Decimal("0.25")
    r = min(max(ratio, quarter), Decimal(1))
    return at_quarter + (at_full - at_quarter) * (r - quarter) / (1 - quarter)


def ontario_net_metering(consumption: Decimal, production: Decimal, rate: Decimal) -> Decimal:
    """Exports earn a bill credit at the import rate. Credits last 12 months, are never paid
    out in cash, and so cannot be worth more than a year of the home's own use."""
    return min(consumption, production) * rate


def ontario_load_displacement(used_kwh: Decimal, rate: Decimal) -> Decimal:
    """Rebate path: no net-metering agreement, so surplus earns nothing."""
    return used_kwh * rate


@dataclass(frozen=True)
class LedgerResult:
    energy_charges: Decimal
    credits_earned: Decimal
    credits_applied: Decimal
    yearly_payout: Decimal

    @property
    def net_energy_cost(self) -> Decimal:
        return self.energy_charges - self.credits_applied - self.yearly_payout


def alberta_dollar_ledger(months: Sequence[Month], import_rates: Sequence[Decimal],
                          export_rates: Sequence[Decimal]) -> LedgerResult:
    """Credits are dollars, not banked kWh. They pay down later energy charges and whatever
    is left after 12 months is paid out."""
    charges = earned = applied = balance = ZERO
    for m, buy, sell in zip(months, import_rates, export_rates, strict=True):
        charge, credit = m.imported * buy, m.exported * sell
        balance += credit
        use = min(balance, charge)
        balance -= use
        charges, earned, applied = charges + charge, earned + credit, applied + use
    return LedgerResult(charges, earned, applied, balance)


def alberta_savings(months: Sequence[Month], ledger: LedgerResult, default_rate: Decimal,
                    delivery: Decimal, multiplier: Decimal) -> Decimal:
    """Against the same home on the default rate without solar. Credits carry no GST here."""
    load = sum((m.load for m in months), ZERO)
    imported = sum((m.imported for m in months), ZERO)
    before = load * (default_rate + delivery) * multiplier
    after = (ledger.energy_charges + imported * delivery) * multiplier
    return before - after + ledger.credits_applied + ledger.yearly_payout


@dataclass(frozen=True)
class CycleBilling:
    offset_kwh: Decimal
    surplus_kwh: Decimal


def bc_billing_cycles(months: Sequence[Month]) -> CycleBilling:
    """RS 2289: solar offsets use within the cycle; only the cycle's surplus is credited."""
    offset = sum((min(m.load, m.solar) for m in months), ZERO)
    surplus = sum((max(m.solar - m.load, ZERO) for m in months), ZERO)
    return CycleBilling(offset, surplus)


def bc_savings(billing: CycleBilling, retail: Decimal, export: Decimal, multiplier: Decimal) -> Decimal:
    return billing.offset_kwh * retail * multiplier + billing.surplus_kwh * export


def capped_rebate(units: Decimal, per_unit: Decimal, maximum: Decimal, cost: Decimal,
                  max_share: Decimal) -> Decimal:
    return min(units * per_unit, maximum, cost * max_share)


def break_even_year(net_cost: Decimal, first_year: Decimal, degradation: Decimal, horizon: int) -> int | None:
    """First year in which total savings cover the net cost, with output falling each year."""
    if net_cost <= 0:
        return 0
    total, saving = ZERO, first_year
    for year in range(1, horizon + 1):
        total += saving
        if total >= net_cost:
            return year
        saving *= 1 - degradation
    return None
