"""Shared fixtures for the upload-to-quote harness."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "rules"))

from reference_extraction import process_pack  # noqa: E402

HERE = Path(__file__).parent
GOLDEN = HERE / "golden"
SCHEMA = HERE.parent.parent / "upload" / "design_pack.schema.json"
RATE_CARD = json.loads((GOLDEN / "rate_card.json").read_text())


def _pack_names():
    return sorted(p.name for p in GOLDEN.iterdir() if p.is_dir())


@pytest.fixture(scope="session")
def golden_packs():
    """Every golden pack, processed through the reference pipeline once:
    {name: (design_pack, draft_or_None, ground_truth)}."""
    out = {}
    for name in _pack_names():
        pack_dir = GOLDEN / name
        gt = json.loads((pack_dir / "ground_truth.json").read_text())
        pack, draft = process_pack(pack_dir, gt["job_address"], rate_card=RATE_CARD)
        out[name] = (pack, draft, gt)
    return out


@pytest.fixture(scope="session")
def schema():
    return json.loads(SCHEMA.read_text())
