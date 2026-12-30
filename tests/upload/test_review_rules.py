"""Review and approval rules that the golden packs don't reach.

Contract v2.0.4 sections 2 and 5, docs/chip-schema-conflicts.md sections 5.3 #1, #3 and #5, and
docs/chip-followup-decisions.md sections 2 and 4. Removing a line item (section 1) is an API action
with no code yet, so its tests come with the API.
"""
import copy
import shutil

import pytest
from conftest import GOLDEN, RATE_CARD
from generate_golden import CALGARY, TORONTO, _excel, _pvsyst_pdf
from jsonschema import validate
from openpyxl import load_workbook
from reference_extraction import APPROVAL_CHECKLIST, AS_OF, ApprovalBlocked, approve, build_draft_quote, correct_field, process_pack

OVERLAP = "Flat lines are set — confirm per_w_cad excludes inverter / labour / permits"  # contract section 5


def _codes(pack):
    return {f["code"] for f in pack["flags"]}


def _quote(golden_packs, **card):
    pack = copy.deepcopy(golden_packs["pvsyst_v8_calgary"][0])
    return pack, build_draft_quote(pack, rate_card={**RATE_CARD, **card})


def _blank_labour_row(folder, *columns):
    """The Calgary parts list with the given cells of its Labour row left blank."""
    shutil.copytree(GOLDEN / "excel_layout_a_calgary", folder)
    book = load_workbook(folder / "calculation.xlsx")
    row = next(r for r in book.active.iter_rows() if r[0].value == "Labour")
    for column in columns:
        row[column].value = None
    book.save(folder / "calculation.xlsx")
    return process_pack(folder, CALGARY["address"], rate_card=RATE_CARD)


@pytest.fixture
def unpriced(tmp_path):
    return _blank_labour_row(tmp_path / "pack", 3, 4)


# ---------------------------------------------------------------- rows with no price
@pytest.mark.parametrize("columns, quantity", [((3, 4), 1), ((2, 3, 4), None)])
def test_unpriced_row_keeps_its_quantity_only_when_known(tmp_path, schema, columns, quantity):
    pack, _ = _blank_labour_row(tmp_path / "pack", *columns)
    validate(instance=pack, schema=schema)
    row = next(i for i in pack["line_items"] if i["description"].startswith("Labour"))
    assert (row["quantity"], row["unit_price_cad"], row["extended_cad"]) == (quantity, None, None)


def test_unpriced_row_is_kept_and_flagged_for_review(unpriced, schema):
    pack, draft = unpriced
    validate(instance=pack, schema=schema)
    assert len(pack["line_items"]) == len(CALGARY["bom"]), "the row must not be dropped"
    row = next(i for i in pack["line_items"] if i["description"].startswith("Labour"))
    assert row["unit_price_cad"] is None and row["extended_cad"] is None
    flags = [f for f in pack["flags"] if f["code"] == "unpriced_line_item"]
    assert len(flags) == 1 and "Labour" in flags[0]["message"]
    assert pack["status"] == "needs_review"
    # Without the $32,000 row the list is 13% low. A partial total must not be compared.
    assert draft["bom_total_cad"] == pytest.approx(208000.00)
    assert "price_mismatch" not in _codes(pack)


def test_unpriced_row_refuses_approval(unpriced):
    pack, draft = unpriced
    assert draft is not None, "the refusal must come from the unpriced row, not from a missing draft"
    with pytest.raises(ApprovalBlocked, match="unpriced"):
        approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)


# ---------------------------------------------------------------- low confidence
@pytest.mark.parametrize("field", ["system_kwp", "module_count", "annual_yield_kwh"])
def test_low_confidence_value_refuses_approval_until_confirmed(golden_packs, field):
    pack, draft = _quote(golden_packs)
    pack["fields"][field]["confidence"] = "low"
    with pytest.raises(ApprovalBlocked, match=field):
        approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)
    pack["fields"][field]["confidence"] = "high"
    assert approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)["status"] == "approved"


# ---------------------------------------------------------------- rate card warnings
@pytest.mark.parametrize("line", ["inverter_flat_cad", "labour_flat_cad", "permits_flat_cad"])
def test_any_flat_line_warns_of_overlap_without_blocking(golden_packs, schema, line):
    pack, draft = _quote(golden_packs, **{line: 5000})
    validate(instance=pack, schema=schema)
    assert any(f["code"] == "rate_card_overlap" and OVERLAP in f["message"] for f in pack["flags"])
    assert any(OVERLAP in w for w in draft["warnings"])
    assert draft["subtotal_cad"] == pytest.approx(245000.00)
    assert approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)["status"] == "approved"


def test_no_flat_line_gives_no_overlap_warning(golden_packs):
    pack, draft = _quote(golden_packs)
    assert "rate_card_overlap" not in _codes(pack)
    assert draft["warnings"] == []


@pytest.mark.parametrize("review_by, stale", [("2026-12-29", True), (AS_OF, False), ("2026-12-31", False)])
def test_rate_card_is_stale_only_after_its_review_date(golden_packs, schema, review_by, stale):
    assert AS_OF == "2026-12-30", "the dates above are the day before, the day of and the day after"
    pack, draft = _quote(golden_packs, review_by=review_by)
    validate(instance=pack, schema=schema)
    assert ("stale_rate_card" in _codes(pack)) is stale
    assert any("review date" in w for w in draft["warnings"]) is stale
    assert approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)["status"] == "approved"


# ---------------------------------------------------------------- specific yield
# 145,000 kWh / 120 kWp = 1,208.3. The 5% limits are 1,147.9 and 1,268.8.
@pytest.mark.parametrize("printed, mismatch", [(1147, True), (1148, False), (1208, False), (1268, False), (1269, True)])
def test_printed_specific_yield_must_be_within_5_percent(tmp_path, printed, mismatch):
    _pvsyst_pdf(tmp_path / "pvsyst-report.pdf", {**CALGARY, "specific_yield": printed}, "8.0")
    pack, draft = process_pack(tmp_path, CALGARY["address"], rate_card=RATE_CARD)
    assert pack["fields"]["specific_yield_kwh_per_kwp"]["value"] == printed
    assert ("yield_mismatch" in _codes(pack)) is mismatch
    assert pack["status"] == ("blocked" if mismatch else "ready")
    assert (draft is None) is mismatch


def test_missing_specific_yield_never_blocks(golden_packs):
    pack, draft, _ = golden_packs["excel_layout_a_calgary"]
    assert "specific_yield_kwh_per_kwp" not in pack["fields"]
    assert "specific_yield_kwh_per_kwp" not in pack["missing"]
    assert pack["status"] == "ready" and draft is not None


# ---------------------------------------------------------------- battery with no nameplate capacity
# The five expectations in docs/chip-followup-decisions.md section 4. Toronto: 200 kWp = $400,000,
# plus 20 kWh x $1,300 = $26,000 for the battery, plus 13% tax.
MAKE = ["Manufacturer Tesla", "Model Powerwall 3"]
STORED = ["Stored energy 18,000 kWh"]


def _toronto(tmp_path, battery):
    _pvsyst_pdf(tmp_path / "pvsyst-report.pdf", TORONTO, "7.4", battery=battery)
    return process_pack(tmp_path, TORONTO["address"], rate_card=RATE_CARD)


def _assert_battery_gap(pack, draft, schema):
    validate(instance=pack, schema=schema)
    flags = [f for f in pack["flags"] if f["code"] == "battery_capacity_missing"]
    assert len(flags) == 1 and flags[0]["fields"] == ["battery_kwh"]
    assert pack["status"] == "needs_review"
    assert "battery_kwh" in pack["missing"] and "battery_kwh" not in pack["fields"]
    assert draft["battery_cad"] == 0
    assert draft["total_cad"] == pytest.approx(452000.00)
    with pytest.raises(ApprovalBlocked, match="battery capacity missing"):
        approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)


@pytest.mark.parametrize("block", [MAKE + STORED, STORED, MAKE], ids=["make+stored", "stored", "make"])
def test_battery_without_nameplate_capacity_needs_review(tmp_path, schema, block):
    _assert_battery_gap(*_toronto(tmp_path, ["Battery:", *block]), schema)


def test_entering_the_nameplate_capacity_clears_the_flag_and_prices_the_battery(tmp_path, schema):
    pack, _ = _toronto(tmp_path, ["Battery:", *MAKE, *STORED])
    correct_field(pack, "battery_kwh", 20)
    draft = build_draft_quote(pack, rate_card=RATE_CARD)
    validate(instance=pack, schema=schema)
    assert pack["flags"] == [] and pack["missing"] == [] and pack["status"] == "ready"
    assert draft["battery_cad"] == pytest.approx(26000.00)
    assert draft["total_cad"] == pytest.approx(481380.00)
    assert approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)["status"] == "approved"


def test_job_with_no_battery_raises_nothing(tmp_path):
    pack, draft = _toronto(tmp_path, [])
    assert pack["flags"] == [] and pack["missing"] == [] and pack["status"] == "ready"
    assert draft["total_cad"] == pytest.approx(452000.00)


@pytest.mark.parametrize("layout", ["A", "B"])
def test_parts_list_battery_without_kwh_needs_review(tmp_path, schema, layout):
    bom = [("Battery", "Tesla Powerwall 3", q, p) if item == "Battery" else (item, d, q, p) for item, d, q, p in TORONTO["bom"]]
    _excel(tmp_path / "calculation.xlsx", {**TORONTO, "bom": bom}, layout)
    _assert_battery_gap(*process_pack(tmp_path, TORONTO["address"], rate_card=RATE_CARD), schema)


def test_battery_with_nameplate_capacity_is_priced_with_no_flag(tmp_path):
    pack, draft = _toronto(tmp_path, ["Battery:", *MAKE, "Nominal capacity 20 kWh", *STORED])
    assert pack["fields"]["battery_kwh"]["value"] == 20, "never the stored energy figure"
    assert pack["flags"] == [] and pack["status"] == "ready"
    assert draft["total_cad"] == pytest.approx(481380.00)
