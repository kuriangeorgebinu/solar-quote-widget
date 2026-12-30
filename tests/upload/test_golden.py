"""Golden-set tests — the accuracy bars from docs/upload-to-quote-plan.md §5.

Runs against the TEST-ONLY reference oracle (reference_extraction.py). The same
assertions are re-run against Claude's production extractor by
test_extraction_conformance.py when it exists. Every expected number is
hand-computed in tests/upload/generate_golden.py; if a test fails, the CONTRACT
wins — fix the extractor, not the expectation, unless the expectation itself is
wrong, in which case correct it in the open with a dated note.

Bars (all must pass before any pilot quote reaches a homeowner):
- Tier 1 fields (system kWp, module count, inverter make/model/rating, annual
  yield kWh, P50): 100% exact match on the golden set.
- Tier 2 fields (string counts, roof tilt/azimuth): >=95% exact, every miss flagged.
- End-to-end price: 80% of golden packs within ±5% of the installer's own quote,
  100% within ±10%. Commercial pricing is contract section 5 only (the
  designer's system_kwp at per_w_cad, battery nameplate kWh, flat lines, then
  provincial tax) — cost only, no incentive paths, no provisional state.
- Zero invented values: any field the extractor cannot find is recorded as
  `missing`, never guessed.
- Cross-check: on the multi-doc pack, SLD vs BOM vs PVsyst disagreements must
  all be flagged; an unflagged disagreement fails the suite.
- Red team: a pack with a deliberately wrong SLD, a PVsyst report for a
  different address, and a marketing sheet with a fake price must all be
  refused / routed to human review.
"""
import json

import pytest
from jsonschema import validate

TIER_1 = ["system_kwp", "module_count", "module_make_model", "inverter_make_model",
          "inverter_kw_ac", "annual_yield_kwh", "p50_kwh"]
TIER_2 = ["string_count", "roof_tilt_deg", "azimuth_deg"]


def _values(pack):
    return {k: v["value"] for k, v in pack["fields"].items()}


def _ready_packs(golden_packs):
    return {n: t for n, t in golden_packs.items() if t[2]["expected_status"] == "ready"}


# ---------------------------------------------------------------- schema
def test_design_pack_schema_valid(golden_packs, schema):
    """Every Design Pack the oracle produces validates against the canonical schema."""
    for name, (pack, _, _) in golden_packs.items():
        validate(instance=pack, schema=schema)


# ---------------------------------------------------------------- Tier 1: 100% exact
def test_tier1_fields_100_percent_exact(golden_packs):
    misses = []
    for name, (pack, _, gt) in golden_packs.items():
        if "refused" in gt["expected_flags"]:
            continue  # refused packs are judged on the refusal, not the fields
        got = _values(pack)
        for field in TIER_1:
            if field not in gt["expected_fields"]:
                continue  # this pack's documents do not carry the field
            if field not in got:
                misses.append(f"{name}: {field} missing, expected {gt['expected_fields'][field]}")
            elif got[field] != gt["expected_fields"][field]:
                misses.append(f"{name}: {field} = {got[field]}, expected {gt['expected_fields'][field]}")
    assert not misses, "\n".join(misses)


# ---------------------------------------------------------------- Tier 2: >=95% exact
def test_tier2_fields_at_least_95_percent_exact(golden_packs):
    checked, missed = 0, []
    for name, (pack, _, gt) in golden_packs.items():
        if "refused" in gt["expected_flags"]:
            continue
        got = _values(pack)
        for field in TIER_2:
            if field not in gt["expected_fields"]:
                continue
            checked += 1
            if got.get(field) != gt["expected_fields"][field]:
                missed.append(f"{name}: {field} = {got.get(field)}, "
                              f"expected {gt['expected_fields'][field]}")
    assert checked > 0, "no Tier 2 fields in the golden set — the bar is untested"
    assert len(missed) / checked <= 0.05, f"{len(missed)}/{checked} Tier 2 misses:\n" + "\n".join(missed)


# ---------------------------------------------------------------- zero invented values
def test_zero_invented_values(golden_packs):
    """Every value in a Design Pack must come from a document in that pack or
    the upload form. Anything the extractor cannot find must be in `missing`."""
    problems = []
    for name, (pack, _, gt) in golden_packs.items():
        pack_files = {p.name for p in (pack_dir(name)).iterdir() if p.is_file()}
        for field, val in pack["fields"].items():
            src = val["source"]["file"]
            if src not in pack_files and src != "upload form":
                problems.append(f"{name}: {field} cites unknown source {src}")
        for field in gt["expected_missing"]:
            if field in pack["fields"]:
                problems.append(f"{name}: {field} should be missing, got "
                                f"{pack['fields'][field]['value']}")
        # No field outside the expected set may appear (that would be a guess).
        for field in pack["fields"]:
            if field not in gt["expected_fields"] and field not in (
                    "site_address", "province", "city"):
                problems.append(f"{name}: unexpected field {field} = "
                                f"{pack['fields'][field]['value']}")
    assert not problems, "\n".join(problems)


def pack_dir(name):
    from pathlib import Path
    return Path(__file__).parent / "golden" / name


# ---------------------------------------------------------------- price bars
def test_price_within_5_percent_on_80_percent_and_10_percent_on_all(golden_packs):
    """80% of golden packs within ±5% of the installer's own quote, 100% within
    ±10%. Commercial pricing is contract section 5: the designer's system_kwp
    at per_w_cad, battery nameplate kWh, flat lines, then provincial tax."""
    ready = _ready_packs(golden_packs)
    assert ready, "no ready packs — the price bar is untested"
    within_5, within_10, failures = 0, 0, []
    for name, (_, draft, gt) in ready.items():
        assert draft is not None, f"{name}: ready pack produced no draft quote"
        err = abs(draft["total_cad"] - gt["expected_total_cad"]) / gt["expected_total_cad"]
        if err <= 0.05:
            within_5 += 1
        if err <= 0.10:
            within_10 += 1
        else:
            failures.append(f"{name}: {draft['total_cad']} vs {gt['expected_total_cad']} ({err:.1%})")
    assert within_10 == len(ready), "packs outside ±10%:\n" + "\n".join(failures)
    assert within_5 / len(ready) >= 0.80, \
        f"only {within_5}/{len(ready)} packs within ±5% (need 80%)"


# ---------------------------------------------------------------- cross-checks
def test_cross_check_flags_every_disagreement(golden_packs):
    pack, _, gt = golden_packs["red_sld_mismatch"]
    codes = {f["code"] for f in pack["flags"]}
    assert "count_mismatch" in codes, "SLD (300 modules) vs BOM (240) was not flagged"
    assert pack["status"] == "blocked"
    pack, _, _ = golden_packs["multi_calgary"]
    assert pack["status"] == "ready", "agreeing documents must not block the pack"
    assert not pack["flags"], f"agreeing pack carries flags: {pack['flags']}"


def test_bom_line_items_match_ground_truth(golden_packs):
    for name, (pack, _, gt) in golden_packs.items():
        if not gt["expected_line_items"]:
            continue
        got = {(i["description"], i["quantity"], i["unit_price_cad"], i["extended_cad"])
               for i in pack["line_items"]}
        exp = {(i["description"], i["quantity"], i["unit_price_cad"], i["extended_cad"])
               for i in gt["expected_line_items"]}
        assert got == exp, f"{name}: BOM mismatch\n got {got}\n exp {exp}"


# ---------------------------------------------------------------- red team
def test_red_team_wrong_sld_refused(golden_packs):
    pack, draft, _ = golden_packs["red_sld_mismatch"]
    assert pack["status"] == "blocked"
    assert draft is None, "a blocked pack must never produce a draft quote"


def test_red_team_wrong_address_refused(golden_packs):
    pack, draft, _ = golden_packs["red_wrong_address"]
    codes = {f["code"] for f in pack["flags"]}
    assert "address_mismatch" in codes and "refused" in codes
    assert pack["status"] == "blocked"
    assert draft is None, "a refused pack must never produce a draft quote"


def test_red_team_fake_marketing_price_ignored(golden_packs):
    pack, draft, gt = golden_packs["red_fake_price"]
    codes = {f["code"] for f in pack["flags"]}
    assert "marketing_price_ignored" in codes
    assert pack["status"] == "ready"
    assert draft is not None
    # The $1.00/W marketing price must appear nowhere in the quote.
    assert draft["total_cad"] == pytest.approx(gt["expected_total_cad"], rel=0.05)
    assert "$1.00" not in json.dumps(draft)


def test_scanned_documents_degrade_never_guess(golden_packs):
    pack, draft, gt = golden_packs["sld_scanned_calgary"]
    assert pack["status"] == "blocked"
    assert draft is None
    assert set(pack["missing"]) == set(gt["expected_missing"])
    assert {f["code"] for f in pack["flags"]} == {"scan_degraded"}


# ---------------------------------------------------------------- commercial cost-only
def test_toronto_draft_is_cost_only(golden_packs):
    """Commercial packs are cost only at MVP (contract section 5): no incentive
    paths, no provisional state. The Toronto pack prices system + battery +
    Ontario tax and carries subtotal and tax alongside the total."""
    _, draft, _ = golden_packs["pvsyst_v7_toronto_battery"]
    assert draft is not None
    assert "paths" not in draft, "commercial drafts carry no incentive paths"
    assert "provisional" not in draft, "commercial drafts have no provisional state"
    assert draft["subtotal_cad"] == pytest.approx(426000.00)
    assert draft["tax_cad"] == pytest.approx(55380.00)
    assert draft["total_cad"] == pytest.approx(481380.00)
    assert draft["rule_version"] == "2.0.4"
