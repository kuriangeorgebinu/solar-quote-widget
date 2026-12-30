"""Review and approval rules that the golden packs don't reach.

Contract v2.0.6 sections 2, 3 and 5, docs/chip-schema-conflicts.md sections 5.3 #1, #3 and #5,
docs/chip-followup-decisions.md, docs/chip-battery-followups.md and docs/chip-multi-battery.md
(which replaces what the earlier one said about removing one of two battery rows). There is no API code yet, so
corrections and removals are tested on the oracle's own edit functions.
"""
import copy
import shutil

import pytest
from conftest import GOLDEN, RATE_CARD
from generate_golden import CALGARY, TORONTO, _excel, _pvsyst_pdf
from jsonschema import validate
from openpyxl import load_workbook
from reference_extraction import (APPROVAL_CHECKLIST, AS_OF, ApprovalBlocked, EditRefused, approve, build_draft_quote,
                                  correct_field, process_pack, remove_item)
from reportlab.pdfgen import canvas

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


# ---------------------------------------------------------------- docs/chip-battery-followups.md section 1
@pytest.mark.parametrize("line, kwh, price", [("Nominal capacity 13.5 kWh", 13.5, 17550.00), ("Nominal capacity 13.55 kWh", 13.55, 17615.00),
                                              ("Capacity: 1,013.5 kWh", 1013.5, 1317550.00), ("Nominal capacity 20 kWh", 20, 26000.00)])
def test_decimal_capacity_is_read_and_priced(tmp_path, line, kwh, price):
    pack, draft = _toronto(tmp_path, ["Battery:", line])
    got = pack["fields"]["battery_kwh"]["value"]
    assert got == kwh and type(got) is type(kwh)
    assert draft["battery_cad"] == pytest.approx(price)
    assert pack["flags"] == [] and pack["status"] == "ready"


def test_decimal_capacity_in_a_parts_list(tmp_path):
    pack, draft = _toronto_list(tmp_path, [("Battery", "Tesla Powerwall 3 13.5 kWh", 1, 17550.00)])
    assert pack["fields"]["battery_kwh"]["value"] == 13.5
    assert pack["fields"]["battery_make_model"]["value"] == "Tesla Powerwall 3"
    assert draft["battery_cad"] == pytest.approx(17550.00)
    assert pack["flags"] == [] and pack["status"] == "ready"


@pytest.mark.parametrize("block", [["Battery: 48 V DC coupled"], ["Battery:", "48 V DC coupled"],
                                   ["Battery:", "No battery on the east roof", "48 V DC coupled"]])
def test_any_battery_section_with_content_counts_as_a_battery(tmp_path, schema, block):
    _assert_battery_gap(*_toronto(tmp_path, block), schema)


@pytest.mark.parametrize("block", [["Battery:"], ["Battery:", "No battery installed"], ["Battery: No battery installed"],
                                   ["Battery:", "None"], ["Battery:", "System without battery"], ["Battery:", "NOT INSTALLED"]])
def test_empty_or_negative_battery_section_is_no_battery(tmp_path, block):
    pack, draft = _toronto(tmp_path, block)
    assert pack["flags"] == [] and pack["missing"] == [] and pack["status"] == "ready"
    assert draft["total_cad"] == pytest.approx(452000.00)


def test_stored_energy_outside_a_battery_section_is_ignored(tmp_path):
    _pvsyst_pdf(tmp_path / "pvsyst-report.pdf", {**TORONTO, "tilt_deg": "15 deg / Stored energy 18,000 kWh, tilt 15"}, "7.4", battery=[])
    pack, _ = process_pack(tmp_path, TORONTO["address"], rate_card=RATE_CARD)
    assert "battery_capacity_missing" not in _codes(pack)


# ---------------------------------------------------------------- section 2: flags carry their source
def _toronto_list(folder, battery_rows, layout="A"):
    """The Toronto parts list with its Battery row replaced by the given rows."""
    bom = [row for row in TORONTO["bom"] if row[0] != "Battery"] + battery_rows
    _excel(folder / "calculation.xlsx", {**TORONTO, "bom": bom}, layout)
    return process_pack(folder, TORONTO["address"], rate_card=RATE_CARD)


@pytest.mark.parametrize("block, quoted", [
    (["Manufacturer Tesla", "Model Powerwall 3", "Stored energy 18,000 kWh"], "Stored energy 18,000 kWh"),
    (["48 V DC coupled", "Manufacturer Tesla", "Model Powerwall 3"], "Manufacturer Tesla"),
    (["48 V DC coupled", "Lithium"], "48 V DC coupled")])
def test_battery_flag_quotes_the_best_line(tmp_path, block, quoted):
    pack, _ = _toronto(tmp_path, ["Battery:", *block])
    assert pack["flags"][0]["source"] == {"file": "pvsyst-report.pdf", "page": 1, "snippet": quoted}


def test_stored_energy_on_a_later_page_beats_the_maker_on_an_earlier_one(tmp_path):
    pdf = canvas.Canvas(str(tmp_path / "pvsyst-report.pdf"))
    for page in (["PVsyst V7.4", "Pnom total 200 kWp", "Battery:", "Manufacturer Tesla"], ["Battery:", "Stored energy 18,000 kWh"]):
        for n, line in enumerate(page):
            pdf.drawString(72, 750 - 18 * n, line)
        pdf.showPage()
    pdf.save()
    pack, _ = process_pack(tmp_path, TORONTO["address"], rate_card=RATE_CARD)
    source = next(f for f in pack["flags"] if f["code"] == "battery_capacity_missing")["source"]
    assert (source["page"], source["snippet"]) == (2, "Stored energy 18,000 kWh")


def test_battery_flag_from_a_parts_list_cites_the_cell(tmp_path):
    pack, _ = _toronto_list(tmp_path, [("Battery", "Tesla Powerwall 3", 1, 26000.00)])
    source = next(f for f in pack["flags"] if f["code"] == "battery_capacity_missing")["source"]
    row = next(r for r in load_workbook(tmp_path / "calculation.xlsx")["BOM"].iter_rows() if r[0].value == "Battery")
    assert (source["file"], source["page"]) == ("calculation.xlsx", f"BOM!{row[0].coordinate}")
    assert "Tesla Powerwall 3" in source["snippet"]


def test_unpriced_row_flag_cites_its_row(unpriced):
    flag = next(f for f in unpriced[0]["flags"] if f["code"] == "unpriced_line_item")
    assert flag["source"]["page"].startswith("BOM!A") and "Labour" in flag["source"]["snippet"]


def test_every_document_flag_carries_a_source(golden_packs, schema):
    seen = set()
    for name, (pack, _, _) in golden_packs.items():
        files = {p.name for p in (GOLDEN / name).iterdir()}
        for flag in pack["flags"]:
            assert flag["source"]["file"] in files, f"{name}: {flag['code']}"
            seen.add(flag["code"])
    assert seen == {"scan_degraded", "count_mismatch", "address_mismatch", "refused", "marketing_price_ignored"}


def test_price_mismatch_carries_a_source_and_clears_on_rebuild(golden_packs, schema):
    pack = copy.deepcopy(golden_packs["multi_calgary"][0])
    price = pack["line_items"][0]["extended_cad"]
    pack["line_items"][0]["extended_cad"] = price * 1.5
    build_draft_quote(pack, rate_card=RATE_CARD)
    validate(instance=pack, schema=schema)
    assert pack["flags"][0]["code"] == "price_mismatch" and pack["flags"][0]["source"]["file"] == "calculation.xlsx"
    pack["line_items"][0]["extended_cad"] = price
    build_draft_quote(pack, rate_card=RATE_CARD)
    assert pack["flags"] == []


def test_rate_card_flags_have_no_source(golden_packs):
    pack, _ = _quote(golden_packs, labour_flat_cad=5000, review_by="2026-12-01")
    assert _codes(pack) == {"rate_card_overlap", "stale_rate_card"}
    assert all("source" not in f for f in pack["flags"])


# ---------------------------------------------------------------- section 3: removing a line item
def _rebuilt(pack, schema):
    draft = build_draft_quote(pack, rate_card=RATE_CARD)
    validate(instance=pack, schema=schema)
    return draft


def _assert_no_battery(pack, draft):
    assert "battery_kwh" not in pack["fields"] and "battery_make_model" not in pack["fields"]
    assert pack["flags"] == [] and pack["missing"] == [] and pack["status"] == "ready"
    assert draft["battery_cad"] == 0 and draft["total_cad"] == pytest.approx(452000.00)
    assert approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)["status"] == "approved"


@pytest.mark.parametrize("name, row", [("excel_layout_b_toronto", "Battery - Tesla Powerwall 3 20 kWh"), ("pvsyst_v7_toronto_battery", "Battery")])
def test_removing_the_battery_row_removes_it_from_the_price(golden_packs, schema, name, row):
    original = golden_packs[name][0]
    pack = copy.deepcopy(original)
    audit = remove_item(pack, row, "A. Installer")
    _assert_no_battery(pack, _rebuilt(pack, schema))
    assert audit["by"] == "A. Installer" and audit["item"] == row
    assert audit["cleared"] == {k: original["fields"][k] for k in ("battery_kwh", "battery_make_model")}, "values with their sources"


def test_removing_the_battery_closes_the_capacity_flag(tmp_path, schema):
    pack, _ = _toronto(tmp_path, ["Battery:", *MAKE, *STORED])
    remove_item(pack, "Battery", "A. Installer")
    _assert_no_battery(pack, _rebuilt(pack, schema))
    again, _ = process_pack(tmp_path, TORONTO["address"], rate_card=RATE_CARD)
    assert "battery_capacity_missing" in _codes(again), "extracting again brings the battery back"


def test_removing_the_battery_clears_a_disagreement_about_it(tmp_path, schema):
    _pvsyst_pdf(tmp_path / "pvsyst-report.pdf", TORONTO, "7.4", battery=["Battery:", *MAKE, "Nominal capacity 18 kWh"])
    pack, _ = _toronto_list(tmp_path, [("Battery", "Tesla Powerwall 3 20 kWh", 1, 26000.00)])
    assert pack["status"] == "blocked"
    remove_item(pack, "Battery - Tesla Powerwall 3 20 kWh", "A. Installer")
    _assert_no_battery(pack, _rebuilt(pack, schema))


def test_removing_an_unpriced_row_clears_its_flag_and_no_field(unpriced, schema):
    pack, _ = unpriced
    fields = copy.deepcopy(pack["fields"])
    remove_item(pack, "Labour - Install labour", "A. Installer")
    draft = _rebuilt(pack, schema)
    assert pack["fields"] == fields
    assert "unpriced_line_item" not in _codes(pack) and pack["status"] == "ready"
    assert draft["total_cad"] == pytest.approx(252000.00)


def test_removal_is_refused_once_approved(golden_packs):
    pack = copy.deepcopy(golden_packs["excel_layout_b_toronto"][0])
    pack["status"] = "approved"
    before = copy.deepcopy(pack)
    with pytest.raises(EditRefused, match="approved"):
        remove_item(pack, "Battery - Tesla Powerwall 3 20 kWh", "A. Installer")
    assert pack == before


def test_removing_an_unknown_row_is_refused(golden_packs):
    pack = copy.deepcopy(golden_packs["pvsyst_v8_calgary"][0])
    for row in ("Battery", "Crane"):
        with pytest.raises(EditRefused, match="no such line item"):
            remove_item(pack, row, "A. Installer")


# ---------------------------------------------------------------- several batteries (docs/chip-multi-battery.md)
# Calgary: 120 kWp = $240,000, plus $1,300 per kWh of battery, plus 5% tax. Numbers in brackets are
# the document's test expectations.
PW = "Tesla Powerwall 3"


def _calgary(folder, rows, bank=None, blank=()):
    """Calgary with the given (model text, quantity, unit price) battery rows, and a PVsyst report
    with the given Battery block. `blank` lists the battery rows whose quantity is left empty."""
    job = {**CALGARY, "bom": CALGARY["bom"] + [("Battery", *row) for row in rows]}
    if rows:
        _excel(folder / "calculation.xlsx", job, "A")
        book = load_workbook(folder / "calculation.xlsx")
        cells = [r for r in book.active.iter_rows() if r[0].value == "Battery"]
        for n in blank:
            cells[n][2].value = None
        book.save(folder / "calculation.xlsx")
    if bank is not None:
        _pvsyst_pdf(folder / "pvsyst-report.pdf", CALGARY, "8.0", battery=["Battery:", *bank])
    return process_pack(folder, CALGARY["address"], rate_card=RATE_CARD)


def _bank(kwh):
    return ["Manufacturer Tesla", "Model Powerwall 3", f"Nominal capacity {kwh} kWh"]


def _total(kwh):
    return pytest.approx((240000 + 1300 * kwh) * 1.05)


def _priced(pack, draft, kwh):
    assert pack["flags"] == [] and pack["missing"] == [] and pack["status"] == "ready"
    got = pack["fields"]["battery_kwh"]["value"]
    assert got == kwh and type(got) is type(kwh)
    assert draft["battery_kwh"] == kwh and draft["battery_cad"] == pytest.approx(1300 * kwh)
    assert draft["total_cad"] == _total(kwh)


@pytest.mark.parametrize("name", ["battery_one_row_of_two", "battery_two_rows", "battery_two_rows_and_pvsyst"])
def test_golden_multi_battery_packs_price_every_battery(golden_packs, name):  # (1) (2) (3) (6)
    pack, draft, _ = golden_packs[name]
    _priced(pack, draft, 20)
    assert draft["battery_cad"] == 26000.00 and draft["total_cad"] == 279300.00
    assert "batteries" not in pack["fields"] and draft["notes"] == []


@pytest.mark.parametrize("rows, kwh", [
    ([(f"{PW} 20 kWh", 2, 26000.0)], 40),
    ([(f"{PW} 10 kWh", 1, 13000.0), (f"{PW} 13.5 kWh", 1, 17550.0)], 23.5),
    ([(f"{PW} 13.5 kWh", 2, 17550.0)], 27),
    ([(f"{PW} 13.55 kWh", 3, 17615.0)], 40.65),
    ([(f"{PW} 10 kWh", 1, 13000.0), (f"{PW} 10 kWh", 2, 13000.0), (f"{PW} 5 kWh", 1, 6500.0)], 35)])
def test_battery_rows_add_up(tmp_path, rows, kwh):
    _priced(*_calgary(tmp_path, rows), kwh)


def test_pvsyst_figure_alone_is_the_whole_bank(tmp_path):  # (8)
    _priced(*_calgary(tmp_path, [], bank=[*_bank(13.5), "Nb. of units 2"]), 13.5)


@pytest.mark.parametrize("bank, ok", [(27, True), (27.01, True), (26.99, True), (27.02, False), (26.98, False), (13.5, False)])
def test_pvsyst_and_parts_list_must_agree(tmp_path, schema, bank, ok):
    pack, draft = _calgary(tmp_path, [(f"{PW} 13.5 kWh", 2, 17550.0)], bank=_bank(bank))
    validate(instance=pack, schema=schema)
    assert pack["fields"]["battery_kwh"]["value"] == bank, "the PVsyst figure is the design authority"
    assert (pack["status"], draft is not None) == (("ready", True) if ok else ("blocked", False))
    assert [(f["code"], f["fields"]) for f in pack["flags"]] == ([] if ok else [("count_mismatch", ["battery_kwh"])])


def test_golden_battery_mismatch_is_blocked(golden_packs):  # (7)
    pack, draft, _ = golden_packs["red_battery_total_mismatch"]
    assert [(f["code"], f["fields"]) for f in pack["flags"]] == [("count_mismatch", ["battery_kwh"])]
    assert "20" in pack["flags"][0]["message"] and "25" in pack["flags"][0]["message"]
    assert pack["status"] == "blocked" and draft is None


@pytest.mark.parametrize("second, status", [("Nominal capacity 20 kWh", "ready"), ("Nominal capacity 10 kWh", "blocked")])
def test_battery_sections_describe_one_bank_and_are_never_added(tmp_path, second, status):
    pack, draft = _calgary(tmp_path, [], bank=[*_bank(20), "Battery:", second])
    assert pack["fields"]["battery_kwh"]["value"] == 20
    assert pack["status"] == status
    assert _codes(pack) == (set() if status == "ready" else {"count_mismatch"})


def _assert_capacity_unknown(pack, draft, schema, priced_kwh=0):
    validate(instance=pack, schema=schema)
    flags = [f for f in pack["flags"] if f["code"] == "battery_capacity_missing"]
    assert flags and all(f["fields"] == ["battery_kwh"] and f["source"] for f in flags)
    assert pack["status"] == "needs_review"
    assert ("battery_kwh" in pack["missing"]) is (priced_kwh == 0)
    assert draft["battery_cad"] == pytest.approx(1300 * priced_kwh) and draft["total_cad"] == _total(priced_kwh)
    with pytest.raises(ApprovalBlocked, match="battery capacity missing"):
        approve(draft, pack, "A. Installer", APPROVAL_CHECKLIST)
    return flags


def test_missing_battery_quantity_is_never_taken_as_one(tmp_path, schema):  # (4)
    flags = _assert_capacity_unknown(*_calgary(tmp_path, [(f"{PW} 20 kWh", 1, 26000.0)], blank=[0]), schema)
    assert flags[0]["message"] == (f"Battery row 'Battery - {PW} 20 kWh' has a per-unit capacity but no quantity — total battery "
                                   "capacity unknown. Enter the quantity or remove the row.")
    assert flags[0]["source"]["page"].startswith("BOM!A")


def test_battery_quantity_of_zero_counts_as_missing(tmp_path, schema):
    _assert_capacity_unknown(*_calgary(tmp_path, [(f"{PW} 20 kWh", 0, 26000.0)]), schema)


def test_missing_kwh_on_a_battery_row_needs_review(tmp_path, schema):  # (5)
    _assert_capacity_unknown(*_calgary(tmp_path, [(PW, 2, 26000.0)]), schema)


@pytest.mark.parametrize("other, blank", [((f"{PW} 10 kWh", 1, 13000.0), [1]), ((PW, 1, 13000.0), [])], ids=["no quantity", "no kWh"])
def test_a_partial_battery_total_is_never_priced(tmp_path, schema, other, blank):
    _assert_capacity_unknown(*_calgary(tmp_path, [(f"{PW} 10 kWh", 2, 13000.0), other], blank=blank), schema)


def test_missing_quantity_is_flagged_even_when_pvsyst_gives_the_total(tmp_path, schema):
    _assert_capacity_unknown(*_calgary(tmp_path, [(f"{PW} 10 kWh", 1, 13000.0)], bank=_bank(20), blank=[0]), schema, priced_kwh=20)


def test_rows_with_no_kwh_do_not_conflict_with_pvsyst(tmp_path):
    _priced(*_calgary(tmp_path, [(PW, 2, 13000.0)], bank=_bank(20)), 20)


def test_one_row_with_no_kwh_beside_a_complete_row_is_flagged_with_pvsyst(tmp_path, schema):
    rows = [(f"{PW} 10 kWh", 1, 13000.0), (PW, 1, 13000.0)]
    _assert_capacity_unknown(*_calgary(tmp_path, rows, bank=_bank(20)), schema, priced_kwh=20)


def test_removing_one_of_two_battery_rows_subtracts_it(golden_packs, schema):  # (9)
    pack = copy.deepcopy(golden_packs["battery_two_rows"][0])
    old, row = pack["fields"]["battery_kwh"], copy.deepcopy(pack["line_items"][-2])
    audit = remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    _priced(pack, _rebuilt(pack, schema), 10)
    assert audit["by"] == "A. Installer" and audit["row"] == row and audit["contribution_kwh"] == 10
    assert audit["battery_kwh"] == {"old": 20, "new": 10} and audit["cleared"]["battery_kwh"] == old
    audit = remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    draft = _rebuilt(pack, schema)
    assert audit["battery_kwh"] == {"old": 10, "new": None}
    assert not {"battery_kwh", "battery_make_model"} & set(pack["fields"])
    assert pack["status"] == "ready" and draft["total_cad"] == _total(0)


def test_removing_a_row_that_pvsyst_still_counts_blocks_until_corrected(golden_packs, schema):  # (10)
    pack = copy.deepcopy(golden_packs["battery_two_rows_and_pvsyst"][0])
    remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    assert [(f["code"], f["fields"]) for f in pack["flags"]] == [("count_mismatch", ["battery_kwh"])]
    assert pack["status"] == "blocked" and _rebuilt(pack, schema) is None
    correct_field(pack, "battery_kwh", 10)
    _priced(pack, _rebuilt(pack, schema), 10)
    again, _ = process_pack(GOLDEN / "battery_two_rows_and_pvsyst", CALGARY["address"], rate_card=RATE_CARD)
    assert again["fields"]["battery_kwh"]["value"] == 20 and again["status"] == "ready"


def test_removing_the_last_row_overrules_pvsyst(golden_packs, schema):  # (11), with a PVsyst figure
    pack = copy.deepcopy(golden_packs["battery_two_rows_and_pvsyst"][0])
    for _ in range(2):
        remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    draft = _rebuilt(pack, schema)
    assert pack["flags"] == [] and pack["status"] == "ready" and "battery_kwh" not in pack["fields"]
    assert draft["battery_cad"] == 0 and draft["total_cad"] == _total(0)


def test_removing_the_incomplete_row_leaves_the_complete_one(tmp_path, schema):
    pack, _ = _calgary(tmp_path, [(f"{PW} 10 kWh", 2, 13000.0), ("BYD HVM 5 kWh", 1, 6500.0)], blank=[1])
    remove_item(pack, "Battery - BYD HVM 5 kWh", "A. Installer")
    _priced(pack, _rebuilt(pack, schema), 20)
    assert "batteries" not in pack["fields"]


def test_removing_a_row_never_undoes_a_hand_entered_total_silently(tmp_path, schema):
    """The rows say 20 kWh, a person said 27. After a removal the rows' sum can't be trusted either."""
    pack, _ = _calgary(tmp_path, [(f"{PW} 10 kWh", 1, 13000.0), (f"{PW} 10 kWh", 1, 13000.0)])
    correct_field(pack, "battery_kwh", 27)
    remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    _assert_capacity_unknown(pack, _rebuilt(pack, schema), schema)


def test_removing_a_row_does_not_settle_a_disagreement_inside_the_report(tmp_path, schema):
    pack, _ = _calgary(tmp_path, [(f"{PW} 10 kWh", 1, 13000.0), (f"{PW} 10 kWh", 1, 13000.0)],
                       bank=[*_bank(10), "Battery:", "Nominal capacity 20 kWh"])
    remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    assert pack["status"] == "blocked" and _codes(pack) == {"count_mismatch"}


def test_two_battery_models_are_listed_with_their_sources(golden_packs, schema):  # (12)
    pack, draft, truth = golden_packs["battery_two_models"]
    _priced(pack, draft, 20)
    listed = pack["fields"]["batteries"]["value"]
    assert [{k: v for k, v in b.items() if k != "source"} for b in listed] == truth["expected_fields"]["batteries"]
    assert all(b["source"]["file"] == "calculation.xlsx" and b["make_model"] in b["source"]["snippet"] for b in listed)
    assert pack["fields"]["battery_make_model"]["value"] == PW
    assert draft["notes"] == ["mixed battery models — see worksheet"]
    pack = copy.deepcopy(pack)
    remove_item(pack, f"Battery - {PW} 10 kWh", "A. Installer")
    _priced(pack, _rebuilt(pack, schema), 10)
    assert "batteries" not in pack["fields"] and pack["fields"]["battery_make_model"]["value"] == "BYD HVM"


@pytest.mark.parametrize("model, status", [("BYD HVM", "blocked"), (PW, "ready")])
def test_pvsyst_and_parts_list_must_name_the_same_battery(tmp_path, model, status):
    pack, _ = _calgary(tmp_path, [(f"{model} 20 kWh", 1, 26000.0)], bank=_bank(20))
    assert pack["fields"]["battery_make_model"]["value"] == PW and pack["status"] == status
    assert [f["fields"] for f in pack["flags"]] == ([] if status == "ready" else [["battery_make_model"]])


@pytest.mark.parametrize("name", ["excel_layout_b_toronto", "pvsyst_v7_toronto_battery"])
def test_toronto_is_unchanged(golden_packs, name):  # (13)
    pack, draft, _ = golden_packs[name]
    assert pack["fields"]["battery_kwh"]["value"] == 20 and "batteries" not in pack["fields"]
    assert draft["battery_cad"] == 26000.00 and draft["total_cad"] == 481380.00


def test_every_golden_pack_fits_the_published_schema(golden_packs, schema):  # (14)
    assert "v1.1.3" in schema["description"] and len(golden_packs) == 16
    for pack, _, _ in golden_packs.values():
        validate(instance=pack, schema=schema)
    assert [n for n, (p, _, _) in golden_packs.items() if "batteries" in p["fields"]] == ["battery_two_models"]
