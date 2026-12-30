"""PVsyst page layouts that the reference oracle can't read yet (design section 5.4 #2).

Published PVsyst reports print the PV module and Inverter blocks side by side. The oracle needs each
heading alone on its own line. The expected-failure test is strict: once the oracle reads this layout
the suite goes red until the marker is removed, so the gap can't be forgotten or silently closed.
"""
import json
from pathlib import Path

import pytest
from conftest import RATE_CARD
from reference_extraction import process_pack

PACK = Path(__file__).parent / "golden_layouts" / "pvsyst_two_column_calgary"


@pytest.fixture(scope="module")
def two_column():
    truth = json.loads((PACK / "ground_truth.json").read_text())
    return (*process_pack(PACK, truth["job_address"], rate_card=RATE_CARD), truth)


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="oracle 0.2.0 can't read side-by-side PV module / Inverter blocks (design 5.4 #2)")
def test_two_column_report_is_read_exactly(two_column):
    pack, draft, truth = two_column
    got = {k: v["value"] for k, v in pack["fields"].items()}
    assert got == truth["expected_fields"]
    assert pack["status"] == truth["expected_status"]
    assert draft["total_cad"] == truth["expected_total_cad"]


def test_unread_layout_never_gives_a_wrong_value_or_a_quote(two_column):
    """Until it can be read, every value found must be right, the rest must be missing, and no quote made."""
    pack, draft, truth = two_column
    wrong = {k: v["value"] for k, v in pack["fields"].items() if v["value"] != truth["expected_fields"].get(k)}
    assert not wrong
    if pack["missing"]:
        assert pack["status"] == "blocked"
        assert draft is None
