import csv
from datetime import date

from app.engine.rules import RuleBook
from backtest.run import SYNTHETIC, check, gate, load, main

BOOK, DAY = RuleBook.from_files(), date(2027, 1, 5)


def test_sample_data_is_labelled_synthetic():
    assert {r["kind"] for r in load(SYNTHETIC)} == {"synthetic"}


def test_gate_fails_the_build_below_80_percent():
    rows = [r for r in load(SYNTHETIC) if check(r, BOOK, DAY).inside][:10]
    assert gate(rows, BOOK, DAY, False)[0] and len(rows) == 10
    bad = [r | {"cost_before_tax": "90000"} for r in rows]
    assert gate(bad[:2] + rows[2:], BOOK, DAY, False)[0]            # exactly 80%
    assert not gate(bad[:3] + rows[3:], BOOK, DAY, False)[0]        # 70%
    assert not gate([], BOOK, DAY, False)[0]


def test_release_gate_needs_twenty_real_proposals(tmp_path):
    rows = load(SYNTHETIC)
    assert "real proposals only" in gate(rows, BOOK, DAY, True)[2]
    real = [r | {"kind": "real"} for r in rows]
    assert "needs 20" in gate(real[:19], BOOK, DAY, True)[2]
    path = tmp_path / "p.csv"
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(real[:19])
    assert main(["--release", str(path)]) == 1
