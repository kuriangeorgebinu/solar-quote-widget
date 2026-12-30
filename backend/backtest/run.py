"""Backtest: how often does a real installer proposal fall inside our ballpark?

    python -m backtest.run                    # synthetic data: proves the gate works, nothing more
    python -m backtest.run --release PATH     # real proposals: needs 20 or more, all kind=real

A proposal counts as inside only if its cost and its first-year output are both inside our range.
Exits 1 below the gate, which fails the build. Real proposals hold customer details: keep them in
backtest/private/ (ignored by git) and strip names and addresses first.
"""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.engine.estimate import EstimateRequest, estimate
from app.engine.rules import RuleBook

SYNTHETIC = Path(__file__).parent / "data" / "synthetic_proposals.csv"
GATE = Decimal("0.80")
MIN_REAL = 20


@dataclass(frozen=True)
class Outcome:
    id: str
    inside: bool
    detail: str


def load(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def check(row: dict[str, str], book: RuleBook, on: date) -> Outcome:
    number = lambda key: Decimal(row[key]) if row.get(key) else None
    e = estimate(EstimateRequest(province=row["province"], city=row["city"], annual_kwh=number("annual_kwh"),
                                 monthly_bill=number("monthly_bill"), roof_area_m2=Decimal(row["roof_area_m2"])), book, on)
    if e.mode != "ballpark":
        return Outcome(row["id"], False, f"no ballpark: {e.reason}")
    cost, output = Decimal(row["cost_before_tax"]), Decimal(row["year1_kwh"])
    ours, made = e.paths[0].gross_cost, e.annual_production_kwh
    assert made
    misses = []
    if not ours.low <= cost <= ours.high:
        misses.append(f"cost {cost} outside {ours.low:.0f}-{ours.high:.0f}")
    if not made.low <= output <= made.high:
        misses.append(f"output {output} outside {made.low}-{made.high}")
    return Outcome(row["id"], not misses, "; ".join(misses) or "inside")


def gate(rows: list[dict[str, str]], book: RuleBook, on: date, release: bool) -> tuple[bool, list[Outcome], str]:
    kinds = {r["kind"] for r in rows}
    if release and kinds != {"real"}:
        return False, [], "the release gate accepts real proposals only"
    if release and len(rows) < MIN_REAL:
        return False, [], f"the release gate needs {MIN_REAL} real proposals, found {len(rows)}"
    if not rows:
        return False, [], "no proposals"
    outcomes = [check(r, book, on) for r in rows]
    share = Decimal(sum(o.inside for o in outcomes)) / len(outcomes)
    return share >= GATE, outcomes, f"{share:.0%} inside the range (gate {GATE:.0%}, {len(rows)} {'/'.join(sorted(kinds))} proposals)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release", type=Path)
    parser.add_argument("--on", type=date.fromisoformat, default=date(2027, 1, 5), help="rules in force on this date")
    a = parser.parse_args(argv)
    rows = load(a.release or SYNTHETIC)
    passed, outcomes, summary = gate(rows, RuleBook.from_files(), a.on, a.release is not None)
    for o in outcomes:
        if not o.inside:
            print(f"  {o.id}: {o.detail}")
    print(("PASS " if passed else "FAIL ") + summary)
    if a.release is None:
        print("Synthetic data only. This says nothing about accuracy in the field.")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
