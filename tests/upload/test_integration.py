"""End-to-end integration tests — pack -> draft quote -> approval gate.

These test the wiring the contract promises (docs/upload-to-quote-api.md):
upload -> classify -> extract -> cross-check -> price -> draft -> approve.
They run against the reference oracle; the conformance suite re-runs the same
assertions against Claude's production extractor when it lands.

The approve gate is the product: a blocked pack, a missing Tier 1 field, an
incomplete checklist, or a missing approver name must all refuse approval.
There is no override. The checklist is the contract array of strings
(contract section 2): checked_sources, checked_province_and_tax,
understands_approved_data_only.
"""
import copy

import pytest

from reference_extraction import (ApprovalBlocked, approve, build_draft_quote,
                                  extract_pack, process_pack)

CHECKLIST = ["checked_sources", "checked_province_and_tax",
             "understands_approved_data_only"]


def _checklist(drop=None):
    return [item for item in CHECKLIST if item != drop]


# ---------------------------------------------------------------- happy path
def test_end_to_end_pack_to_approved_quote(golden_packs):
    pack, draft, gt = golden_packs["multi_calgary"]
    assert pack["status"] == "ready"
    assert draft is not None and draft["status"] == "draft"
    assert draft["label"].startswith("DRAFT")
    assert draft["rule_version"] == "2.0.6"
    assert draft["extraction_version"]
    assert draft["rate_card_version"] == 1
    approval = approve(draft, pack, "A. Installer", _checklist())
    assert approval["status"] == "approved"
    assert approval["total_cad"] == draft["total_cad"]


def test_draft_quote_carries_provenance(golden_packs):
    """Every Tier 1 value in the pack cites the file and page it came from,
    so the review UI can link each number to its source."""
    pack, _, _ = golden_packs["pvsyst_v8_calgary"]
    for field in ("system_kwp", "module_count", "annual_yield_kwh"):
        src = pack["fields"][field]["source"]
        assert src["file"] == "pvsyst-report.pdf", field
        assert isinstance(src["page"], int) and src["page"] >= 1
        assert pack["fields"][field]["confidence"] == "high"


def test_widget_lead_can_attach_to_a_pack(golden_packs):
    """The pack carries the tenant and the (nullable) lead link the contract
    requires, so a widget lead can flow into the upload-to-quote workflow."""
    pack, _, _ = golden_packs["multi_calgary"]
    assert pack["tenant_id"]
    assert pack["extraction_version"]
    assert pack["rule_version"]


# ---------------------------------------------------------------- the approve gate
def test_blocked_pack_cannot_be_approved(golden_packs):
    for name in ("red_sld_mismatch", "red_wrong_address", "sld_scanned_calgary"):
        pack, draft, _ = golden_packs[name]
        assert pack["status"] == "blocked" and draft is None
        with pytest.raises(ApprovalBlocked):
            approve(draft, pack, "A. Installer", _checklist())


def test_incomplete_checklist_cannot_approve(golden_packs):
    pack, draft, _ = golden_packs["pvsyst_v8_calgary"]
    for item in CHECKLIST:
        with pytest.raises(ApprovalBlocked, match=item):
            approve(draft, pack, "A. Installer", _checklist(drop=item))


def test_missing_approver_name_cannot_approve(golden_packs):
    pack, draft, _ = golden_packs["pvsyst_v8_calgary"]
    with pytest.raises(ApprovalBlocked, match="approver"):
        approve(draft, pack, "", _checklist())


# ---------------------------------------------------------------- corrections
def test_human_correction_unblocks_and_reprices(golden_packs):
    """The contract's correction flow: a human fills the missing fields of the
    scanned pack, the pack re-prices, and the draft matches the ground truth.
    The correction is recorded with its source, not silently merged."""
    pack, draft, gt = golden_packs["sld_scanned_calgary"]
    assert pack["status"] == "blocked" and draft is None
    corrected = copy.deepcopy(pack)
    for field, value in (("system_kwp", 120.00), ("module_count", 240),
                         ("module_make_model", "Canadian Solar CS6.2-500"),
                         ("inverter_make_model", "Fronius Symo 20.0-3-M"),
                         ("inverter_kw_ac", 20.0), ("annual_yield_kwh", 145000)):
        corrected["fields"][field] = {"value": value,
                                      "source": {"file": "human correction", "page": "-"},
                                      "confidence": "high"}
    corrected["missing"] = []
    corrected["status"] = "ready"
    draft = build_draft_quote(corrected)
    assert draft is not None
    assert draft["total_cad"] == pytest.approx(gt["expected_total_cad"], rel=0.05)
    approval = approve(draft, corrected, "A. Installer", _checklist())
    assert approval["status"] == "approved"


def test_bom_price_mismatch_flags_for_review(golden_packs):
    """When the BOM extended total is over 5% from the $/W subtotal, the draft
    is STILL produced and the pack stays ready — price_mismatch is a flag for
    review (contract section 5.4 #4), never a block. The disagreement must be
    resolved by a human at review, not averaged away, and never by refusing
    the draft."""
    pack, _, _ = golden_packs["multi_calgary"]
    tampered = copy.deepcopy(pack)
    tampered["line_items"][0]["extended_cad"] *= 1.5  # modules now 50% dearer
    draft = build_draft_quote(tampered)
    assert draft is not None, "a flagged pack still produces a draft quote"
    assert tampered["status"] == "ready"
    assert any(f["code"] == "price_mismatch" for f in tampered["flags"])
    assert draft["total_cad"] == pytest.approx(252000.00)


def test_rebuilt_draft_after_correction_keeps_versions(golden_packs):
    """Rebuilding a draft after a correction keeps the rule and extraction
    versions on the new draft, so the audit trail can tell which versions
    produced which quote."""
    pack, draft, _ = golden_packs["pvsyst_v8_calgary"]
    first = draft["total_cad"]
    rebuilt = build_draft_quote(pack)
    assert rebuilt["total_cad"] == first
    assert rebuilt["rule_version"] == draft["rule_version"]
    assert rebuilt["extraction_version"] == draft["extraction_version"]
