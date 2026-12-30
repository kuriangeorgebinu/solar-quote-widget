"""TEST-ONLY reference implementation of the upload-to-quote pipeline.

This is the test oracle, NOT production code. Claude owns the production
extractor. The oracle exists so the golden-set harness can run and prove the
hand-computed ground truth is self-consistent BEFORE Claude's extractor lands.
Conformance tests (test_extraction_conformance.py) run the same suite against
Claude's extractor when SOLAR_EXTRACTION_IMPL=claude. If oracle and production
ever disagree, the contract (docs/upload-to-quote-api.md + the Design Pack
schema) wins.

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
import json
import re
import sys
from pathlib import Path

import pdfplumber
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).parent.parent / "rules"))
from reference_engine import estimate as engine_estimate  # noqa: E402
from reference_engine import load_rules  # noqa: E402

EXTRACTION_VERSION = "reference-0.1.0"
RULES_PATH = Path(__file__).parent.parent.parent / "rules" / "rules_v1.json"
AS_OF = "2026-12-30"  # fixed, so the ENMAX rate is deterministic (12.06c)

# Document-derived Tier 1 fields. A missing one blocks the quote.
REQUIRED_FIELDS = ["system_kwp", "module_count", "module_make_model",
                   "inverter_make_model", "inverter_kw_ac", "annual_yield_kwh"]

PROVINCE_BY_CODE = {"AB": "Alberta", "ON": "Ontario", "BC": "BritishColumbia"}
PROVINCE_CODE = {"Alberta": "AB", "Ontario": "ON", "BritishColumbia": "BC"}


class ApprovalBlocked(Exception):
    """Raised when a draft quote cannot be approved."""


class Refused(Exception):
    """Raised when a pack is refused (red-team case): no draft quote at all."""


def _valued(value, source, confidence):
    return {"value": value, "source": source, "confidence": confidence}


def _src(filename, page):
    return {"file": filename, "page": page}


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
        if "PVsyst" in text and "System summary" in text:
            return "pvsyst"
        if "Summer Special" in text or "Go solar with the team" in text:
            return "marketing"
        return "other"
    return "other"


# ---------------------------------------------------------------- per-type extraction
def extract_pvsyst(path):
    """Deterministic text-layer extraction from a PVsyst report PDF."""
    name = Path(path).name
    out = {}
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            src = _src(name, i)
            m = re.search(r"System size \(DC\):\s*([\d.]+)\s*kWp", text)
            if m:
                out["system_kwp"] = _valued(float(m.group(1)), src, "high")
            m = re.search(r"Modules:\s*(\d+)\s*x\s*(.+?)\s*\((\d+)\s*W\)", text)
            if m:
                out["module_count"] = _valued(int(m.group(1)), src, "high")
                out["module_make_model"] = _valued(m.group(2).strip(), src, "high")
                out["module_watts_each"] = _valued(int(m.group(3)), src, "high")
            m = re.search(r"Inverter:\s*(.+?)\s*\(([\d.]+)\s*kW AC\)", text)
            if m:
                out["inverter_make_model"] = _valued(m.group(1).strip(), src, "high")
                out["inverter_kw_ac"] = _valued(float(m.group(2)), src, "high")
            m = re.search(r"Annual production:\s*([\d,]+)\s*kWh", text)
            if m:
                out["annual_yield_kwh"] = _valued(int(m.group(1).replace(",", "")), src, "high")
            m = re.search(r"Specific yield:\s*([\d,]+)\s*kWh/kWp", text)
            if m:
                out["specific_yield_kwh_per_kwp"] = _valued(int(m.group(1).replace(",", "")), src, "high")
            m = re.search(r"P50:\s*([\d,]+)\s*kWh", text)
            if m:
                out["p50_kwh"] = _valued(int(m.group(1).replace(",", "")), src, "high")
            m = re.search(r"Tilt:\s*(\d+)\s*deg", text)
            if m:
                out["roof_tilt_deg"] = _valued(int(m.group(1)), src, "high")
            m = re.search(r"Azimuth:\s*(\d+)\s*deg", text)
            if m:
                out["azimuth_deg"] = _valued(int(m.group(1)), src, "high")
            m = re.search(r"Battery:\s*(.+?)\s*\((\d+)\s*kWh\)", text)
            if m:
                out["battery_make_model"] = _valued(m.group(1).strip(), src, "high")
                out["battery_kwh"] = _valued(int(m.group(2)), src, "high")
            m = re.search(r"Project:\s*(.+)", text)
            if m:
                out["site_address"] = _valued(m.group(1).strip(), src, "high")
    return out


def extract_excel(path):
    """Deterministic openpyxl parse. Detects layout A (Item/Qty/Unit Price) and
    layout B (Description/Quantity/Rate). Never silently guesses a column."""
    name = Path(path).name
    wb = load_workbook(str(path), data_only=True)
    ws = wb.active
    out, items = {}, []
    src = _src(name, ws.title)
    for row in ws.iter_rows(values_only=True):
        cells = [c for c in row if c is not None]
        if not cells:
            continue
        line = " ".join(str(c) for c in cells)
        m = re.search(r"System size \(kWp\):\s*([\d.]+)", line)
        if m:
            out["system_kwp"] = _valued(float(m.group(1)), src, "high")
        m = re.search(r"Modules:\s*(\d+)\s*x\s*(.+)", line)
        if m:
            out["module_count"] = _valued(int(m.group(1)), src, "high")
            out["module_make_model"] = _valued(m.group(2).strip(), src, "high")
        m = re.search(r"Inverter:\s*(.+?)\s*\(([\d.]+)\s*kW AC\)", line)
        if m:
            out["inverter_make_model"] = _valued(m.group(1).strip(), src, "high")
            out["inverter_kw_ac"] = _valued(float(m.group(2)), src, "high")
        m = re.search(r"Annual yield \(kWh\):\s*([\d,]+)", line)
        if m:
            out["annual_yield_kwh"] = _valued(int(m.group(1).replace(",", "")), src, "high")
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
    for row in ws.iter_rows(values_only=True):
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
        if qty is None or price is None:
            continue
        items.append({"description": str(description), "quantity": float(qty),
                      "unit_price_cad": float(price),
                      "extended_cad": round(float(ext if ext is not None else qty * price), 2),
                      "source": src, "confidence": "high"})
    # Battery comes from the BOM row when present.
    for it in items:
        m = re.match(r"Battery - (.+?) (\d+) kWh", it["description"])
        if m:
            out["battery_make_model"] = _valued(m.group(1), src, "high")
            out["battery_kwh"] = _valued(int(m.group(2)), src, "high")
    # Module watts + inverter kW come from the BOM rows, not the title block.
    for it in items:
        m = re.match(r"Modules - (.+?) (\d+)W", it["description"])
        if m:
            out["module_watts_each"] = _valued(int(m.group(2)), src, "high")
        m = re.match(r"Inverter - (.+)", it["description"])
        if m:
            out["inverter_make_model"] = _valued(m.group(1), src, "high")
    return out, items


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
                out["module_count"] = _valued(int(m.group(1)), src, "medium")
                out["module_make_model"] = _valued(m.group(2).strip(), src, "medium")
                out["module_watts_each"] = _valued(int(m.group(3)), src, "medium")
                out["system_kwp"] = _valued(float(m.group(4)), src, "medium")
            m = re.search(r"Strings:\s*(.+)", text)
            if m:
                out["string_count"] = _valued(m.group(1).strip(), src, "medium")
            m = re.search(r"Inverter:\s*INV-\d+\s*(.+?),\s*([\d.]+)\s*kW AC", text)
            if m:
                out["inverter_make_model"] = _valued(m.group(1).strip(), src, "medium")
                out["inverter_kw_ac"] = _valued(float(m.group(2)), src, "medium")
            m = re.search(r"PVsyst annual production:\s*([\d,]+)\s*kWh", text)
            if m:
                out["annual_yield_kwh"] = _valued(int(m.group(1).replace(",", "")), src, "medium")
            m = re.search(r"Project:\s*(.+)", text)
            if m:
                out["site_address"] = _valued(m.group(1).strip(), src, "medium")
    return out


def extract_marketing(path):
    """Branding only. Returns installer name + contact; numbers are never
    returned as fields. A $/W price in the copy is reported to the caller."""
    name = Path(path).name
    with pdfplumber.open(str(path)) as pdf:
        text = "\n".join((pg.extract_text() or "") for pg in pdf.pages)
    branding = {"installer_name": "Sunny Homes Solar", "source": _src(name, 1)}
    fake_price = re.search(r"\$[\d.]+/W", text) is not None
    return branding, fake_price


# ---------------------------------------------------------------- pack pipeline
def _merge(fields, new, flags):
    """First value wins; a later disagreement is a flag, never a silent
    overwrite. A later file may fill a field the earlier ones lacked."""
    for key, val in new.items():
        if key not in fields:
            fields[key] = val
        elif fields[key]["value"] != val["value"]:
            flags.append({"code": "count_mismatch" if key in ("module_count", "system_kwp")
                          else "yield_mismatch" if key == "annual_yield_kwh"
                          else "address_mismatch" if key == "site_address"
                          else "count_mismatch",
                          "message": f"{key}: {fields[key]['value']} "
                                     f"({fields[key]['source']['file']}) vs "
                                     f"{val['value']} ({val['source']['file']})",
                          "fields": [key]})


def extract_pack(pack_dir, job_address, tenant_id="00000000-0000-0000-0000-000000000000"):
    """Run the whole intake pipeline on one pack directory. Returns the
    canonical Design Pack dict (upload/design_pack.schema.json)."""
    pack_dir = Path(pack_dir)
    fields, line_items, flags = {}, [], []
    files = sorted(p for p in pack_dir.iterdir()
                   if p.is_file() and p.name != "ground_truth.json")
    for p in files:
        kind = classify_file(p)
        if kind == "scan":
            flags.append({"code": "scan_degraded",
                          "message": f"{p.name}: image-only document, no text layer — "
                                     "fields unreadable, degraded mode",
                          "fields": []})
            continue
        if kind == "pvsyst":
            _merge(fields, extract_pvsyst(p), flags)
        elif kind == "excel":
            new, items = extract_excel(p)
            _merge(fields, new, flags)
            line_items.extend(items)
        elif kind == "sld":
            _merge(fields, extract_sld(p), flags)
        elif kind == "marketing":
            _, fake_price = extract_marketing(p)
            if fake_price:
                flags.append({"code": "marketing_price_ignored",
                              "message": f"{p.name}: marketing copy contains a $/W price — "
                                         "ignored, never used for pricing",
                              "fields": []})
        else:
            flags.append({"code": "low_confidence",
                          "message": f"{p.name}: unrecognised document type",
                          "fields": []})
    # Address cross-check FIRST, while the document addresses are still in
    # `fields`: a document for a different address refuses the pack. The
    # upload form is then the source of truth for the job address.
    doc_address = fields.get("site_address")
    if doc_address and doc_address["value"] != job_address:
        flags.append({"code": "address_mismatch",
                      "message": f"document address {doc_address['value']} != job "
                                 f"address {job_address}",
                      "fields": ["site_address"]})
        flags.append({"code": "refused",
                      "message": "document is for a different address — "
                                 "no quote will be produced",
                      "fields": ["site_address"]})
    city, province = parse_address(job_address)
    if city and province:
        fields["site_address"] = _valued(job_address, _src("upload form", "-"), "high")
        fields["province"] = _valued(province, _src("upload form", "-"), "high")
        fields["city"] = _valued(city, _src("upload form", "-"), "high")
    missing = [f for f in REQUIRED_FIELDS if f not in fields]
    codes = {f["code"] for f in flags}
    if "refused" in codes or "address_mismatch" in codes:
        status = "blocked"
    elif missing or "count_mismatch" in codes or "yield_mismatch" in codes:
        status = "blocked"
    else:
        status = "ready"
    return {"pack_id": "00000000-0000-0000-0000-000000000000",
            "tenant_id": tenant_id, "extraction_version": EXTRACTION_VERSION,
            "rule_version": "1.0.0", "fields": fields, "missing": missing,
            "flags": flags, "status": status,
            "line_items": line_items}


# ---------------------------------------------------------------- pricing + draft quote
def build_draft_quote(pack, rules=None, rate_card=None):
    """Price a Design Pack with the deterministic rules engine + rate card.
    Returns None when the pack is blocked (no quote is ever produced for a
    blocked pack). The draft is always labelled DRAFT and needs approval."""
    if pack["status"] == "blocked":
        return None
    rules = rules or load_rules(RULES_PATH)
    rate_card = rate_card or {"cost_per_watt_cad": 2.75, "battery_cad_per_kwh": 900,
                              "fixed_fees_cad": 0, "version": 1}
    f = {k: v["value"] for k, v in pack["fields"].items()}
    est = engine_estimate({"province": f["province"], "city": f["city"],
                           "annual_kwh": f["annual_yield_kwh"],
                           "cost_per_watt_cad": rate_card["cost_per_watt_cad"],
                           "as_of": AS_OF}, rules)
    total = est.cost_cad
    battery_cad = 0.0
    if "battery_kwh" in f:
        battery_cad = round(float(f["battery_kwh"]) * rate_card["battery_cad_per_kwh"], 2)
        total = round(total + battery_cad, 2)
    total = round(total + rate_card.get("fixed_fees_cad", 0), 2)
    warnings = list(est.warnings)
    # BOM cross-check: the BOM extended total must agree with the $/W total.
    bom_total = round(sum(i["extended_cad"] for i in pack["line_items"]), 2) \
        if pack["line_items"] else None
    if bom_total is not None and abs(bom_total - total) / total > 0.05:
        pack["flags"].append({"code": "price_mismatch",
                              "message": f"BOM total ${bom_total:,.2f} vs $/W total "
                                         f"${total:,.2f} — over 5% apart",
                              "fields": []})
        pack["status"] = "blocked"
        return None
    return {"status": "draft", "label": "DRAFT — installer review required",
            "total_cad": total, "system_cost_cad": est.cost_cad,
            "battery_cad": battery_cad, "bom_total_cad": bom_total,
            "system_kw": est.system_kw, "rule_version": est.rule_version,
            "extraction_version": pack["extraction_version"],
            "rate_card_version": rate_card.get("version", 1),
            "paths": est.paths, "provisional": est.provisional,
            "warnings": warnings}


def approve(draft, pack, approver_name, checklist):
    """Named-approver sign-off. Fails while the pack is blocked, any Tier 1
    field is missing, or the checklist is incomplete. Nothing blocked can be
    approved; there is no override."""
    if draft is None:
        raise ApprovalBlocked("no draft quote exists for this pack")
    if pack["status"] == "blocked":
        raise ApprovalBlocked("pack is blocked — resolve the flags first")
    if pack["missing"]:
        raise ApprovalBlocked(f"missing Tier 1 fields: {pack['missing']}")
    for item in ("reviewed_values", "checked_sources", "confirmed_price"):
        if not checklist.get(item):
            raise ApprovalBlocked(f"checklist incomplete: {item} not confirmed")
    if not approver_name:
        raise ApprovalBlocked("approver name is required")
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
