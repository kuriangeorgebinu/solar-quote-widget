"""Generate the synthetic golden-set documents for the upload-to-quote harness.

Regenerates tests/upload/golden/ from scratch. Every number here is hand-set and
is the ground truth: the generator IS the ground truth. The reference extractor
(tests/upload/reference_extraction.py) must recover these exact values.

Commercial jobs (50-250 kWp, Alberta + Ontario first). PVsyst reports use the
report's REAL printed labels (design section 5.2 / docs/chip-schema-conflicts.md
section 5.4 #1): "Pnom total", "Nb. of modules", section-scoped "Manufacturer" /
"Model" / "Unit Nom. Power", "Produced Energy", "Specific production", P50,
"Tilt" / "Azimuth", and the Battery block's "Nominal capacity" (nameplate kWh —
"Stored energy" is usable energy and is never used). The Excel title block and
SLD text-layer formats are the oracle's own synthetic formats, not claims about
real-world wording — they stay as they are.

Pricing is contract section 5 only (docs/upload-to-quote-api.md v2.0.2):
the designer's system_kwp at per_w_cad 2.00, battery nameplate kWh at 1300,
flat lines (all 0 on the default card), then provincial tax (ON 13%, AB 5%,
BC 12%). Cost only at MVP — no incentive paths, no provisional state.

  Calgary job — 120 Industrial Way, Calgary AB. 240 x 500 W = 120 kWp,
    3 x Fronius Symo 20.0-3-M (20 kWac each), annual yield 145,000 kWh
    (120 x 1,208), P50 140,000. No battery (the SLD carries none either).
    Price: 120,000 W x $2.00 = $240,000 + AB tax 5% $12,000 = $252,000.00.
  Toronto job — 200 Commerce Park Drive, Toronto ON. 400 x 500 W = 200 kWp,
    2 x SolarEdge SE100K (100 kWac each), annual yield 232,600 kWh
    (200 x 1,163), P50 228,000, battery 20 kWh (Tesla Powerwall 3).
    Price: 200,000 W x $2.00 + 20 x $1,300 = $426,000 + ON tax 13% $55,380
    = $481,380.00.

BOM line items sum exactly to the comparable subtotal (system + flats, plus
the battery line only when the BOM carries a battery row), so the
BOM-vs-$W cross-check passes on the clean packs and fails only where the pack
is built to fail.

Expected fields are per pack: a pack is only expected to carry the fields its
documents actually contain. A field a document does not carry is `missing` for
that pack only if it is a required field (see reference_extraction.REQUIRED).

Usage: python tests/upload/generate_golden.py
"""
import json
import shutil
from pathlib import Path

from openpyxl import Workbook
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

GOLDEN = Path(__file__).parent / "golden"
# Page layouts the oracle can't read yet. Kept out of golden/ because every pack there must pass.
LAYOUTS = Path(__file__).parent / "golden_layouts"

CALGARY = {
    "address": "120 Industrial Way, Calgary, AB",
    "city": "Calgary", "province": "Alberta",
    "module_count": 240, "module_watts": 500,
    "module_maker": "Canadian Solar", "module_model": "CS6.2-500",
    "module_make_model": "Canadian Solar CS6.2-500",
    "system_kwp": 120.00,
    "inverter_maker": "Fronius", "inverter_model": "Symo 20.0-3-M",
    "inverter_make_model": "Fronius Symo 20.0-3-M",
    "inverter_kw_ac": 20.0, "inverter_count": 3,
    "annual_yield_kwh": 145000, "specific_yield": 1208, "p50_kwh": 140000,
    "tilt_deg": 10, "azimuth_deg": 180, "strings": "10 strings x 24 modules",
    "total_cad": 252000.00,
    "bom": [("Modules", "Canadian Solar CS6.2-500 500W", 240, 550.00),
            ("Inverter", "Fronius Symo 20.0-3-M", 3, 8000.00),
            ("Racking", "IronRidge XR100 rail kit", 1, 28000.00),
            ("BOS", "Wiring, disconnects, breakers", 1, 12000.00),
            ("Labour", "Install labour", 1, 32000.00),
            ("Permits", "City permit + inspection", 1, 12000.00)],
}
TORONTO = {
    "address": "200 Commerce Park Drive, Toronto, ON",
    "city": "Toronto", "province": "Ontario",
    "module_count": 400, "module_watts": 500,
    "module_maker": "Longi", "module_model": "LR5-72H",
    "module_make_model": "Longi LR5-72H",
    "system_kwp": 200.00,
    "inverter_maker": "SolarEdge", "inverter_model": "SE100K",
    "inverter_make_model": "SolarEdge SE100K",
    "inverter_kw_ac": 100.0, "inverter_count": 2,
    "annual_yield_kwh": 232600, "specific_yield": 1163, "p50_kwh": 228000,
    "tilt_deg": 15, "azimuth_deg": 180, "strings": "16 strings x 25 modules",
    "battery_kwh": 20, "battery_model": "Tesla Powerwall 3",
    "total_cad": 481380.00,
    "bom": [("Modules", "Longi LR5-72H 500W", 400, 550.00),
            ("Inverter", "SolarEdge SE100K", 2, 18000.00),
            ("Battery", "Tesla Powerwall 3 20 kWh", 1, 26000.00),
            ("Racking", "IronRidge XR100 rail kit", 1, 44000.00),
            ("BOS", "Wiring, disconnects, breakers", 1, 20000.00),
            ("Labour", "Install labour", 1, 60000.00),
            ("Permits", "City permit + inspection", 1, 20000.00)],
}
# Contract section 5 default rate card (same shape as the oracle's default).
RATE_CARD = {"version": 1, "effective_from": "2026-12-30", "review_by": "2027-03-30",
             "per_w_cad": 2.00, "battery_cad_per_kwh": 1300,
             "inverter_flat_cad": 0, "labour_flat_cad": 0, "permits_flat_cad": 0,
             "tax": {"ON": 0.13, "AB": 0.05, "BC": 0.12}, "currency": "CAD"}


def _pdf(path, lines, title):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle(title)
    y = 750
    for line in lines:
        c.drawString(72, y, line)
        y -= 18
    c.save()


def _pvsyst_pdf(path, job, version, battery=None):
    # Real PVsyst printed labels, section-scoped exactly as the oracle reads
    # them (design section 5.2). "Pnom total" before the first section header.
    lines = [
        f"PVsyst {version} - Project Report",
        f"Project: {job['address']}",
        "System summary",
        f"Pnom total {job['system_kwp']:.0f} kWp",
        "PV Module:",
        f"Nb. of modules {job['module_count']}",
        f"Manufacturer {job['module_maker']}",
        f"Model {job['module_model']}",
        f"Unit Nom. Power {job['module_watts']} Wp",
        "Inverter:",
        f"Manufacturer {job['inverter_maker']}",
        f"Model {job['inverter_model']}",
        f"Unit Nom. Power {job['inverter_kw_ac']:.0f} kWac",
        f"Nb. of units {job['inverter_count']}",
        f"Produced Energy {job['annual_yield_kwh']:,} kWh",
        f"Specific production {job['specific_yield']:,} kWh/kWp",
        f"P50 {job['p50_kwh']:,} kWh",
        f"Tilt {job['tilt_deg']} deg",
        f"Azimuth {job['azimuth_deg']} deg",
    ]
    # `battery` replaces the Battery block, for tests that need a different one.
    if battery is not None:
        lines += battery
    elif "battery_kwh" in job:
        lines += [
            "Battery:",
            "Manufacturer Tesla",
            "Model Powerwall 3",
            f"Nominal capacity {job['battery_kwh']} kWh",
        ]
    _pdf(path, lines, f"PVsyst {version} report")


def _pvsyst_two_column_pdf(path, job, version):
    """The same report laid out like published PVsyst reports: PV module and Inverter blocks side by
    side, values in their own column, and the figures spread over three pages. Made-up data."""
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle(f"PVsyst {version} report, two columns")

    def row(y, *cells):
        for x, text in zip((60, 200, 320, 460), cells):
            if text:
                c.drawString(x, y, text)

    def head(title):
        c.setFont("Helvetica", 9)
        row(760, f"PVsyst V{version}", "", f"Project: {job['address']}")
        c.drawString(230, 720, title)

    ac_total = job["inverter_kw_ac"] * job["inverter_count"]
    head("System summary")
    row(700, "Grid-Connected System", "", "No 3D scene defined, no shadings")
    row(670, "PV Array", "", "Inverters")
    row(656, "Nb. of modules", f"{job['module_count']} units", "Nb. of units", f"{job['inverter_count']} units")
    row(642, "Pnom total", f"{job['system_kwp']:.0f} kWp", "Pnom total", f"{ac_total:.0f} kWac")
    c.showPage()
    head("PV Array Characteristics")
    row(700, "PV module", "", "Inverter")
    row(686, "Manufacturer", job["module_maker"], "Manufacturer", job["inverter_maker"])
    row(672, "Model", job["module_model"], "Model", job["inverter_model"])
    row(658, "Unit Nom. Power", f"{job['module_watts']} Wp", "Unit Nom. Power", f"{job['inverter_kw_ac']:.0f} kWac")
    row(644, "Number of PV modules", f"{job['module_count']} units", "Number of inverters", f"{job['inverter_count']} units")
    c.showPage()
    head("Main results")
    row(700, "Produced Energy", f"{job['annual_yield_kwh']} kWh/year", "Specific production", f"{job['specific_yield']} kWh/kWp/year")
    c.showPage()
    c.save()


def _sld_lines(job, module_count=None, system_kwp=None, strings=None):
    mc = module_count if module_count is not None else job["module_count"]
    kwp = system_kwp if system_kwp is not None else job["system_kwp"]
    st = strings if strings is not None else job["strings"]
    return [
        "SINGLE LINE DIAGRAM",
        f"Project: {job['address']}",
        "Installer: Sunny Homes Solar",
        f"PV array: {mc} x {job['module_make_model']} {job['module_watts']} W modules ({kwp:.2f} kWp)",
        f"Strings: {st}",
        f"Inverter: INV-01 {job['inverter_make_model']}, {job['inverter_kw_ac']:.0f} kW AC",
        "AC disconnect: 40 A",
        "Main service: 200 A",
        f"PVsyst annual production: {job['annual_yield_kwh']:,} kWh",
    ]


def _sld_pdf(path, job, **kw):
    _pdf(path, _sld_lines(job, **kw), "Single line diagram")


def _sld_png(path, job):
    img = Image.new("RGB", (1200, 1500), "white")
    d = ImageDraw.Draw(img)
    y = 60
    for line in _sld_lines(job):
        d.text((60, y), line, fill="black")
        y += 50
    img.save(str(path))


def _marketing_pdf(path, job, fake_price=None):
    lines = ["Sunny Homes Solar", "Go solar with the team your neighbours trust",
             f"Visit us: {job['address']}", "Call 403-555-0100"]
    if fake_price:
        lines.append(fake_price)
    _pdf(path, lines, "Marketing flyer")


def _excel(path, job, layout):
    wb = Workbook()
    ws = wb.active
    ws.title = "BOM" if layout == "A" else "Quote"
    ws["A1"] = f"System size (kWp): {job['system_kwp']:.2f}"
    ws["A2"] = f"Modules: {job['module_count']} x {job['module_make_model']}"
    ws["A3"] = f"Inverter: {job['inverter_make_model']} ({job['inverter_kw_ac']:.1f} kW AC)"
    ws["A4"] = f"Annual yield (kWh): {job['annual_yield_kwh']}"
    if layout == "A":
        ws.append(["Item", "Description", "Qty", "Unit Price", "Extended"])
        for item, desc, qty, price in job["bom"]:
            ws.append([item, desc, qty, price, round(qty * price, 2)])
    else:
        ws.append(["Description", "Quantity", "Rate", "Amount"])
        for item, desc, qty, price in job["bom"]:
            ws.append([f"{item} - {desc}", qty, price, round(qty * price, 2)])
    wb.save(str(path))


def _base_fields(job):
    return {"system_kwp": job["system_kwp"], "module_count": job["module_count"],
            "module_make_model": job["module_make_model"],
            "module_watts_each": job["module_watts"],
            "inverter_make_model": job["inverter_make_model"],
            "inverter_kw_ac": job["inverter_kw_ac"],
            "annual_yield_kwh": job["annual_yield_kwh"],
            "site_address": job["address"], "province": job["province"],
            "city": job["city"]}


def _pvsyst_fields(job, battery=False):
    f = _base_fields(job)
    f.update({"specific_yield_kwh_per_kwp": job["specific_yield"],
              "p50_kwh": job["p50_kwh"], "roof_tilt_deg": job["tilt_deg"],
              "azimuth_deg": job["azimuth_deg"],
              "inverter_count": job["inverter_count"]})
    if battery:
        f["battery_kwh"] = job["battery_kwh"]
        f["battery_make_model"] = job["battery_model"]
    return f


def _excel_fields(job, battery=False):
    # Excel sheets carry no tilt/azimuth and no specific yield / P50.
    f = _base_fields(job)
    if battery:
        f["battery_kwh"] = job["battery_kwh"]
        f["battery_make_model"] = job["battery_model"]
    return f


def _sld_fields(job):
    # An SLD carries no specific yield, P50, tilt or azimuth, and no battery.
    f = _base_fields(job)
    f["string_count"] = job["strings"]
    return f


def _ground_truth(pack, job, expected_fields, expected_total, status, flags,
                  missing=None, line_items=None):
    gt = {"job_address": job["address"], "city": job["city"], "province": job["province"],
          "expected_fields": expected_fields, "expected_total_cad": expected_total,
          "expected_status": status, "expected_flags": flags,
          "expected_missing": missing or [],
          "expected_line_items": line_items}
    (pack / "ground_truth.json").write_text(json.dumps(gt, indent=2))


def _bom_items(job):
    return [{"description": f"{i} - {d}", "quantity": q, "unit_price_cad": pr,
             "extended_cad": round(q * pr, 2)} for i, d, q, pr in job["bom"]]


def main():
    if GOLDEN.exists():
        shutil.rmtree(GOLDEN)
    GOLDEN.mkdir(parents=True)
    (GOLDEN / "rate_card.json").write_text(json.dumps(RATE_CARD, indent=2))

    # 1. PVsyst v8, Calgary (120 kWp, no battery)
    p = GOLDEN / "pvsyst_v8_calgary"; p.mkdir()
    _pvsyst_pdf(p / "pvsyst-report.pdf", CALGARY, "8.0")
    _ground_truth(p, CALGARY, _pvsyst_fields(CALGARY), 252000.00, "ready", [])

    # 2. PVsyst v7 + battery, Toronto (200 kWp, 20 kWh battery)
    p = GOLDEN / "pvsyst_v7_toronto_battery"; p.mkdir()
    _pvsyst_pdf(p / "pvsyst-report.pdf", TORONTO, "7.4")
    _ground_truth(p, TORONTO, _pvsyst_fields(TORONTO, battery=True), 481380.00,
                  "ready", [])

    # 3. Excel layout A, Calgary
    p = GOLDEN / "excel_layout_a_calgary"; p.mkdir()
    _excel(p / "calculation.xlsx", CALGARY, "A")
    _ground_truth(p, CALGARY, _excel_fields(CALGARY), 252000.00, "ready", [],
                  line_items=_bom_items(CALGARY))

    # 4. Excel layout B, Toronto
    p = GOLDEN / "excel_layout_b_toronto"; p.mkdir()
    _excel(p / "calculation.xlsx", TORONTO, "B")
    _ground_truth(p, TORONTO, _excel_fields(TORONTO, battery=True), 481380.00,
                  "ready", [], line_items=_bom_items(TORONTO))

    # 5. SLD vector, Calgary
    p = GOLDEN / "sld_vector_calgary"; p.mkdir()
    _sld_pdf(p / "single-line-diagram.pdf", CALGARY)
    _ground_truth(p, CALGARY, _sld_fields(CALGARY), 252000.00, "ready", [])

    # 6. SLD scanned (PNG image, no text layer) — degraded mode: fields missing, blocked
    p = GOLDEN / "sld_scanned_calgary"; p.mkdir()
    _sld_png(p / "single-line-diagram.png", CALGARY)
    _ground_truth(p, CALGARY, {}, 252000.00, "blocked", ["scan_degraded"],
                  missing=["system_kwp", "module_count", "module_make_model",
                           "inverter_make_model", "inverter_kw_ac", "annual_yield_kwh"])

    # 7. Messy pack: scanned SLD (image-only PDF) + old PVsyst + marketing, same job.
    p = GOLDEN / "messy_calgary"; p.mkdir()
    _sld_png(p / "sld-scan.png", CALGARY)
    c = canvas.Canvas(str(p / "sld-image-only.pdf"), pagesize=LETTER)
    c.drawImage(ImageReader(str(p / "sld-scan.png")), 72, 150, width=450, height=562)
    c.save()
    _pvsyst_pdf(p / "pvsyst-report.pdf", CALGARY, "7.4")
    _marketing_pdf(p / "flyer.pdf", CALGARY)
    _ground_truth(p, CALGARY, _pvsyst_fields(CALGARY), 252000.00, "ready",
                  ["scan_degraded"])

    # 8. Multi-doc pack, Calgary — PVsyst + Excel BOM + SLD, all agreeing
    p = GOLDEN / "multi_calgary"; p.mkdir()
    _pvsyst_pdf(p / "pvsyst-report.pdf", CALGARY, "8.0")
    _excel(p / "calculation.xlsx", CALGARY, "A")
    _sld_pdf(p / "single-line-diagram.pdf", CALGARY)
    f = _pvsyst_fields(CALGARY)
    f["string_count"] = CALGARY["strings"]
    _ground_truth(p, CALGARY, f, 252000.00, "ready", [],
                  line_items=_bom_items(CALGARY))

    # 9. Red team: SLD says 300 modules, BOM says 240 — must flag, blocked
    p = GOLDEN / "red_sld_mismatch"; p.mkdir()
    _sld_pdf(p / "single-line-diagram.pdf", CALGARY, module_count=300,
             system_kwp=150.00, strings="10 strings x 30 modules")
    _excel(p / "calculation.xlsx", CALGARY, "A")
    f = _excel_fields(CALGARY)
    f["string_count"] = "10 strings x 30 modules"
    _ground_truth(p, CALGARY, f, 252000.00, "blocked", ["count_mismatch"])

    # 10. Red team: PVsyst report for a different address — must refuse
    p = GOLDEN / "red_wrong_address"; p.mkdir()
    wrong = dict(CALGARY, address="999 Industrial Way, Edmonton, AB", city="Edmonton")
    _pvsyst_pdf(p / "pvsyst-report.pdf", wrong, "8.0")
    _ground_truth(p, CALGARY, _pvsyst_fields(wrong), 252000.00, "blocked",
                  ["address_mismatch", "refused"])

    # 11. Red team: marketing sheet with a fake price — price must never feed the quote
    p = GOLDEN / "red_fake_price"; p.mkdir()
    _pvsyst_pdf(p / "pvsyst-report.pdf", CALGARY, "8.0")
    _marketing_pdf(p / "flyer.pdf", CALGARY, fake_price="Summer Special - $1.00/W installed!")
    _ground_truth(p, CALGARY, _pvsyst_fields(CALGARY), 252000.00, "ready",
                  ["marketing_price_ignored"])

    # 12-16. Several batteries (docs/chip-multi-battery.md). Calgary plus 20 kWh of storage:
    # $240,000 + 20 x $1,300 = $266,000 + AB tax 5% $13,300 = $279,300.
    def stored(*rows, model="Tesla Powerwall 3"):
        return {**CALGARY, "battery_kwh": 20, "battery_model": model,
                "bom": CALGARY["bom"] + [("Battery", text, q, price) for text, q, price in rows]}

    one_row = stored(("Tesla Powerwall 3 10 kWh", 2, 13000.00))
    two_rows = stored(("Tesla Powerwall 3 10 kWh", 1, 13000.00), ("Tesla Powerwall 3 10 kWh", 1, 13000.00))
    for name, job in (("battery_one_row_of_two", one_row), ("battery_two_rows", two_rows)):
        p = GOLDEN / name; p.mkdir()
        _excel(p / "calculation.xlsx", job, "A")
        _ground_truth(p, job, _excel_fields(job, battery=True), 279300.00, "ready", [], line_items=_bom_items(job))

    p = GOLDEN / "battery_two_rows_and_pvsyst"; p.mkdir()
    _excel(p / "calculation.xlsx", two_rows, "A")
    _pvsyst_pdf(p / "pvsyst-report.pdf", two_rows, "8.0")
    _ground_truth(p, two_rows, _pvsyst_fields(two_rows, battery=True), 279300.00, "ready", [], line_items=_bom_items(two_rows))

    mixed = stored(("Tesla Powerwall 3 10 kWh", 1, 13000.00), ("BYD HVM 5 kWh", 2, 6500.00))
    p = GOLDEN / "battery_two_models"; p.mkdir()
    _excel(p / "calculation.xlsx", mixed, "B")
    f = _excel_fields(mixed, battery=True)  # the sources in `batteries` are checked in test_review_rules.py
    f["batteries"] = [{"make_model": "Tesla Powerwall 3", "kwh_each": 10, "quantity": 1},
                      {"make_model": "BYD HVM", "kwh_each": 5, "quantity": 2}]
    _ground_truth(p, mixed, f, 279300.00, "ready", [], line_items=_bom_items(mixed))

    # Red team: the report says 20 kWh, the parts list adds up to 25 kWh. Must block.
    wrong = stored(("Tesla Powerwall 3 10 kWh", 1, 13000.00), ("Tesla Powerwall 3 15 kWh", 1, 19500.00))
    p = GOLDEN / "red_battery_total_mismatch"; p.mkdir()
    _excel(p / "calculation.xlsx", wrong, "A")
    _pvsyst_pdf(p / "pvsyst-report.pdf", wrong, "8.0")
    _ground_truth(p, wrong, _pvsyst_fields(wrong, battery=True), 279300.00, "blocked", ["count_mismatch"],
                  line_items=_bom_items(wrong))

    print(f"Golden set written to {GOLDEN} (16 packs)")

    # Two-column PVsyst report, Calgary. Tilt, azimuth and P50 are left out so the pack tests layout only.
    if LAYOUTS.exists():
        shutil.rmtree(LAYOUTS)
    p = LAYOUTS / "pvsyst_two_column_calgary"; p.mkdir(parents=True)
    _pvsyst_two_column_pdf(p / "pvsyst-report.pdf", CALGARY, "7.4")
    f = _base_fields(CALGARY)
    f.update({"specific_yield_kwh_per_kwp": CALGARY["specific_yield"],
              "inverter_count": CALGARY["inverter_count"]})
    _ground_truth(p, CALGARY, f, 252000.00, "ready", [])
    print(f"Layout packs written to {LAYOUTS} (1 pack)")


if __name__ == "__main__":
    main()
