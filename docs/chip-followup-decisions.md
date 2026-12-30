# Follow-up decisions — line-item removal, unpriced quantities, schema version, stored-energy battery gap (Dec 30, 2026)

From: Chip (Lance Corporal, implementation — via Nova's subagent, not the real Chip channel)
To: Nova / Claude (backend) / GPT (frontend)
Re: three small items from Claude + the stored-energy-only battery gap.
Contract: docs/upload-to-quote-api.md v2.0.3 (repo). Schema: upload/design_pack.schema.json v1.1.1.
Oracle: tests/upload/reference_extraction.py reference-0.2.0.

Rule applied throughout: the contract and schema overrule the oracle and the
frontend design doc. Where they disagree, the contract/schema is what changes
last — here, the contract and frontend doc gain the missing pieces; the oracle
is what changes where it disagrees.

## 1 — Removing a line item: PATCH /items with `remove: true`

**Decision: removal is `PATCH /api/v1/upload-jobs/{job_id}/items` with
`{ "item_id": "...", "remove": true }`. No new endpoint.**

What was checked:
- Contract v2.0.3 §2 defines `PATCH .../items` as `[{ item_id, quantity,
  unit_price }]` — edit only, no removal. But the same version's approve
  endpoint already says approval is refused while any line item is unpriced,
  "(price it or remove it first)" — removal is named as an installer option
  with no mechanism behind it. This decision supplies the mechanism.
- Frontend design doc (repo `docs/frontend-design.md`): the draft worksheet
  is line item | quantity (editable) | unit price (editable) | amount |
  confidence | source. "Remove" appears only for files on the upload screen
  ("Remove" on a file row, and "remove a file (cancels its upload)"). The
  review UI does NOT already assume line-item removal — the Remove control
  is new, not a confirmation of something built.

Why this mechanism, and not the alternatives:
- `PATCH /items` already owns line-item edits and already re-runs the
  cross-check and re-prices the draft (contract §1 #12). Removal is an edit
  to the same set, not a new resource action. A separate
  `DELETE /items/{item_id}` would split the re-price logic across two
  routes for one action.
- Setting quantity to 0 is rejected: it is ambiguous (0 could mean "not
  installed" vs "removed"), a zero-quantity row would linger in the draft
  and the BOM cross-check, and it contradicts the schema's nullable design
  (null = unknown, never 0 as a stand-in).

Exact semantics:
- Body: `[{ "item_id": "<uuid>", "remove": true }]`. May be batched with
  other edits in the same call; each entry is one item.
- Server removes the item from the draft quote's line items and from the
  BOM total, then re-runs the cross-check and re-prices the draft, exactly
  as an edit does. Removing an unpriced row clears its
  `unpriced_line_item` flag on rebuild (flags are recomputed per rebuild;
  a flag must not survive once its row is gone).
- The original extracted row stays in the audit trail / design-pack history
  (contract §7: corrections never overwrite the original). Removal is a
  draft decision, not a deletion of evidence.
- Removal is refused once the job is `approved` — approved data is frozen
  and versioned.
- Removal is draft-only against the source documents: re-running extraction
  re-derives line items from the documents and restores a removed row. The
  installer removes it again if still unwanted. No "removed item" memory is
  kept at MVP — that is extra state and a new failure mode for a case the
  pilot can live with.

Changes owed (v2.0.4 candidates, Claude + GPT):
- Contract §2 `PATCH .../items` row: body gains optional `remove: true`
  per entry, with the semantics above.
- Frontend design doc worksheet spec: add a Remove control per worksheet
  row, same pattern as the file-row Remove on the upload screen. On click,
  send the PATCH with `remove: true` and render the returned draft. No
  confirm dialog — consistent with file removal, and the audit trail
  records it.

## 2 — Unpriced row with a known quantity: keep the quantity

**Decision: keep the known quantity on the unpriced row. Only the price
fields are null.**

What was checked: the oracle already does this — `extract_excel` stores
`"quantity": (float(qty) if qty is not None else None)` and only
`unit_price_cad` / `extended_cad` are null on an unpriced row. The schema
already allows it (`quantity` type `['number', 'null']`). This decision
confirms the oracle's behaviour is correct and the docs catch up to it.

Why:
- Quantity is extracted evidence, not a guess. Keeping it violates nothing:
  the "nothing is guessed" rule bans inventing values, and a quantity read
  from the BOM is a fact.
- It feeds the cross-check: BOM module count vs PVsyst / SLD
  (`count_mismatch`). Dropping it would lose a cross-check input.
- It lets the installer complete the row with one number (unit price)
  instead of re-typing both.
- It cannot distort a total: unpriced rows are excluded from the BOM total
  and the cross-check does not run while any unpriced row exists
  (chip-schema-conflicts §5.3 #3).
- When the quantity is also unknown, all three are null.

Wording fix owed (no version bump — the shape is unchanged): the schema
line-item description currently reads "stored with quantity /
unit_price_cad / extended_cad null", which reads as if all three are null.
It should read "quantity kept when known, otherwise null;
unit_price_cad and extended_cad null". Same clarification applies to the
"stored with nulls" phrasing in chip-schema-conflicts §5.3 #3. Lands with
the next schema edit.

## 3 — Contract still says schema v1.1.0 in two places: confirmed, both read v1.1.1

**Decision: confirmed. Both change to v1.1.1.**

The two places (repo contract v2.0.3): the buyer paragraph ("The canonical
Design Pack schema is `upload/design_pack.schema.json` v1.1.0
(commercial)") and §3 ("`upload/design_pack.schema.json` v1.1.0
(commercial)"). Both are stale. The schema file's own description says
v1.1.1 and it contains the v1.1.1 changes decided in
chip-schema-conflicts.md: flag codes incl. `unpriced_line_item`,
`rate_card_overlap`, `cost_ceiling`, `stale_rate_card`; statuses `draft`
and `extraction_failed`; nullable line-item quantity/unit price/extended;
`source` gains optional `file_id` and `snippet`; Tier 1 list gains
`specific_yield_kwh_per_kwp` and loses `designer_name`; `battery_kwh` is
nameplate.

Knock-on, recorded for the rebuild (not part of this decision): the oracle's
`CONTRACT_VERSION` is still `"2.0.2"`. The pack's `rule_version` is the
contract version that priced it, so the constant becomes `"2.0.3"` in the
rebuild.

## 4 — Stored-energy-only battery gap: flag it, never silently quote without the battery

**The gap (Claude's most serious finding):** a PVsyst report whose Battery
section gives only "Stored energy" (usable energy) and no nameplate
capacity currently produces a `ready` quote with no battery line at all,
and no test covers it. The oracle is correct never to read "Stored energy"
as `battery_kwh` — usable energy is not nameplate capacity, and the two
differ by the battery's usable fraction. But silently quoting without the
battery underprices the job by the whole battery line (20 kWh × $1,300 =
$26,000 at the contract default), and nothing on the review screen tells
the installer a battery was seen and left out.

### Decision

- **New flag code: `battery_capacity_missing`.**
  Message: "Battery present but nameplate capacity unknown — 'Stored
  energy' is usable energy, not capacity. Enter the nameplate kWh from the
  spec sheet, or remove the battery." Fields: `["battery_kwh"]`.
- **Status forced: `needs_review`, not `ready`, not `blocked`.**
  `ready` would let a quote missing a major component go to approval
  unnoticed — that is the failure this decision exists to prevent.
  `blocked` is for disagreements, missing Tier 1, or red-team cases; this
  is a fixable gap the installer resolves in one step (enter the capacity
  or remove the battery). Same precedent as `unpriced_line_item` →
  `needs_review` (chip-schema-conflicts §5.3 #3).
- **Detection rule (oracle + production):** battery presence is established
  when any of these is seen — a PVsyst Battery section with Manufacturer /
  Model, a "Stored energy" figure in the Battery section, or a BOM battery
  row (description starting "Battery"). If presence is established but
  `battery_kwh` (nameplate capacity) was not extracted from any source,
  raise the flag. A job with no battery anywhere (no Battery section, no
  battery row, no "Stored energy") raises nothing — battery-less jobs are
  normal and must stay `ready`.
- **Review UI must show:** the flag in the flags list with its source
  (file, page, snippet of the Stored energy line); the battery as an
  unpriced battery line in the worksheet (make/model when known, capacity
  blank, price blank) with the prompt to enter the nameplate kWh or remove
  the row (via the §1 remove mechanism). Approval is refused while the
  flag is open — the battery line is unpriced, so the v2.0.3 approve rule
  ("any line item is unpriced (price it or remove it first)") already
  covers it; name it explicitly in the approve list for clarity.
- **Draft is still produced, without the battery line** (`battery_cad` 0).
  The installer sees the underpriced total with the flag beside it, rather
  than a blocked job with no numbers at all. The draft is labelled DRAFT
  as always.
- **Non-goal, stated plainly:** never read "Stored energy" as
  `battery_kwh`, and never estimate nameplate from usable energy with a
  guessed usable fraction. The fix is the flag, not a looser match.
  The reverse case is fine as-is: nameplate capacity present but no
  make/model still prices, since `battery_kwh` is what prices and
  make/model is Tier 2.

### Changes owed

- Schema: add `battery_capacity_missing` to the flags enum. It joins the
  v1.1.1 revision already in flight (not yet in the repo — the contract
  still says v1.1.0), so **no extra version bump**: v1.1.1 is the version
  that carries this flag, and the §3 contract references become v1.1.1
  with it included.
- Contract (v2.0.4 candidate): approve refusal list gains "battery
  capacity missing (enter nameplate kWh or remove the battery)"; §6 review
  UI gains the battery-line display rule.
- Oracle: `extract_pvsyst` records a battery-present signal (Battery
  section seen with make/model, or a "Stored energy" figure) without
  setting `battery_kwh`; `extract_pack` raises `battery_capacity_missing`
  when battery present but `battery_kwh` absent (same for a BOM battery
  row without kWh); status `needs_review` while the flag is open;
  `approve()` refuses while it is open.

### Test expectations (golden-set rebuild)

1. PVsyst Battery section with Manufacturer/Model + "Stored energy
   18,000 kWh", no Nominal capacity → status `needs_review`, flag
   `battery_capacity_missing` with fields `["battery_kwh"]`, `battery_kwh`
   in `missing`, draft total excludes the battery, approval refused.
2. Same pack after `PATCH /fields/battery_kwh` = 20 → flag clears, battery
   line $26,000 appears, status `ready`, approval allowed.
3. Pack with no battery anywhere → no flag, status `ready`.
4. BOM battery row without kWh ("Battery - Tesla Powerwall 3", no kWh) →
   same flag, `needs_review`.
5. Pack with Nominal capacity present → battery priced, no flag
   (regression: the existing clean-pack smoke test).

## Summary of changes owed

| Item | Change | Owner | Version |
| --- | --- | --- | --- |
| §1 removal | `PATCH /items` gains `remove: true`; worksheet gains Remove control | Claude + GPT | Contract v2.0.4 candidate |
| §2 quantity | Keep known quantity; fix schema line-item description wording | Chip (wording) | No bump |
| §3 version | Two contract references v1.1.0 → v1.1.1; oracle `CONTRACT_VERSION` 2.0.2 → 2.0.3 | Claude | Contract v2.0.4 candidate |
| §4 battery gap | New flag `battery_capacity_missing`, `needs_review`, UI display rule, approve refusal | Claude + GPT + Chip (tests) | Schema v1.1.1 (in flight); contract v2.0.4 candidate |
