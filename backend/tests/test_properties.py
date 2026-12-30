from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from hypothesis import given, settings
from hypothesis import strategies as s

from app.engine import settlement as st
from app.engine.estimate import LABEL, EstimateRequest, Range, estimate
from app.engine.rules import LOCK_FILE, STATUSES, RuleBook, RuleError, RuleVersion, load_payloads, verify_lock

BOOK = RuleBook.from_files()
DAY = date(2027, 1, 5)
CITIES = {"ON": ["Toronto", "Ottawa", "Sudbury"], "AB": ["Calgary", "Edmonton"], "BC": ["Vancouver", "Victoria"]}


@s.composite
def requests(draw):
    province = draw(s.sampled_from(sorted(CITIES)))
    use = ({"annual_kwh": draw(s.decimals(500, 60000, places=0))} if draw(s.booleans())
           else {"monthly_bill": draw(s.decimals(20, 1500, places=2))})
    price = None
    if draw(s.booleans()):
        low = draw(s.decimals("1.00", "4.00", places=2))
        price = Range(low, low + draw(s.decimals("0", "2", places=2)))
    plan = draw(s.sampled_from(["unknown", "default_rate", "solar_club", "written_rate"]))
    rate = s.decimals("0.02", "0.50", places=4)
    return EstimateRequest(
        province=province, city=draw(s.sampled_from(CITIES[province])),
        roof_area_m2=draw(s.decimals(5, 400, places=1)), target_offset=draw(s.decimals("0.3", "1.5", places=2)),
        battery_kwh=draw(s.sampled_from([D(0), D(5), D(13), D(40)])), alberta_plan=plan,
        written_import_rate=draw(rate), written_export_rate=draw(rate), price_per_watt=price, **use)


@settings(max_examples=400, deadline=None)
@given(requests())
def test_every_estimate_is_sane(req):
    e = estimate(req, BOOK, DAY)
    assert e.label == LABEL
    assert e.rule_version == BOOK.select(req.province, DAY).version_id and e.rule_sha256
    if e.mode == "booking_only":
        assert e.paths == () and e.system_kw is None and e.reason
        return
    assert e.system_kw_range.low <= e.system_kw <= e.system_kw_range.high <= e.roof_capacity_kw
    for p in e.paths:
        for r in (p.gross_cost, p.rebate, p.net_cost, p.annual_savings):
            assert r.low <= r.high
        assert p.gross_cost.low > 0 and p.net_cost.low > 0 and p.rebate.low >= 0
        assert p.rebate.high <= p.gross_cost.high / 2 + D("0.01")
        assert p.rebate.high <= 10000
        quick, slow = p.payback_years
        assert (slow is None) == (p.annual_savings.low <= 0)
        assert slow is None or 0 <= quick <= slow
        if req.alberta_plan != "written_rate" or req.province != "AB":
            assert p.annual_savings.low > 0
        best, worst = p.break_even_year
        if best is not None and worst is not None:
            assert best <= worst
        if best is not None:   # output falls each year, so break-even is never before simple payback
            assert best >= quick - D("0.1")
    keys = [p.key for p in e.paths]
    if req.province == "ON":
        assert keys == ["on_rebate", "on_net_metering"]
        rebate, metering = e.paths
        assert rebate.credited_kwh.high == 0      # never both the rebate and export credits
        assert metering.rebate.high == 0
        assert metering.annual_savings.high >= rebate.annual_savings.high
    else:
        assert all(p.rebate.high == 0 for p in e.paths)


@settings(max_examples=100, deadline=None)
@given(requests())
def test_same_input_same_output(req):
    assert estimate(req, BOOK, DAY) == estimate(req, BOOK, DAY)


months = s.lists(s.tuples(s.decimals(0, 3000, places=1), s.decimals(0, 3000, places=1)), min_size=12, max_size=12)
rates = s.lists(s.decimals("0.01", "0.50", places=3), min_size=12, max_size=12)


@given(months, rates, rates)
def test_alberta_ledger_never_loses_a_dollar(flows, buy, sell):
    ms = [st.Month(i, x, D(0), x, i) for i, x in flows]
    r = st.alberta_dollar_ledger(ms, buy, sell)
    assert r.credits_earned == r.credits_applied + r.yearly_payout
    assert r.yearly_payout >= 0 and r.credits_applied <= r.energy_charges


def test_alberta_ledger_carries_dollars_into_winter():
    # Sell 100 kWh at $0.30 = $30. Next month buy 200 kWh at $0.06 = $12. $18 is paid out.
    zero = st.Month(D(0), D(0), D(0), D(0), D(0))
    ms = [st.Month(D(0), D(100), D(0), D(100), D(0)), st.Month(D(200), D(0), D(0), D(0), D(200))] + [zero] * 10
    r = st.alberta_dollar_ledger(ms, [D("0.30"), D("0.06")] + [D(0)] * 10, [D("0.30"), D("0.06")] + [D(0)] * 10)
    assert (r.credits_applied, r.yearly_payout) == (12, 18)


def test_stale_rule_offers_booking_only():
    rule = BOOK.select("ON", DAY)
    req = EstimateRequest(province="ON", roof_area_m2=D(100), annual_kwh=D(9304))
    assert estimate(req, BOOK, rule.review_by).mode == "ballpark"
    e = estimate(req, BOOK, rule.review_by + timedelta(days=1))
    assert (e.mode, e.reason, e.rule_version) == ("booking_only", "rule_past_review_date", rule.version_id)
    assert e.paths == ()


def test_no_rule_or_withdrawn_rule_offers_booking_only():
    req = EstimateRequest(province="BC", roof_area_m2=D(100), annual_kwh=D(8072))
    assert estimate(req, BOOK, date(2026, 6, 30)).reason == "no_current_rule"
    assert estimate(req, BOOK, date(2026, 7, 1)).rule_version == "BC-2026.07.1"
    assert estimate(req, RuleBook.from_files({"BC-2026.07.1"}), DAY).reason == "no_current_rule"


def test_published_rules_cannot_change():
    payloads = load_payloads()
    import json
    lock = json.loads(LOCK_FILE.read_text())
    verify_lock(payloads, lock)
    payloads[0]["params"]["solar_club"]["value"]["high"] = "0.36"
    with pytest.raises(RuleError, match="was edited"):
        verify_lock(payloads, lock)
    with pytest.raises(RuleError, match="missing"):
        verify_lock(load_payloads()[1:], lock)
    with pytest.raises(RuleError, match="not locked"):
        verify_lock(load_payloads(), dict(list(lock.items())[1:]))
    rule = BOOK.select("AB", DAY)
    with pytest.raises(TypeError):
        rule.params["bill_multiplier"] = "2"
    with pytest.raises(TypeError):
        rule.value("solar_club")["high"] = "1"
    with pytest.raises(FrozenInstanceError):
        rule.version_id = "x"


def test_every_parameter_states_where_it_came_from():
    for payload in load_payloads():
        params = dict(payload["params"])
        params.pop("default_city"), params.pop("default_utility", None)
        for name, entry in [*params.pop("yields_kwh_per_kw").items(), *params.items()]:
            assert entry["status"] in STATUSES and entry["source"] and entry["verified_on"], name
            if entry["status"] == "verified":
                assert entry.get("url"), name


def test_versions_for_a_province_do_not_overlap():
    rules = sorted((RuleVersion.from_payload(p) for p in load_payloads()), key=lambda r: (r.province, r.effective_from))
    for a, b in zip(rules, rules[1:], strict=False):
        if a.province == b.province:
            assert a.effective_to is not None and a.effective_to < b.effective_from


def test_roof_flag_only_when_the_roof_is_the_limit():
    req = EstimateRequest(province="AB", city="Calgary", roof_area_m2=D(100), annual_kwh=D(10328))
    assert not estimate(req, BOOK, DAY).limited_by_roof
    assert estimate(replace(req, roof_area_m2=D(20)), BOOK, DAY).limited_by_roof
