"""TEST-ONLY reference implementation of the upload-to-quote pipeline.

This is the test oracle, NOT production code. Claude owns the production
extractor. The oracle exists so the golden-set harness can run and prove the
hand-computed ground truth is self-consistent BEFORE Claude's extractor lands.
Conformance tests (test_extraction_conformance.py) run the same suite against
Claude's extractor when SOLAR_EXTRACTION_IMPL=claude. If oracle and production
ever disagree, the contract (docs/upload-to-quote-api.md + the Design Pack
schema) wins.

Decisions applied here (docs/chip-schema-conflicts.md, Dec 30, 2026):
- The contract and schema overrule the oracle. The oracle prices commercial
  packs from contract section 5 only: the designer's system_kwp at per_w_cad,
  battery nameplate kWh at battery_cad_per_kwh, flat lines, then provincial tax.
  It never recomputes system size from production and never uses the residential
  widget engine (reference_engine / rules/rules_v1.json) — that engine and its
  rule file belong to the widget, not the upload module.
- PVsyst reports are read by their real printed labels (design section 5.2):
  "Pnom total", "Nb. of modules", "Manufacturer"/"Model", "Unit Nom. Power",
  "Nb. of units", "Produced Energy", "Specific production", P50, "Tilt"/"Azimuth",
  and the Battery block's nameplate capacity. "Stored energy" (usable energy)
  is never read as battery_kwh.
- price_mismatch is a flag for review, never a block. Parts-list rows without
  a price are stored with nulls and flagged unpriced_line_item, never skipped
  silently. Approval uses the contract checklist array.
- A battery whose nameplate capacity is unknown raises battery_capacity_missing
  (docs/chip-followup-decisions.md section 4): the pack needs review, the draft
  is priced without the battery, and approval is refused until it is resolved.
- Battery capacities may have decimals. Any Battery section with content counts as a
  battery unless it only says there is none. Flags raised from a document carry its
  source. Removing the last battery row removes the battery from the price
  (docs/chip-battery-followups.md).
- battery_kwh is the sum of quantity x kWh over the parts-list battery rows. A
  PVsyst figure is the whole bank and must agree with that sum. Nothing is
  guessed for a row with no quantity or no kWh (docs/chip-multi-battery.md).
- The pack carries job_type "commercial" and rule_version = the contract
  version that priced it.

What the oracle does — and does NOT do:
- Deterministic text-layer extraction for PVsyst PDFs and Excel (the plan's
  "deterministic first" rule). No LLM anywhere in this file.
- Vector SLDs: reads the text layer only. A real VLM (Claude's lane) reads
  crops; the oracle marks SLD values "medium" confidence and relies on the
  cross-check against the BOM/PVsyst summary, exactly as the plan requires.
- Scans (image-only PDFs, PNG/JPG): degraded mode. Every field is recorded
  as missing, never guessed; the pack is blocked. The oracle cannot OCR —
  that is Claude's lane (VLM/OCR fallback).
- Marketing PDFs: branding only. Numbers in marketing copy are never used
  for pricing; a $/W price in marketing copy raises the
  `marketing_price_ignored` flag.

The installer enters the job address on the upload form. That is the source
of truth for site_address / province / city; every document's address is
cross-checked against it. A document for a different address refuses the pack.
"""
import re
from pathlib import Path

import pdfplumber
from openpyxl import load_workbook

EXTRACTION_VERSION = "reference-0.2.2"
CONTRACT_VERSION = "2.0.6"  # the API contract version that prices commercial packs
AS_OF = "2026-12-30"  # the oracle's fixed "today", so the review_by check is deterministic

# Default rate card: contract section 5. review_by is 90 days after effective_from.
DEFAULT_RATE_CARD = {
    "version": 1, "effective_from": "2026-12-30", "review_by": "2027-03-30",
    "per_w_cad": 2.00, "battery_cad_per_kwh": 1300,
    "inverter_flat_cad": 0, "labour_flat_cad": 0, "permits_flat_cad": 0,
    "tax": {"ON": 0.13, "AB": 0.05, "BC": 0.12}, "currency": "CAD",
}

# Contract approval checklist (array of strings, contract section 2).
APPROVAL_CHECKLIST = ["checked_sources", "checked_province_and_tax",
                      "understands_approved_data_only"]

BATTERY_CAPACITY_MISSING = (
    "Battery present but nameplate capacity unknown — 'Stored energy' is usable energy, "
    "not capacity. Enter the nameplate kWh from the spec sheet, or remove the battery.")

# Document-derived Tier 1 fields. A missing one blocks the quote.
# designer_name is Tier 2 (shown, never blocking) and specific_yield_kwh_per_kwp
# is Tier 1 for accuracy but derived, so neither is in this list.
REQUIRED_FIELDS = ["system_kwp", "module_count", "module_make_model",
                   "inverter_make_model", "inverter_kw_ac", "annual_yield_kwh"]

PROVINCE_BY_CODE = {"AB": "Alberta", "ON": "Ontario", "BC": "BritishColumbia"}
PROVINCE_CODE = {"Alberta": "AB", "Ontario": "ON", "BritishColumbia": "BC"}


class ApprovalBlocked(Exception):
    """Raised when a draft quote cannot be approved."""


class EditRefused(Exception):
    """Raised when an edit is not allowed, such as any edit to an approved job."""


class Refused(Exception):
    """Raised when a pack is refused (red-team case): no draft quote at all."""


def _valued(value, source, confidence):
    return {"value": value, "source": source, "confidence": confidence}


def _src(filename, page, snippet=None):
    src = {"file": filename, "page": page}
    if snippet is not None:
        src["snippet"] = str(snippet).strip()[:200]
    return src


def _flag(code, message, fields=None, source=None):
    """A flag. Flags raised from a document carry its source; rate-card flags have none."""
    flag = {"code": code, "message": message, "fields": fields or []}
    if source is not None:
        flag["source"] = source
    return flag


def _add_flag(pack, code, message, fields=None, source=None):
    """Append a flag unless the identical one is already there (a draft
    rebuild must not duplicate flags)."""
    for existing in pack["flags"]:
        if existing["code"] == code and existing["message"] == message:
            return
    pack["flags"].append(_flag(code, message, fields, source))


def _num(text):
    return float(str(text).replace(",", ""))


def _kwh(text):
    """A battery capacity: 20 stays an int, 13.5 stays a float."""
    value = _num(text)
    return int(value) if value.is_integer() else value


NO_BATTERY = re.compile(r"no battery|without battery|not installed|^none$", re.IGNORECASE)


def _battery_evidence(section):
    """The line of a Battery section that shows there is a battery, as (rank, line), or None.
    Rank 0 is the "Stored energy" line, 1 the maker or model, 2 any other content."""
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    if all(NO_BATTERY.search(line) for line in lines):
        return None  # an empty section, or one that only says there is no battery
    for rank, pattern in ((0, r"Stored energy\s*:?\s*\d"), (1, r"^(?:Manufacturer|Model)\b"), (2, r"")):
        for line in lines:
            if re.search(pattern, line):
                return rank, line


def parse_address(address):
    """'123 Sun Ridge Way, Calgary, AB' -> (city, province). Returns (None, None)
    when the address does not parse — never a silent default."""
    m = re.search(r",\s*([A-Za-z .'-]+),\s*(AB|ON|BC)\s*$", address or "")
    if not m:
        return None, None
    return m.group(1).strip(), PROVINCE_BY_CODE[m.group(2)]


# ---------------------------------------------------------------- classification
def classify_file(path):
    """Content-sniffed classification. Never trusts the extension alone for
    PDFs (checks the text layer); images are scans by definition."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in (".xlsx", ".xls"):
        return "excel"
    if suffix in (".png", ".jpg", ".jpeg", ".webp"):
        return "scan"
    if suffix == ".pdf":
        try:
            with pdfplumber.open(str(p)) as pdf:
                text = "\n".join((pg.extract_text() or "") for pg in pdf.pages)
        except Exception:
            return "scan"
        if not text.strip():
            return "scan"
        # Check SLD first: an SLD cites its PVsyst production figure, so the
        # word "PVsyst" alone does not make a file a PVsyst report.
        if "SINGLE LINE DIAGRAM" in text:
            return "sld"
        if "PVsyst" in text and ("Pnom total" in text or "Produced Energy" in text
                                 or "Nb. of modules" in text):
            return "pvsyst"
        if "Summer Special" in text or "Go solar with the team" in text:
            return "marketing"
        return "other"
    return "other"


def _split_sections(text):
    """Split report text into sections by standalone header lines. Returns
    {section: text}. Lines before any header go to "other"."""
    sections = {"other": []}
    current = "other"
    for line in text.splitlines():
        head = line.strip().lower()
        if re.match(r"^(pv module|pv array)\s*:?\s*$", head):
            current = "pv module"
            sections.setdefault(current, [])
            continue
        if re.match(r"^inverters?\s*:?\s*$", head):
            current = "inverter"
            sections.setdefault(current, [])
            continue
        if re.match(r"^battery\s*:?\s*$", head):
            current = "battery"
            sections.setdefault(current, [])
            continue
        m = re.match(r"^\s*battery\s*:\s*(\S.*)$", line, re.IGNORECASE)
        if m:  # "Battery: 48 V DC coupled" is a heading and its first content line
            current = "battery"
            sections.setdefault(current, []).append(m.group(1))
            continue
        sections[current].append(line)
    return {k: "\n".join(v) for k, v in sections.items()}


def _first_line(pattern, text):
    """First match of pattern on any line; returns the match or None."""
    for line in text.splitlines():
        m = re.search(pattern, line)
        if m:
            return m
    return None


def extract_pvsyst(path):
    """Deterministic text-layer extraction from a PVsyst report PDF, using the
    report's real printed labels (design section 5.2). Manufacturer / Model /
    Unit Nom. Power appear in both the PV module and Inverter blocks, so those
    are read section-scoped. Battery is the block's nameplate capacity —
    "Stored energy" (usable energy) is never read as battery_kwh.
    Returns (fields, banks, battery_source): every bank capacity printed, and the
    source of the line that shows there is a battery, or None when there is none."""
    name = Path(path).name
    out, banks, evidence = {}, [], None
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            src = _src(name, i)
            sections = _split_sections(text)
            module = sections.get("pv module", "")
            inverter = sections.get("inverter", "")
            battery = sections.get("battery", "")

            m = re.search(r"Pnom total\s*:?\s*([\d,]+(?:\.\d+)?)\s*(kWp|MWp)", text)
            if not m:
                m = re.search(r"System power\s*:?\s*([\d,]+(?:\.\d+)?)\s*(kWp|MWp)", text)
            if m:
                val = _num(m.group(1))
                if m.group(2) == "MWp":
                    val *= 1000
                out["system_kwp"] = _valued(val, _src(name, i, m.group(0)), "high")

            m = _first_line(r"Nb\. of modules\s*:?\s*(\d+)", module)
            if m:
                out["module_count"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "high")
            maker = _first_line(r"Manufacturer\s*:?\s*(.+)", module)
            model = _first_line(r"Model\s*:?\s*(.+)", module)
            if maker and model:
                out["module_make_model"] = _valued(
                    f"{maker.group(1).strip()} {model.group(1).strip()}",
                    _src(name, i, f"{maker.group(0)} / {model.group(0)}"), "high")
            m = _first_line(r"Unit Nom\. Power\s*:?\s*([\d,]+(?:\.\d+)?)\s*Wp", module)
            if m:
                out["module_watts_each"] = _valued(int(_num(m.group(1))), _src(name, i, m.group(0)), "high")

            maker = _first_line(r"Manufacturer\s*:?\s*(.+)", inverter)
            model = _first_line(r"Model\s*:?\s*(.+)", inverter)
            if maker and model:
                out["inverter_make_model"] = _valued(
                    f"{maker.group(1).strip()} {model.group(1).strip()}",
                    _src(name, i, f"{maker.group(0)} / {model.group(0)}"), "high")
            m = _first_line(r"Unit Nom\. Power\s*:?\s*([\d,]+(?:\.\d+)?)\s*kWac", inverter)
            if m:
                out["inverter_kw_ac"] = _valued(_num(m.group(1)), _src(name, i, m.group(0)), "high")
            m = _first_line(r"Nb\. of units\s*:?\s*(\d+)", inverter)
            if m:
                out["inverter_count"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "high")

            m = re.search(r"Produced Energy\s*:?\s*([\d,]+)\s*kWh", text)
            if m:
                out["annual_yield_kwh"] = _valued(int(_num(m.group(1))), _src(name, i, m.group(0)), "high")
            m = re.search(r"Specific production\s*:?\s*([\d,]+)\s*kWh/kWp", text)
            if m:
                out["specific_yield_kwh_per_kwp"] = _valued(int(_num(m.group(1))), _src(name, i, m.group(0)), "high")
            m = re.search(r"\bP50\b\s*:?\s*([\d,]+)\s*kWh", text)
            if m:
                out["p50_kwh"] = _valued(int(_num(m.group(1))), _src(name, i, m.group(0)), "high")

            m = re.search(r"Tilt\s*/\s*Azimuth\s*:?\s*(\d+)\s*[^\d]+(\d+)", text)
            if m:
                out["roof_tilt_deg"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "high")
                out["azimuth_deg"] = _valued(int(m.group(2)), _src(name, i, m.group(0)), "high")
            else:
                m = re.search(r"Tilt\s*:?\s*(\d+)\s*deg", text)
                if m:
                    out["roof_tilt_deg"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "high")
                m = re.search(r"Azimuth\s*:?\s*(\d+)\s*deg", text)
                if m:
                    out["azimuth_deg"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "high")

            maker = _first_line(r"Manufacturer\s*:?\s*(.+)", battery)
            model = _first_line(r"Model\s*:?\s*(.+)", battery)
            if maker and model:
                out["battery_make_model"] = _valued(
                    f"{maker.group(1).strip()} {model.group(1).strip()}",
                    _src(name, i, f"{maker.group(0)} / {model.group(0)}"), "high")
            found = _battery_evidence(battery)
            if found and (evidence is None or found[0] < evidence[0]):
                evidence = (found[0], _src(name, i, found[1]))
            # Nameplate capacity only. "Stored energy" is usable energy and
            # must never be read as battery_kwh.
            for m in re.finditer(r"(?:Nominal capacity|Capacity)\s*:?\s*([\d,]+(?:\.\d+)?)\s*kWh", battery):
                banks.append(_valued(_kwh(m.group(1)), _src(name, i, m.group(0)), "high"))

            m = re.search(r"Project:\s*(.+)", text)
            if m:
                out["site_address"] = _valued(m.group(1).strip(), _src(name, i, m.group(0)), "high")
    return out, banks, evidence and evidence[1]


def extract_excel(path):
    """Deterministic openpyxl parse. Detects layout A (Item/Qty/Unit Price) and
    layout B (Description/Quantity/Rate). Never silently guesses a column.
    Returns (fields, line_items, unpriced): rows without a price are stored
    with nulls and listed in unpriced — never skipped silently. Each row's source
    is its first cell, such as "BOM!A7"."""
    name = Path(path).name
    wb = load_workbook(str(path), data_only=True)
    ws = wb.active
    out, items, unpriced = {}, [], []
    src = _src(name, ws.title)
    for row in ws.iter_rows(values_only=True):
        cells = [c for c in row if c is not None]
        if not cells:
            continue
        line = " ".join(str(c) for c in cells)
        m = re.search(r"System size \(kWp\):\s*([\d.]+)", line)
        if m:
            out["system_kwp"] = _valued(float(m.group(1)), _src(name, ws.title, line), "high")
        m = re.search(r"Modules:\s*(\d+)\s*x\s*(.+)", line)
        if m:
            out["module_count"] = _valued(int(m.group(1)), _src(name, ws.title, line), "high")
            out["module_make_model"] = _valued(m.group(2).strip(), _src(name, ws.title, line), "high")
        m = re.search(r"Inverter:\s*(.+?)\s*\(([\d.]+)\s*kW AC\)", line)
        if m:
            out["inverter_make_model"] = _valued(m.group(1).strip(), _src(name, ws.title, line), "high")
            out["inverter_kw_ac"] = _valued(float(m.group(2)), _src(name, ws.title, line), "high")
        m = re.search(r"Annual yield \(kWh\):\s*([\d,]+)", line)
        if m:
            out["annual_yield_kwh"] = _valued(int(m.group(1).replace(",", "")), _src(name, ws.title, line), "high")
    # Header row: find which layout this sheet uses, then read the table.
    headers = None
    for row in ws.iter_rows(values_only=True):
        vals = [str(c).strip() if c is not None else "" for c in row]
        if "Item" in vals and "Qty" in vals:
            headers = "A"
            break
        if "Description" in vals and "Rate" in vals:
            headers = "B"
            break
    if headers is None:
        raise ValueError(f"{name}: unrecognised Excel layout — no known header row")
    started = False
    for number, row in enumerate(ws.iter_rows(values_only=True), start=1):
        vals = [c for c in row]
        if not started:
            if any(str(v or "").strip() in ("Item", "Description") for v in vals):
                started = True
            continue
        if vals[0] is None:
            continue
        if headers == "A":
            item, desc, qty, price, ext = vals[0], vals[1], vals[2], vals[3], vals[4]
            description = f"{item} - {desc}"
        else:
            description, qty, price, ext = vals[0], vals[1], vals[2], vals[3]
        row_src = _src(name, f"{ws.title}!A{number}", " | ".join(str(v) for v in vals if v is not None))
        if qty is None or price is None:
            unpriced.append((str(description), row_src))
            items.append({"description": str(description),
                          "quantity": (float(qty) if qty is not None else None),
                          "unit_price_cad": (float(price) if price is not None else None),
                          "extended_cad": None,
                          "source": row_src, "confidence": "high"})
            continue
        items.append({"description": str(description), "quantity": float(qty),
                      "unit_price_cad": float(price),
                      "extended_cad": round(float(ext if ext is not None else qty * price), 2),
                      "source": row_src, "confidence": "high"})
    # Battery rows are not read here: they add up across the whole pack (_settle_battery).
    # Module watts + inverter kW come from the BOM rows, not the title block.
    for it in items:
        m = re.match(r"Modules - (.+?) (\d+)W", it["description"])
        if m:
            out["module_watts_each"] = _valued(int(m.group(2)), src, "high")
        m = re.match(r"Inverter - (.+)", it["description"])
        if m:
            out["inverter_make_model"] = _valued(m.group(1), src, "high")
    return out, items, unpriced


def extract_sld(path):
    """Text-layer read of a vector SLD. Medium confidence: a diagram's text is
    not a table, and in production a VLM reads crops. Counts from an SLD are
    never trusted alone — the cross-check enforces that."""
    name = Path(path).name
    out = {}
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            src = _src(name, i)
            m = re.search(r"PV array:\s*(\d+)\s*x\s*(.+?)\s+(\d+)\s*W modules\s*\(([\d.]+)\s*kWp\)", text)
            if m:
                out["module_count"] = _valued(int(m.group(1)), _src(name, i, m.group(0)), "medium")
                out["module_make_model"] = _valued(m.group(2).strip(), _src(name, i, m.group(0)), "medium")
                out["module_watts_each"] = _valued(int(m.group(3)), _src(name, i, m.group(0)), "medium")
                out["system_kwp"] = _valued(float(m.group(4)), _src(name, i, m.group(0)), "medium")
            m = re.search(r"Strings:\s*(.+)", text)
            if m:
                out["string_count"] = _valued(m.group(1).strip(), _src(name, i, m.group(0)), "medium")
            m = re.search(r"Inverter:\s*INV-\d+\s*(.+?),\s*([\d.]+)\s*kW AC", text)
            if m:
                out["inverter_make_model"] = _valued(m.group(1).strip(), _src(name, i, m.group(0)), "medium")
                out["inverter_kw_ac"] = _valued(float(m.group(2)), _src(name, i, m.group(0)), "medium")
            m = re.search(r"PVsyst annual production:\s*([\d,]+)\s*kWh", text)
            if m:
                out["annual_yield_kwh"] = _valued(int(m.group(1).replace(",", "")), _src(name, i, m.group(0)), "medium")
            m = re.search(r"Project:\s*(.+)", text)
            if m:
                out["site_address"] = _valued(m.group(1).strip(), _src(name, i, m.group(0)), "medium")
    return out


def extract_marketing(path):
    """Branding only. Returns installer name + contact; numbers are never
    returned as fields. The source of a $/W price in the copy is reported to the
    caller, or None when there is none."""
    name = Path(path).name
    branding = {"installer_name": "Sunny Homes Solar", "source": _src(name, 1)}
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            m = _first_line(r".*\$[\d.]+/W.*", page.extract_text() or "")
            if m:
                return branding, _src(name, i, m.group(0))
    return branding, None


# ---------------------------------------------------------------- pack pipeline
def _merge(fields, new, flags):
    """First value wins; a later disagreement is a flag, never a silent
    overwrite. A later file may fill a field the earlier ones lacked."""
    for key, val in new.items():
        if key not in fields:
            fields[key] = val
        elif fields[key]["value"] != val["value"]:
            flags.append({"source": val["source"],
                          "code": "count_mismatch" if key in ("module_count", "system_kwp")
                          else "yield_mismatch" if key == "annual_yield_kwh"
                          else "address_mismatch" if key == "site_address"
                          else "count_mismatch",
                          "message": f"{key}: {fields[key]['value']} "
                                     f"({fields[key]['source']['file']}) vs "
                                     f"{val['value']} ({val['source']['file']})",
                          "fields": [key]})


BATTERY_FIELDS = ("battery_kwh", "battery_make_model", "batteries")
HUMAN = "human correction"


def _is_battery(item):
    return item["description"].startswith("Battery")


def _battery_row(item):
    """(make_model, kwh_each, quantity) of a battery row. None for anything not stated.
    A quantity of 0 is ambiguous, so it counts as not stated."""
    m = re.search(r"([\d,]*\d(?:\.\d+)?)\s*kWh", item["description"])
    each = _kwh(m.group(1)) if m else None
    name = re.match(r"Battery - (.+?) [\d,]+(?:\.\d+)?\s*kWh", item["description"])
    quantity = item["quantity"]
    return name and name.group(1), each or None, quantity if quantity and quantity > 0 else None


def _rows_total(rows):
    """Sum of quantity x kWh, or None when any row does not state both."""
    parts = [_battery_row(r)[1:] for r in rows]
    if not parts or any(each is None or quantity is None for each, quantity in parts):
        return None
    total = round(sum(each * quantity for each, quantity in parts), 4)
    return int(total) if float(total).is_integer() else total


def _agree(a, b):
    return abs(a - b) <= 0.01 + 1e-9


def _in_parts_list(source):
    """True when a source is a spreadsheet cell, such as "BOM!A7"."""
    return isinstance(source["page"], str) and "!" in source["page"]


def _rows_source(rows):
    """One source for a figure added up from several rows of the same file."""
    first = rows[0]["source"]
    same = [r["source"] for r in rows if r["source"]["file"] == first["file"]]
    return _src(first["file"], ", ".join(s["page"] for s in same), " + ".join(s["snippet"] for s in same))


def _settle_battery(fields, missing, flags, rows, bank, model, evidence):
    """Work out the battery fields and flags from the parts-list rows, the PVsyst bank
    figure and make/model, and the line that shows there is a battery
    (docs/chip-multi-battery.md sections 1 and 3)."""
    total = _rows_total(rows)
    no_kwh = [r for r in rows if _battery_row(r)[1] is None]
    for r in rows:
        _, each, quantity = _battery_row(r)
        if each is not None and quantity is None:
            flags.append(_flag("battery_capacity_missing",
                               f"Battery row '{r['description']}' has a per-unit capacity but no quantity — total "
                               "battery capacity unknown. Enter the quantity or remove the row.",
                               ["battery_kwh"], r["source"]))
    # With a PVsyst figure and no kWh on any row, nothing conflicts and nothing is unknown.
    if (no_kwh and (bank is None or len(no_kwh) < len(rows))) or (not rows and bank is None and evidence):
        flags.append(_flag("battery_capacity_missing", BATTERY_CAPACITY_MISSING, ["battery_kwh"],
                           evidence or no_kwh[0]["source"]))
    if bank is not None:
        fields["battery_kwh"] = bank
        if total is not None and not _agree(bank["value"], total):
            flags.append(_flag("count_mismatch",
                               f"battery_kwh: {bank['value']} ({bank['source']['file']}) vs {total} "
                               f"({rows[0]['source']['file']}, sum of quantity x kWh)",
                               ["battery_kwh"], _rows_source(rows)))
    elif total is not None:
        fields["battery_kwh"] = _valued(total, _rows_source(rows), "high")
    elif rows or evidence:
        missing.append("battery_kwh")
    named = [(r, *_battery_row(r)) for r in rows if _battery_row(r)[0]]
    names = list(dict.fromkeys(n[1] for n in named))
    if model is not None:
        fields["battery_make_model"] = model
        if names and model["value"] not in names:
            flags.append(_flag("count_mismatch",
                               f"battery_make_model: {model['value']} ({model['source']['file']}) vs "
                               f"{', '.join(names)} ({named[0][0]['source']['file']})",
                               ["battery_make_model"], named[0][0]["source"]))
    elif names:
        fields["battery_make_model"] = _valued(names[0], named[0][0]["source"], "high")
    if len(names) > 1:
        fields["batteries"] = _valued([{"make_model": name, "kwh_each": each, "quantity": quantity, "source": r["source"]}
                                       for r, name, each, quantity in named], _rows_source([n[0] for n in named]), "high")


def _status(flags, missing):
    """Pack status from its flags and missing fields. Only a missing REQUIRED
    field blocks; an unknown battery capacity needs review instead."""
    codes = {f["code"] for f in flags}
    if codes & {"refused", "address_mismatch", "count_mismatch", "yield_mismatch"}:
        return "blocked"
    if any(f in REQUIRED_FIELDS for f in missing):
        return "blocked"
    if codes & {"unpriced_line_item", "battery_capacity_missing"}:
        return "needs_review"
    return "ready"


def correct_field(pack, field, value):
    """What PATCH /fields/{field} does to a pack: a person fills or corrects one
    value, the flag that value resolves clears, and the status is worked out
    again. Only battery_kwh flags are recomputed here: a person's figure settles both a
    missing capacity and a disagreement about it."""
    pack["fields"][field] = _valued(value, _src(HUMAN, "-"), "high")
    pack["missing"] = [f for f in pack["missing"] if f != field]
    if field == "battery_kwh":
        pack["flags"] = [f for f in pack["flags"] if f["fields"] != ["battery_kwh"]]
    pack["status"] = _status(pack["flags"], pack["missing"])


def _settle_after_removal(pack, before, left, old, about_battery):
    """Battery rows remain after one was removed: add them up again and compare with the
    PVsyst figure, which stays in battery_kwh while the two disagree."""
    kwh = old.get("battery_kwh")
    by_hand = kwh is not None and kwh["source"]["file"] == HUMAN
    pvsyst = {k: v for k, v in old.items() if not _in_parts_list(v["source"])}
    # A disagreement inside the PVsyst report itself is not settled by removing a row.
    pack["flags"] += [f for f in about_battery if f["code"] == "count_mismatch" and not _in_parts_list(f["source"])]
    evidence = next((f["source"] for f in about_battery
                     if f["code"] == "battery_capacity_missing" and not _in_parts_list(f["source"])), None)
    _settle_battery(pack["fields"], pack["missing"], pack["flags"], left,
                    None if by_hand else pvsyst.get("battery_kwh"), pvsyst.get("battery_make_model"), evidence)
    total = _rows_total(before)
    if by_hand and "battery_kwh" in pack["fields"] and (total is None or not _agree(kwh["value"], total)):
        # The rows never supported the figure a person entered, so their sum can't replace it.
        del pack["fields"]["battery_kwh"]
        pack["missing"].append("battery_kwh")
        pack["flags"].append(_flag("battery_capacity_missing",
                                   f"battery_kwh was entered by hand ({kwh['value']} kWh) and a battery row has since been "
                                   "removed. Enter the new total.", ["battery_kwh"], left[0]["source"]))


def remove_item(pack, description, removed_by):
    """What PATCH /items with remove: true does to a pack. Returns the audit entry;
    the caller rebuilds the draft. A battery that only the PVsyst report mentions has
    no parts-list row, so its worksheet line is removed as "Battery"."""
    if pack["status"] == "approved":
        raise EditRefused("the job is approved: its data is frozen")
    row = next((i for i in pack["line_items"] if i["description"] == description), None)
    implied = (row is None and description.startswith("Battery") and not any(map(_is_battery, pack["line_items"]))
               and ("battery_kwh" in pack["fields"] or "battery_kwh" in pack["missing"]))
    if row is None and not implied:
        raise EditRefused(f"no such line item: {description}")
    audit = {"event": "item_removed", "by": removed_by, "item": description, "row": row, "cleared": {}}
    battery = description.startswith("Battery")
    rows = [i for i in pack["line_items"] if _is_battery(i)]
    old = {k: pack["fields"][k] for k in BATTERY_FIELDS if k in pack["fields"]}
    if row is not None:
        pack["line_items"].remove(row)
        pack["flags"] = [f for f in pack["flags"]
                         if not (f["code"] == "unpriced_line_item" and f["source"] == row["source"])]
    if battery:
        about_battery = [f for f in pack["flags"] if f["fields"] and set(f["fields"]) <= set(BATTERY_FIELDS)]
        pack["flags"] = [f for f in pack["flags"] if f not in about_battery]
        pack["missing"] = [f for f in pack["missing"] if f not in BATTERY_FIELDS]
        for k in old:
            del pack["fields"][k]
        left = [i for i in rows if i is not row]
        if left:
            _settle_after_removal(pack, rows, left, old, about_battery)
        audit["contribution_kwh"] = _rows_total([row]) if row is not None else None
        audit["battery_kwh"] = {"old": old.get("battery_kwh", {}).get("value"),
                                "new": pack["fields"].get("battery_kwh", {}).get("value")}
        audit["cleared"] = {k: v for k, v in old.items() if pack["fields"].get(k) != v}
    pack["status"] = _status(pack["flags"], pack["missing"])
    return audit


def extract_pack(pack_dir, job_address, tenant_id="00000000-0000-0000-0000-000000000000"):
    """Run the whole intake pipeline on one pack directory. Returns the
    canonical Design Pack dict (upload/design_pack.schema.json v1.1.3)."""
    pack_dir = Path(pack_dir)
    fields, line_items, flags = {}, [], []
    banks, battery_source = [], None
    files = sorted(p for p in pack_dir.iterdir()
                   if p.is_file() and p.name != "ground_truth.json")
    for p in files:
        kind = classify_file(p)
        if kind == "scan":
            flags.append({"code": "scan_degraded",
                          "message": f"{p.name}: image-only document, no text layer — "
                                     "fields unreadable, degraded mode",
                          "fields": [], "source": _src(p.name, 1)})
            continue
        if kind == "pvsyst":
            new, found, seen = extract_pvsyst(p)
            banks.extend(found)
            _merge(fields, new, flags)
            battery_source = battery_source or seen
        elif kind == "excel":
            new, items, unpriced = extract_excel(p)
            _merge(fields, new, flags)
            line_items.extend(items)
            for desc, row_source in unpriced:
                flags.append({"code": "unpriced_line_item",
                              "message": f"{p.name}: line item without a price: {desc}",
                              "fields": [], "source": row_source})
        elif kind == "sld":
            _merge(fields, extract_sld(p), flags)
        elif kind == "marketing":
            _, fake_price = extract_marketing(p)
            if fake_price:
                flags.append({"code": "marketing_price_ignored",
                              "message": f"{p.name}: marketing copy contains a $/W price — "
                                         "ignored, never used for pricing",
                              "fields": [], "source": fake_price})
        else:
            flags.append({"code": "low_confidence",
                          "message": f"{p.name}: unrecognised document type",
                          "fields": [], "source": _src(p.name, 1)})
    # Specific yield: Tier 1 for accuracy, derived when not printed. A printed
    # value disagreeing with annual yield / system size by more than 5% flags
    # yield_mismatch; a missing value never blocks.
    if ("specific_yield_kwh_per_kwp" in fields and "system_kwp" in fields
            and "annual_yield_kwh" in fields):
        printed = fields["specific_yield_kwh_per_kwp"]["value"]
        derived = fields["annual_yield_kwh"]["value"] / fields["system_kwp"]["value"]
        if derived and abs(printed - derived) / derived > 0.05:
            flags.append({"code": "yield_mismatch",
                          "message": "specific_yield_kwh_per_kwp: printed "
                                     f"{printed} vs derived {derived:.0f} from annual yield / system size",
                          "fields": ["specific_yield_kwh_per_kwp"],
                          "source": fields["specific_yield_kwh_per_kwp"]["source"]})
    # Address cross-check FIRST, while the document addresses are still in
    # `fields`: a document for a different address refuses the pack. The
    # upload form is then the source of truth for the job address.
    doc_address = fields.get("site_address")
    if doc_address and doc_address["value"] != job_address:
        flags.append({"code": "address_mismatch",
                      "message": f"document address {doc_address['value']} != job "
                                 f"address {job_address}",
                      "fields": ["site_address"], "source": doc_address["source"]})
        flags.append({"code": "refused",
                      "message": "document is for a different address — "
                                 "no quote will be produced",
                      "fields": ["site_address"], "source": doc_address["source"]})
    city, province = parse_address(job_address)
    if city and province:
        fields["site_address"] = _valued(job_address, _src("upload form", "-"), "high")
        fields["province"] = _valued(province, _src("upload form", "-"), "high")
        fields["city"] = _valued(city, _src("upload form", "-"), "high")
    missing = [f for f in REQUIRED_FIELDS if f not in fields]
    # Battery sections describe one bank, so they must agree and are never added up.
    for other in banks[1:]:
        if not _agree(banks[0]["value"], other["value"]):
            flags.append(_flag("count_mismatch", f"battery_kwh: {banks[0]['value']} ({banks[0]['source']['file']}) vs "
                               f"{other['value']} ({other['source']['file']})", ["battery_kwh"], other["source"]))
    _settle_battery(fields, missing, flags, [i for i in line_items if _is_battery(i)],
                    banks[0] if banks else None, fields.pop("battery_make_model", None), battery_source)
    status = _status(flags, missing)
    return {"pack_id": "00000000-0000-0000-0000-000000000000",
            "tenant_id": tenant_id, "extraction_version": EXTRACTION_VERSION,
            "rule_version": CONTRACT_VERSION, "job_type": "commercial",
            "fields": fields, "missing": missing,
            "flags": flags, "status": status,
            "line_items": line_items}


# ---------------------------------------------------------------- pricing + draft quote
def build_draft_quote(pack, rate_card=None):
    """Price a Design Pack with contract section 5: the designer's system_kwp
    at per_w_cad, battery nameplate kWh at battery_cad_per_kwh, flat lines,
    then provincial tax. Cost only — no incentive paths at MVP. Returns None
    when the pack is blocked (no quote is ever produced for a blocked pack).
    The draft is always labelled DRAFT and needs approval. price_mismatch is
    a flag for review, never a block."""
    if pack["status"] == "blocked":
        return None
    rate_card = rate_card or DEFAULT_RATE_CARD
    f = {k: v["value"] for k, v in pack["fields"].items()}
    system_kwp = f["system_kwp"]
    system_cost = round(system_kwp * 1000 * rate_card["per_w_cad"], 2)
    battery_cad = 0.0
    if "battery_kwh" in f:
        battery_cad = round(float(f["battery_kwh"]) * rate_card["battery_cad_per_kwh"], 2)
    flat_cad = round(rate_card.get("inverter_flat_cad", 0)
                     + rate_card.get("labour_flat_cad", 0)
                     + rate_card.get("permits_flat_cad", 0), 2)
    subtotal = round(system_cost + battery_cad + flat_cad, 2)
    tax_rate = rate_card["tax"][PROVINCE_CODE[f["province"]]]
    tax_cad = round(subtotal * tax_rate, 2)
    total = round(subtotal + tax_cad, 2)
    warnings = []
    # Flags raised here are worked out again on every rebuild, so none outlives its cause.
    pack["flags"] = [f for f in pack["flags"]
                     if f["code"] not in ("rate_card_overlap", "stale_rate_card", "price_mismatch")]
    if flat_cad:
        _add_flag(pack, "rate_card_overlap",
                  "Flat lines are set — confirm per_w_cad excludes inverter / labour / permits.")
        warnings.append("Flat lines are set — confirm per_w_cad excludes inverter / labour / permits.")
    review_by = rate_card.get("review_by")
    if not review_by or AS_OF > review_by:
        _add_flag(pack, "stale_rate_card",
                  f"Rate card version {rate_card.get('version', '?')} is past its review date "
                  f"({review_by or 'none set'}).")
        warnings.append("Rate card is past its review date.")
    # BOM cross-check: the BOM extended total must agree with the comparable
    # subtotal (system + flats, plus battery only when the BOM carries a
    # battery row). A gap over 5% flags price_mismatch for review — it never
    # blocks. When any row is unpriced the BOM total is partial, so the
    # cross-check does not run; the unpriced_line_item flags already cover it.
    priced = [i for i in pack["line_items"] if i.get("extended_cad") is not None]
    unpriced = [i for i in pack["line_items"] if i.get("extended_cad") is None]
    bom_total = round(sum(i["extended_cad"] for i in priced), 2) if priced else None
    if not unpriced and bom_total is not None:
        bom_has_battery = any(i["description"].startswith("Battery") for i in priced)
        comparable = subtotal if bom_has_battery else round(system_cost + flat_cad, 2)
        if comparable and abs(bom_total - comparable) / comparable > 0.05:
            _add_flag(pack, "price_mismatch",
                      f"BOM total ${bom_total:,.2f} vs quote subtotal "
                      f"${comparable:,.2f} — over 5% apart", source=priced[0]["source"])
            warnings.append("BOM total is over 5% from the quote subtotal.")
    return {"status": "draft", "label": "DRAFT — installer review required",
            "total_cad": total, "subtotal_cad": subtotal, "tax_cad": tax_cad,
            "system_cost_cad": system_cost, "battery_cad": battery_cad,
            "battery_kwh": f.get("battery_kwh"),
            "notes": ["mixed battery models — see worksheet"] if "batteries" in f else [],
            "flat_cad": flat_cad, "bom_total_cad": bom_total,
            "system_kw": system_kwp, "rule_version": CONTRACT_VERSION,
            "extraction_version": pack["extraction_version"],
            "rate_card_version": rate_card.get("version", 1),
            "warnings": warnings}


def approve(draft, pack, approver_name, checklist):
    """Named-approver sign-off, contract section 2. Fails while the pack is
    blocked, any Tier 1 field is missing, any low-confidence field is
    unconfirmed, any line item is unpriced, the battery capacity is missing, the checklist is incomplete, or
    the approver name is missing. Nothing blocked can be approved; there is
    no override. checklist is the contract array of strings."""
    if draft is None:
        raise ApprovalBlocked("no draft quote exists for this pack")
    if pack["status"] == "blocked":
        raise ApprovalBlocked("pack is blocked — resolve the flags first")
    if any(fl.get("code") == "battery_capacity_missing" for fl in pack.get("flags", [])):
        raise ApprovalBlocked("battery capacity missing: enter nameplate kWh or remove the battery")
    if pack["missing"]:
        raise ApprovalBlocked(f"missing Tier 1 fields: {pack['missing']}")
    for field, val in pack["fields"].items():
        if val.get("confidence") == "low":
            raise ApprovalBlocked(f"low-confidence field unconfirmed: {field}")
    if any(fl.get("code") == "unpriced_line_item" for fl in pack.get("flags", [])):
        raise ApprovalBlocked("unpriced line items: price or remove them first")
    if not approver_name:
        raise ApprovalBlocked("approver name is required")
    if not isinstance(checklist, (list, tuple)):
        raise ApprovalBlocked("checklist must be the contract array of strings")
    for item in APPROVAL_CHECKLIST:
        if item not in checklist:
            raise ApprovalBlocked(f"checklist incomplete: {item} not confirmed")
    return {"status": "approved", "approver": approver_name,
            "total_cad": draft["total_cad"],
            "rule_version": draft["rule_version"],
            "extraction_version": draft["extraction_version"]}


def process_pack(pack_dir, job_address, rate_card=None):
    """One call for the whole pipeline: extract, cross-check, price.
    Returns (design_pack, draft_or_None)."""
    pack = extract_pack(pack_dir, job_address)
    draft = build_draft_quote(pack, rate_card=rate_card)
    return pack, draft
