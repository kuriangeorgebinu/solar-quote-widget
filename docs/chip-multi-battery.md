# Multi-battery pricing — sum quantity × kWh across battery rows (Dec 30, 2026)

From: Chip (Lance Corporal, implementation — via Nova's subagent, not the real Chip channel)
To: Nova / Claude (backend) / GPT (frontend)
Re: Claude's open point — several batteries in a parts list are priced as one,
with no warning.
Contract: docs/upload-to-quote-api.md v2.0.5 (repo, per Nova's handoff).
Schema: upload/design_pack.schema.json v1.1.2.
Oracle: tests/upload/reference_extraction.py reference-0.2.1, CONTRACT_VERSION 2.0.5.

## Version state, as found (read first, decide second)

The LOCAL working copy I read is behind the repo: local contract is v2.0.1
(not v2.0.5), local oracle is reference-0.2.0 with CONTRACT_VERSION "2.0.2"
(not 0.2.1 / 2.0.5), and the local schema v1.1.1 does NOT yet list
`battery_capacity_missing` in its flags enum or `source` on flag items —
both exist in the repo per Nova's handoff (main e941e16). The working copy
is also not a git repo, so I could not check branch state myself. These
decisions are written against the local files I read plus the repo state as
reported in the handoff. Claude must reconcile against main (e941e16)
before applying them, or they land on the wrong base.

Rule applied throughout: the contract and schema overrule the oracle and
the frontend design doc. Where they disagree, the contract/schema is what
changes last — here, the contract gains the summation rule and the oracle
is what changes where it disagrees.

## The gap (Claude's finding, verified against the local oracle)

Contract §5 already states the rule: "A job with two 10 kWh batteries is
still 20 kWh × 1,300, not 2 × 1,300." The oracle violates it in both
shapes of the bug:

- One BOM row with quantity 2, "Battery - Tesla Powerwall 3 20 kWh":
  `extract_excel` matches `Battery - (.+?) (\d+) kWh`, sets
  `battery_kwh = 20`, and never looks at the row's quantity. The quote
  prices 20 kWh ($26,000) for a 40 kWh job ($52,000) — $26,000 short
  before tax, status `ready`.
- Two separate BOM rows, 10 kWh each: the same loop overwrites
  `battery_kwh` per row, so only the last row counts. The quote prices
  10 kWh ($13,000) for a 20 kWh job ($26,000) — $13,000 short before
  tax, status `ready`, no warning anywhere.

Both are silent underpricing on a `ready` pack. That is the failure this
decision exists to prevent.

## 1 — Pricing rule: battery_kwh is the SUM of quantity × kWh across battery rows

**Decision: sum. `battery_kwh` = Σ over every battery row of
(quantity × kWh per unit). A battery row contributes only when both its
quantity and its per-unit kWh are known; a row missing either one raises
`battery_capacity_missing` and forces `needs_review`.**

### Exact rules (oracle + production)

1. **A battery row is a BOM line item whose description starts with
   "Battery"** — the detection rule already used by the oracle and the
   contract. Unchanged.
2. **Per-unit kWh comes from the row description** (`Battery - <make/model>
   <kWh> kWh`), read with the decimal-aware pattern decided in
   chip-battery-followups §1 (`([\d,]+(?:\.\d+)?)\s*kWh`). Store int
   when whole, float when fractional.
3. **Quantity comes from the row's quantity field** (kept when known,
   null otherwise — chip-followup-decisions §2). The contribution of one
   row is `quantity × kWh per unit`.
4. **When BOM battery rows exist, `battery_kwh` is their sum.** One row
   with quantity 2 at 10 kWh each = 20 kWh. Two rows at 10 kWh each =
   20 kWh. A 10 kWh row plus a 13.5 kWh row = 23.5 kWh.
5. **When no BOM battery rows exist, `battery_kwh` is the PVsyst bank
   nameplate** (the Battery block's "Nominal capacity"), as today. The
   PVsyst figure is the whole bank's total, not a per-unit figure — it
   is never multiplied by anything.
6. **When both sources exist, they must agree.** The PVsyst bank
   nameplate and the BOM sum are two readings of the same battery bank.
   They agree when |PVsyst − Σ BOM| ≤ 0.01 kWh (float-rounding
   tolerance only — nameplate figures are exact). A larger disagreement
   raises `count_mismatch` with fields `["battery_kwh"]` and the pack
   is `blocked`, exactly as a module-count disagreement blocks. The
   priced figure while blocked is the PVsyst bank total (the design
   authority); no draft is produced for a blocked pack in any case.
7. **PVsyst nameplate is a single bank figure.** Multiple Battery
   sections printing the same capacity agree (first value wins — the
   same battery described twice across pages). Different capacities in
   different sections are a disagreement → `count_mismatch`, blocked.
   Battery sections are never summed: summing them would double-count
   one bank described twice.
8. **A battery row missing its quantity raises `battery_capacity_missing`.**
   Claude's suggestion, adopted. The row's kWh per unit is known but
   the total is not: 1 × 20 kWh and 2 × 20 kWh differ by $26,000, and
   nothing is guessed — a missing quantity is not 1. Flag message:
   "Battery row '<description>' has a per-unit capacity but no
   quantity — total battery capacity unknown. Enter the quantity or
   remove the row." Fields: `["battery_kwh"]`. Status `needs_review`;
   approval refused while the flag is open (the flag already forces
   `needs_review` and the approve rule refuses while it is open, per
   chip-followup-decisions §4).
9. **A battery row missing its kWh raises the same flag**, as already
   decided (chip-followup-decisions §4): presence established, no
   nameplate → `battery_capacity_missing`, `needs_review`.
10. **The BOM cross-check (`price_mismatch`) is unchanged in logic.**
    The BOM extended total is still compared with the comparable
    subtotal (system + flats, plus battery only when the BOM carries a
    battery row); `battery_cad` in that subtotal is now the summed
    figure, so the cross-check compares against the correct total. When
    any row is unpriced the cross-check still does not run.
11. **Merge handling (oracle + production): `battery_kwh` is derived,
    not first-wins.** The current `_merge` (first value wins, later
    disagreement flags) is wrong for batteries: BOM rows are additive
    contributions, not competing readings of one value. The extractor
    must collect every battery row's (quantity, kWh, source) and the
    PVsyst bank figure separately, then apply rules 4–6. A make/model
    disagreement between PVsyst and the BOM keeps the existing merge
    behaviour (`count_mismatch`, blocked) — no change there.

### Edge cases, stated

- A battery row with quantity 0: treated as missing quantity — 0 is
  ambiguous (not installed vs removed) and is never a stand-in for a
  known count, same as the line-item removal decision. Flag
  `battery_capacity_missing`.
- A battery row whose description carries no kWh figure at all (e.g.
  "Battery - Tesla Powerwall 3", no kWh): rule 9 — flag, `needs_review`.
- PVsyst bank figure present, BOM battery rows present but all missing
  kWh: the PVsyst figure prices the battery; the BOM rows carry no
  conflicting total, so no disagreement flag. The rows still need
  prices (or removal) under the unpriced-line-item rule if they are
  unpriced.
- Three or more battery rows: the sum covers them; no special case.

## 2 — The remove-one-of-two-rows rule CHANGES

**This decision supersedes chip-battery-followups §3 test expectation 2
and the line GPT added to frontend-design.md §11.1.** Both said removing
one of two battery rows leaves the price unchanged. That was written
when the oracle priced batteries as one. With summation it is wrong:
removing a battery removes its contribution from the total.

### New exact semantics (PATCH /items, `{ item_id, remove: true }`)

- **Removing a battery row subtracts that row's contribution
  (quantity × kWh) from `battery_kwh`**, then re-runs the cross-check
  and re-prices the draft, exactly as any other line-item edit does.
- **If no battery rows remain after the removal, the decision is "no
  battery": `battery_kwh` and `battery_make_model` are cleared entirely
  — including any PVsyst bank figure.** The human's removal decision
  is authoritative over both sources (the same reasoning as
  chip-battery-followups §3: after clearing, both sources agree — no
  battery — so the cross-check stays clean). `battery_capacity_missing`
  clears if open. Status is recomputed. The Toronto expectation is
  UNCHANGED: remove the battery row → `battery_cad` 0, total $452,000
  (system $400,000 + ON 13%), status `ready`, approval allowed.
- **If battery rows remain, the new total is the sum of the remaining
  rows.** A PVsyst bank figure (if present) must agree with the new
  total (tolerance 0.01 kWh) or `count_mismatch` is raised and the pack
  is `blocked` until the installer corrects `battery_kwh` via
  `PATCH /fields/battery_kwh` — a human field correction is
  authoritative and clears the battery disagreement — or re-runs
  extraction to restore the row. Removing one of two 10 kWh rows from a
  BOM-only pack: `battery_kwh` 20 → 10, battery line $26,000 →
  $13,000, total drops by $13,000 + tax.
- **Audit trail:** the removal is recorded as a correction event with
  installer identity (contract §7). The entry records the removed row,
  the subtracted contribution, the old and new `battery_kwh`, and the
  cleared values with their sources, e.g. "battery_kwh 20 kWh → 10 kWh
  after removing 'Battery - Tesla Powerwall 3 10 kWh × 1' by
  A. Installer; original retained in design-pack history". The original
  extracted values stay in the design-pack history.
- **Refused once approved** (unchanged) and **re-extraction restores
  the battery** (unchanged — draft-only removal, no "removed item"
  memory at MVP).
- **The flag fix path is unchanged:** entering `battery_kwh` via
  `PATCH /fields/battery_kwh` prices the battery and keeps the row;
  removing the row is the alternative way to close the flag — now with
  the total following the removal.

### Changes owed for this section

- Contract (v2.0.6 candidate): §5 gains the summation rule; the
  `PATCH .../items` remove semantics gain the battery rule above; §6
  review UI gains the line "removing a battery row removes that row's
  contribution from the battery total".
- Frontend design doc (GPT owns): the §11.1 line is superseded — it
  must now read: removing a battery row subtracts that row's
  contribution (quantity × kWh) from the battery total; removing the
  last battery row removes the battery from the price entirely. The
  "price is unchanged" wording is deleted.
- Oracle: the items-edit path in the test harness mirrors the rule so
  the conformance tests can assert it. There is no API code to test
  while coding is paused — the test is written against the oracle's
  edit path, same as the remove mechanism.

## 3 — battery_make_model stays single-value; add a `batteries` array for mixed models

**Decision: `battery_make_model` stays a single valued field (display
only — it never prices anything). When the pack has more than one
distinct battery make/model, add a Tier 2 `batteries` array.**

### Exact shape

- `battery_make_model`: the PVsyst Battery block's make/model when
  present, else the first BOM battery row's make/model. Tier 2, shown
  on the quote, never blocking. Unchanged from today.
- New Tier 2 field `batteries`: an array of
  `{ make_model, kwh_each, quantity, source }`, present only when the
  pack has more than one distinct battery make/model — mirroring the
  existing `inverters` precedent ("Array of {make_model, kw_ac,
  quantity} when the plan set has more than one inverter model").
  Single-model packs omit it; `battery_make_model` suffices there.
- The draft quote shows the total battery kWh and total battery line.
  When models differ, the quote notes "mixed battery models — see
  worksheet" and the worksheet rows carry each row's own make/model —
  the per-row record is authoritative.
- A make/model disagreement between the PVsyst block and the BOM rows
  keeps the existing merge behaviour (`count_mismatch`, blocked). A
  quote must not name a battery the design documents disagree on.

### Changes owed

- Schema: add the optional `batteries` array to `fields`. Backward
  compatible (optional, additive) → **schema v1.1.2 → v1.1.3**.
  v1.1.2 is published, so no silent extension — patch bump, same
  immutability rule as v1.1.2.
- Contract §3 + buyer references move to v1.1.3 — contract v2.0.6
  candidate, folded in with the §5 and remove-semantics changes.

## 4 — Test expectations (golden-set rebuild + harness)

New packs are built by the generator; all totals are contract §5
(per_w_cad 2.00, battery 1300, provincial tax, cost only):

1. **One row, quantity 2, 10 kWh each** (BOM-only pack, Alberta):
   `battery_kwh` 20, battery line $26,000, no flag, status `ready`.
   This is the contract §5 example, now enforced — the old oracle
   would have priced $13,000.
2. **Two separate rows, 10 kWh each, quantity 1** (BOM-only, Alberta):
   `battery_kwh` 20, battery line $26,000, no flag, `ready`.
3. **Regression for the old behaviour:** pack 2's draft total is
   $26,000 of battery, not $13,000 — assert the summed figure
   explicitly so a future last-row-wins regression fails the suite.
4. **Row quantity missing (null), kWh present** ("Battery - Tesla
   Powerwall 3 20 kWh", quantity blank): flag
   `battery_capacity_missing` with fields `["battery_kwh"]`, status
   `needs_review`, approval refused. The draft is still produced
   without the battery line.
5. **Row kWh missing, quantity present:** same flag, `needs_review`
   (already-decided case — regression).
6. **PVsyst 20 kWh bank + BOM two 10 kWh rows agree:** `battery_kwh`
   20, battery line $26,000, no flag, `ready`.
7. **PVsyst 20 kWh bank + BOM rows summing to 25 kWh (10 + 15):**
   `count_mismatch` on `battery_kwh`, status `blocked`, no draft.
8. **PVsyst only, 13.5 kWh:** `battery_kwh` 13.5, battery line
   $17,550, no flag (decimal decision — regression).
9. **Remove one of two 10 kWh rows (BOM-only pack):** `battery_kwh`
   20 → 10, battery line $26,000 → $13,000, total drops by $13,000 +
   tax; status `ready`. **Supersedes** chip-battery-followups §3
   test expectation 2 ("battery_kwh unchanged, price unchanged").
10. **Remove one of two 10 kWh rows when PVsyst says 20 kWh bank:**
    new BOM sum 10 kWh disagrees with PVsyst 20 kWh →
    `count_mismatch`, status `blocked`. Then `PATCH
    /fields/battery_kwh` = 10 (human correction, authoritative) →
    flag clears, status `ready`, battery line $13,000. Re-extraction
    restores the row as the alternative path.
11. **Remove the last battery row (Toronto pack):** `battery_kwh`
    cleared, `battery_cad` 0, total $452,000 (system $400,000 + ON
    13%), status `ready`, no `battery_capacity_missing`, approval
    allowed. (Unchanged from chip-battery-followups §3 expectation 1.)
12. **Two distinct battery models in one pack:** `batteries` array
    has two entries (`{make_model, kwh_each, quantity, source}` each);
    `battery_make_model` carries the PVsyst block's (or first row's)
    model. Single-model pack: no `batteries` key.
13. **Toronto pack unchanged:** one battery row, quantity 1, 20 kWh →
    `battery_kwh` 20, battery line $26,000, total $481,380.
    Regression — the summation change must not move any existing
    golden total.
14. **Every golden pack validates against schema v1.1.3 unchanged**
    (the `batteries` array is optional; existing packs carry no key).

## Summary of changes owed

| Item | Change | Owner | Version |
| --- | --- | --- | --- |
| §1 summation | `battery_kwh` = Σ (quantity × kWh) across BOM battery rows; PVsyst bank figure when no BOM rows; agreement check ≤ 0.01 kWh or `count_mismatch` → blocked; missing quantity or kWh on a row → `battery_capacity_missing`, `needs_review` | Claude (production) + Chip (oracle/tests) | Contract v2.0.6 candidate; oracle reference-0.2.2 candidate |
| §2 removal | Removing a battery row subtracts its contribution; last row clears the battery entirely (Toronto $452,000 unchanged); rows remaining + PVsyst disagreement → `count_mismatch`, blocked until `PATCH /fields` correction or re-extraction | Claude (contract) + GPT (one doc line, supersedes §11.1) | Contract v2.0.6 candidate |
| §3 models | `battery_make_model` stays single-value; new Tier 2 `batteries` array `{make_model, kwh_each, quantity, source}` only when >1 distinct model | Claude (schema + contract refs) | Schema **v1.1.3**; contract v2.0.6 candidate |
| §4 tests | 14 expectations above; new multi-battery golden packs in the generator | Chip (oracle/tests) | — |
| Version hygiene | Local working copy is behind the repo (contract v2.0.1, oracle 0.2.0, schema v1.1.1 as found). Apply against repo main (e941e16: contract v2.0.5, schema v1.1.2, oracle 0.2.1), not the local copy. | Claude | — |
