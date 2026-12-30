"""Province cases worked out by hand. Expected numbers are literals, not engine output.

Shared set-up: annual kWh is chosen so that the size is exactly 8.0 kW (yield x 8), so
solar / use is 0.85 at the low yield factor and 1.05 at the high one.
Share of solar used at home:
  ratio 0.85: low  0.52 - 0.22 x (0.60 / 0.75) = 0.344    high 0.80 - 0.30 x 0.80 = 0.56
  ratio 1.05 (counted as 1.00): low 0.30                  high 0.50
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.engine import sizing
from app.engine.estimate import LABEL, EstimateRequest, Range, estimate
from app.engine.rules import RuleBook

BOOK = RuleBook.from_files()
DAY = date(2027, 1, 5)


def run(on=DAY, **kw):
    kw.setdefault("roof_area_m2", D(100))
    return estimate(EstimateRequest(**kw), BOOK, on)


def rng(low, high):
    return Range(D(low), D(high))


def path(result, key):
    return next(p for p in result.paths if p.key == key)


def test_sizing_formula_is_the_same_with_sun_hours_or_yield():
    # Toronto: 1163 / (365 x 0.75) = 4.2484 sun-hours. 9304 / (4.2484 x 365 x 0.75) = 8.000 kW
    hours = sizing.sun_hours(D(1163), D("0.75"))
    assert hours.quantize(D("0.0001")) == D("4.2484")
    assert sizing.size_from_sun_hours(D(9304), hours, D("0.75")).quantize(D("0.0001")) == D("8.0000")
    assert sizing.size_from_yield(D(9304), D(1163)) == 8


def test_ontario_toronto():
    e = run(province="ON", city="Toronto", annual_kwh=D(9304))
    assert (e.label, e.rule_version) == (LABEL, "ON-2026.11.1")
    assert e.system_kw == D("8.0")
    # 8 x 1163 = 9304; x 0.85 = 7908.4; x 1.05 = 9769.2
    assert e.annual_production_kwh == rng(7908, 9769)
    # 7908.4 x 0.073313 = 579.8; 9769.2 x 0.073313 = 716.2
    assert e.carbon_kg_per_year == rng(580, 716)
    assert [p.key for p in e.paths] == ["on_rebate", "on_net_metering"]

    r = path(e, "on_rebate")
    # 8000 W x 2.42 = 19,360; x 3.50 = 28,000. Rebate: 8 x 1000 = 8000, capped at 5000
    assert r.gross_cost == rng("19360.00", "28000.00")
    assert r.rebate == rng("5000.00", "5000.00")
    assert r.net_cost == rng("14360.00", "23000.00")
    # Low:  7908.4 x 0.344 = 2720.4896 kWh x (0.112 + 0.015) x 0.973 = 336.17
    # High: 9769.2 x 0.50  = 4884.6    kWh x (0.132 + 0.035) x 0.973 = 793.70
    assert r.annual_savings == rng("336.17", "793.70")
    assert r.payback_years == (D("18.1"), D("68.4"))       # 14360 / 793.70; 23000 / 336.17
    assert r.credited_kwh == rng(0, 0)

    n = path(e, "on_net_metering")
    assert n.rebate == rng("0.00", "0.00")
    # Low: 7908.4 x 0.123571 = 977.25. High is held to the home's own 9304 x 0.162491 = 1511.82
    assert n.annual_savings == rng("977.25", "1511.82")
    assert n.payback_years == (D("12.8"), D("28.7"))       # 19360 / 1511.82; 28000 / 977.25


def test_ontario_rebate_half_of_cost_cap_and_battery():
    # 2326 kWh -> 2.0 kW. At $1.50/W cost is 3000, so half (1500) beats 2 x 1000 = 2000.
    # At $3.00/W cost is 6000, half is 3000, so the per-kW amount (2000) applies.
    e = run(province="ON", city="toronto", annual_kwh=D(2326), price_per_watt=rng("1.50", "3.00"))
    assert path(e, "on_rebate").rebate == rng("1500.00", "2000.00")
    # 20 kWh battery: 20 x 300 = 6000, capped at 5000. With solar's 5000 the total is 10,000.
    e = run(province="ON", city="toronto", annual_kwh=D(9304), battery_kwh=D(20))
    r = path(e, "on_rebate")
    assert r.rebate == rng("10000.00", "10000.00")
    assert r.gross_cost == rng("37360.00", "58000.00")  # 19360 + 20 x 900; 28000 + 20 x 1500
    # 10 kWh battery: 3000. The net-metering path never includes the battery.
    e = run(province="ON", city="toronto", annual_kwh=D(9304), battery_kwh=D(10))
    assert path(e, "on_rebate").rebate == rng("8000.00", "8000.00")
    assert path(e, "on_net_metering").gross_cost == rng("19360.00", "28000.00")


def test_alberta_calgary_default_rate_2027():
    e = run(province="AB", city="Calgary", annual_kwh=D(10328))
    assert (e.rule_version, e.system_kw) == ("AB-2027.01.1", D("8.0"))
    assert e.annual_production_kwh == rng(8779, 10844)  # 8778.8; 10844.4
    assert e.carbon_kg_per_year == rng(3038, 3753)
    p = path(e, "ab_default_rate")
    assert p.gross_cost == rng("19200.00", "24800.00")
    # Low:  used 8778.8 x 0.344 = 3019.9072 x (0.1085 + 0.030) x 1.05 = 439.17
    #       sold 5758.8928 x 0.1085 = 624.84                          -> 1064.01
    # High: used 5422.2 x (0.1085 + 0.055) x 1.05 = 930.856
    #       sold 5422.2 x 0.1085 = 588.309                            -> 1519.16
    assert p.annual_savings == rng("1064.01", "1519.16")
    assert "not a guaranteed solar payout" in p.conditions[0]


def test_alberta_rate_changes_overnight_on_january_1():
    kw = dict(province="AB", city="Calgary", annual_kwh=D(10328), alberta_plan="default_rate")
    before, after = run(on=date(2026, 12, 31), **kw), run(on=date(2027, 1, 1), **kw)
    assert (before.rule_version, after.rule_version) == ("AB-2025.01.1", "AB-2027.01.1")
    # 12.06 cents: low 3019.9072 x 0.1506 x 1.05 + 5758.8928 x 0.1206 = 477.538 + 694.522
    #              high 5422.2 x 0.1756 x 1.05 + 5422.2 x 0.1206      = 999.745 + 653.917
    assert before.paths[0].annual_savings == rng("1172.06", "1653.66")
    assert after.paths[0].annual_savings == rng("1064.01", "1519.16")


def test_alberta_two_rate_plan():
    # High-rate months (Apr-Sep) hold 0.624 of the solar and 0.467 of the use.
    # In each of those months the home sells more than it buys, so the high rate is chosen.
    # No month's home use of solar reaches that month's total use, so season totals are enough.
    use, corners = D(10328), []
    for solar, share in [("8778.8", "0.344"), ("8778.8", "0.56"), ("10844.4", "0.30"), ("10844.4", "0.50")]:
        solar, share = D(solar), D(share)
        summer, winter = solar * D("0.624"), solar * D("0.376")
        buy_s, buy_w = use * D("0.467") - summer * share, use * D("0.533") - winter * share
        sold = summer * (1 - share) * D("0.35") + winter * (1 - share) * D("0.059")
        for delivery in (D("0.030"), D("0.055")):
            old = use * (D("0.1085") + delivery) * D("1.05")
            new = (buy_s * D("0.35") + buy_w * D("0.059") + (buy_s + buy_w) * delivery) * D("1.05")
            corners.append(old - new + sold)
    e = run(province="AB", city="Calgary", annual_kwh=use, alberta_plan="solar_club")
    assert [p.key for p in e.paths] == ["ab_solar_club"]
    assert e.paths[0].annual_savings == rng("1306.57", "2050.42")
    assert e.paths[0].annual_savings == Range.of(corners)


def test_alberta_two_rate_plan_stays_on_the_low_rate_when_buying_more_than_selling():
    # 2.0 kW against 10,328 kWh a year: the home buys far more than it sells in every month.
    e = run(province="AB", city="Calgary", annual_kwh=D(10328), alberta_plan="solar_club", target_offset=D("0.25"))
    # Solar 2194.7 (ratio 0.2125) and 2711.1 (0.2625). Moving all purchases from 10.85 to 5.9 cents
    # saves 10328 x 0.0495 x 1.05 = 536.80 before any solar, so savings must be above that.
    assert e.system_kw == D("2.0")
    assert e.paths[0].annual_savings.low > D("536.80")


def test_bc_vancouver_rs2289():
    e = run(province="BC", city="Vancouver", annual_kwh=D(8072))
    assert (e.rule_version, e.system_kw) == ("BC-2026.07.1", D("8.0"))
    p = path(e, "bc_rs2289")
    assert p.gross_cost == rng("20800.00", "26160.00")
    # As shares of yearly use, month by month min(use, solar):
    # 0.85: .0255 .0442 .07225 .078 .075 .075 .082 .082 .075 .05015 .02465 .01445 = .6982, surplus .1518
    # 1.05: .0315 .0546 .088   .078 .075 .075 .082 .082 .075 .06195 .03045 .01785 = .75135, surplus .29865
    assert p.offset_kwh == rng(5636, 6065)              # 8072 x .6982; 8072 x .75135
    assert p.credited_kwh == rng(1225, 2411)            # 8072 x .1518; 8072 x .29865
    # Low  5635.8704 x 0.1187 x 1.05 + 1225.3296 x 0.10 = 702.427 + 122.533
    # High 6064.8972 x 0.1408 x 1.05 + 2410.7028 x 0.10 = 896.634 + 241.070
    assert p.annual_savings == rng("824.96", "1137.70")


def test_bill_to_annual_kwh_ontario():
    # $150 / 0.973 = 154.162. Middle: (154.162 - 40) / 0.147 x 12 = 9319 kWh -> 8.0 kW
    # Low:  (154.162 - 50) / 0.167 x 12 = 7485.   High: (154.162 - 30) / 0.127 x 12 = 11732
    e = run(province="ON", city="Toronto", monthly_bill=D(150))
    assert e.usage_from_bill and e.annual_kwh == rng(7485, 11732)
    assert e.system_kw == D("8.0")
    assert e.system_kw_range == rng("6.4", "10.0")      # 7485 / 1163 = 6.43; 11732 / 1163 = 10.08


def test_roof_limit():
    # 30 m2 x 0.70 x 0.20 = 4.2 kW, below the 8.0 kW the home would need
    e = run(province="ON", city="Toronto", annual_kwh=D(9304), roof_area_m2=D(30))
    assert e.system_kw == e.roof_capacity_kw == D("4.2") and e.limited_by_roof


@pytest.mark.parametrize("city,kwh", [("Calgary", 1291), ("Edmonton", 1244), ("Toronto", 1163)])
def test_desk_validated_yields(city, kwh):
    rule = BOOK.select("ON" if city == "Toronto" else "AB", DAY)
    entry = rule.params["yields_kwh_per_kw"][city.lower()]
    assert D(entry["value"]) == kwh
    assert entry["status"] == "secondary" and "NOT a fresh NRCan" in entry["note"]
