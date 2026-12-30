"""Review and approval rules that the golden packs don't reach.

Contract v2.0.3 sections 2 and 5, and docs/chip-schema-conflicts.md sections 5.3 #1, #3 and #5.
Not covered, because Chip is still deciding them: how a line item is removed, and whether a known
quantity is kept on an unpriced row.
"""
import copy
import shutil

import pytest
from conftest import GOLDEN, RATE_CARD
from generate_golden import CALGARY, _pvsyst_pdf
from jsonschema import validate
from openpyxl import load_workbook
from reference_extraction import APPROVAL_CHECKLIST, AS_OF, ApprovalBlocked, approve, build_draft_quote, process_pack

OVERLAP = "Flat lines are set — confirm per_w_cad excludes inverter / labour / permits"  # contract section 5


def _codes(pack):
    return {f["code"] for f in pack["flags"]}


def _quote(golden_packs, **card):
    pack = copy.deepcopy(golden_packs["pvsyst_v8_calgary"][0])
    return pack, build_draft_quote(pack, rate_card={**RATE_CARD, **card})


@pytest.fixture
def unpriced(tmp_path):
    """The Calgary parts list with the price of its Labour row left blank."""
    folder = tmp_path / "pack"
    shutil.copytree(GOLDEN / "excel_layout_a_calgary", folder)
    book = load_workbook(folder / "calculation.xlsx")
    row = next(r for r in book.active.iter_rows() if r[0].value == "Labour")
    row[3].value = row[4].value = None
    book.save(folder / "calculation.xlsx")
    return process_pack(folder, CALGARY["address"], rate_card=RATE_CARD)


# ---------------------------------------------------------------- rows with no price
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
