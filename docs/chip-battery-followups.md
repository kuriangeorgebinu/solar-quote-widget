# Battery follow-ups — decimal capacities, flag sources, battery-row removal (Dec 30, 2026)

From: Chip (Lance Corporal, implementation — via Nova's subagent, not the real Chip channel)
To: Nova / Claude (backend) / GPT (frontend)
Re: three open points from Claude, to settle before the design gate lifts.
Contract: docs/upload-to-quote-api.md v2.0.4 (repo branch, per Nova's handoff).
Schema: upload/design_pack.schema.json v1.1.1.
Oracle: tests/upload/reference_extraction.py reference-0.2.0, CONTRACT_VERSION 2.0.4.

## Version state, as found (read first, decide second)

The LOCAL working copy I read is behind the repo branch: local contract is
v2.0.1 (not v2.0.4), local oracle CONTRACT_VERSION is "2.0.2" (not 2.0.4),
and the local schema v1.1.1 does NOT yet list `battery_capacity_missing` in
its flags enum — the flag exists in the follow-up decisions doc and, per
Nova's handoff, in the repo branch (commit d7fecc6). The working copy is
also not a git repo, so I could not check branch state myself. These
decisions are written against the local files I read plus the repo state as
reported in the handoff. Claude must reconcile: the branch work (v2.0.4,
battery flag, oracle 2.0.4) has to land on main before any of the changes
below are applied, or the versions below will be applied to the wrong base.

Rule applied throughout: the contract and schema overrule the oracle and
the frontend design doc. Where they disagree, the contract/schema is what
changes last.

## 1 — Decimal battery capacities + any Battery section counts as presence

**Decision: YES to both. Read decimals, and treat any Battery section with
content as battery presence.**

### What was checked

Verified against the local oracle's actual patterns (not assumed):

- `Nominal capacity 13.5 kWh` against
  `(?:Nominal capacity|Capacity)\s*:?\s*([\d,]+)\s*kWh` → **no match**.
  The pattern is anchored to the label, so it cannot match the "5 kWh"
  fragment inside "13.5 kWh". Decimals are MISSED, not misread.
- `Battery - Tesla Powerwall 3 13.5 kWh` against
  `Battery - (.+?) (\d+) kWh` → **no match**. The ` (\d+) kWh` tail needs
  a space before the digits; "13.5" has "." before the "5".
- Decimal-aware pattern
  `(?:Nominal capacity|Capacity)\s*:?\s*([\d,]+(?:\.\d+)?)\s*kWh` reads
  "13.5" correctly.

So the current failure mode is a silently missing battery — the job goes
`ready` with no battery line and nothing tells the installer. That is the
failure the `battery_capacity_missing` flag exists to prevent, and it is
why this decision matters: every decimal battery today takes that path.

### Exact rules (oracle + production)

1. **Read decimals.** PVsyst nameplate pattern becomes
   `(?:Nominal capacity|Capacity)\s*:?\s*([\d,]+(?:\.\d+)?)\s*kWh`.
   BOM battery-row pattern becomes
   `Battery - (.+?) ([\d,]+(?:\.\d+)?) kWh`. Same for any other kWh
   figure the oracle reads (annual yield is already integer-only by
   design; leave it).
2. **Store as int when whole, float when fractional.** `battery_kwh` 20
   stays 20 (existing golden packs unchanged); 13.5 stays 13.5. Pricing
   already does `float(f["battery_kwh"])`, so no pricing change is
   needed; `build_draft_quote` rounds to 2 dp as today. 13.5 × 1300 =
   $17,550 exactly.
3. **Presence = any Battery section with at least one non-blank content
   line, OR a "Stored energy" figure in the Battery section, OR a BOM
   battery row (description starting "Battery").** A bare `Battery:`
   header with zero content lines is NOT presence — that is a template
   artifact, not a battery.
4. **Negation guard.** If the Battery section's only content lines match
   `no battery|without battery|not installed|^none$` (case-insensitive),
   presence is NOT established. A designer writing "No battery" means no
   battery; flagging that job `needs_review` would be a false positive.
5. **Section scope stays.** Only the Battery section counts. A "Stored
   energy" line outside a Battery section is ignored for presence (the
   section-scoped read is design §5.2). A "Stored energy" figure inside
   the section establishes presence and supplies the flag snippet.
6. **Capacity present but make/model absent still prices.** Already
   decided (follow-up decisions §4): `battery_kwh` is what prices,
   make/model is Tier 2.
7. **Thousands separators:** `[\d,]+` already handles "1,013.5 kWh"
   (commas stripped by `_num`).

### Edge cases, stated

- Two Battery sections (multi-page report): presence if any one
  qualifies; capacity taken from any.
- Battery section with content but no make/model/capacity/stored-energy
  (e.g. just "Battery: 48 V DC coupled"): presence established, flag
  raised, installer fills in capacity or removes the battery. The
  conservative direction: a battery-shaped thing the extractor cannot
  price must not silently vanish.
- Decimal with two places (13.55 kWh): read as 13.55; 13.55 × 1300 =
  $17,615.00 after the existing 2-dp rounding.

### Test expectations (golden-set rebuild)

1. PVsyst `Nominal capacity 13.5 kWh` → `battery_kwh` 13.5, battery line
   $17,550, no flag.
2. Bare Battery section with one content line ("Battery: 48 V DC
   coupled", no make/model/capacity) → status `needs_review`, flag
   `battery_capacity_missing`.
3. Battery section reading only "No battery installed" → no flag, status
   `ready` (negation-guard regression).
4. BOM row "Battery - Tesla Powerwall 3 13.5 kWh" → `battery_kwh` 13.5.
5. Existing Toronto pack (20 kWh, whole number) unchanged — regression.

### Changes owed

- Oracle: decimal-aware patterns + presence rule + negation guard
  (reference-0.2.1 candidate — the oracle version moves when the
  behaviour moves; Claude owns the production extractor's equivalent).
- Contract: no route/shape change. The detection rule is recorded in
  design §5.1 (extraction pipeline) as the battery-presence rule.

## 2 — Flags must carry their source

**Decision: add an optional `source` to flag items, reusing the existing
`#/$defs/source`. Schema v1.1.1 → v1.1.2.**

### Why this shape

The source shape already exists and is already used by `valued_field`
and `line_items` (file, page, optional file_id, snippet, crop). The
review UI already renders source links from that shape. Adding the same
shape to flags is one shape, one rendering path, no new concept.

Rejected alternatives:

- **Carrying the source in the message string.** Unstructured, cannot
  link to the file, breaks the review UI's source-link rendering, and
  duplicates the snippet in two places that can drift.
- **A separate top-level `flag_sources` map.** A second source of truth
  for the same fact. The flag is the unit the UI renders, so the source
  belongs on the flag.

### Exact shape

In the schema, `flags.items.properties` gains:

```json
"source": { "$ref": "#/$defs/source" }
```

Optional on every flag. `file` and `page` are required when `source` is
present (the `$defs/source` required list already says so); `file_id`,
`snippet` and `crop` stay optional. For a BOM-row flag, `page` is the
sheet/cell (e.g. `"BOM!B12"`) — the source def already allows string
pages.

### Which flags carry it

Any flag raised from a document line carries the source of that line:
`battery_capacity_missing`, `count_mismatch`, `yield_mismatch`,
`address_mismatch`, `price_mismatch`, `unpriced_line_item`,
`scan_degraded`, `marketing_price_ignored`, and `low_confidence` when
document-derived. Config/state flags omit it — there is no document line
to cite: `rate_card_overlap`, `stale_rate_card`, `cost_ceiling`.

For `battery_capacity_missing` specifically, the source is the Battery
section line that established presence, in this preference order: the
"Stored energy" line when present, else the Manufacturer/Model line,
else the first content line of the Battery section. `snippet` is the
quoted line. In production `file_id` is the file row id; the oracle
uses filename only, as it does elsewhere.

### Version bump: YES — v1.1.2, not v1.1.1

v1.1.1 is already pushed to the repo (commit 99f348e, plus d7fecc6 adding
`battery_capacity_missing` to the same version). Published versions are
immutable — the same rule the project applies to rule versions. Adding
an optional property is backward-compatible (every existing pack still
validates), so it is a patch bump: **v1.1.1 → v1.1.2**. Do not silently
extend a published version.

Knock-ons (recorded, not done here):

- Contract §3 + buyer paragraph references move v1.1.1 → v1.1.2 —
  contract v2.0.5 candidate (v2.0.4 is already on a branch; fold in if
  it has not landed on main yet).
- The oracle's schema reference and the conformance tests need no change
  beyond the version string; golden packs re-validate unchanged.
- GPT's frontend design doc §11.2 already requires the flag source
  (file, page, snippet) — this decision supplies the field it renders.
  No frontend doc change needed.

### Test expectations

1. A `battery_capacity_missing` flag carries `source.file`,
   `source.page` and `source.snippet` (the Stored energy line).
2. A `rate_card_overlap` flag carries no `source` key.
3. Every golden pack validates against schema v1.1.2 unchanged.

## 3 — Removing a Battery row also removes the battery from the price

**Decision: YES. Removing the battery row clears `battery_kwh` (and
`battery_make_model`) from the price — but only when the last battery
row goes.**

### Why

The price comes from `fields.battery_kwh`, not from the line item. If
removing the row left the price untouched, the installer would click
Remove, watch nothing change, and either think the UI is broken or —
worse — send a quote that still charges for a battery they removed. The
row is the worksheet's representation of the battery; removing it means
"this job has no battery", and the price must follow the decision.

### Exact semantics

- **Trigger:** `PATCH /items` with `{ item_id, remove: true }` where the
  row's description starts with `"Battery"` — the same detection rule
  the oracle uses for BOM battery rows. Removing any other row never
  touches `fields`.
- **Effect:** the server clears `battery_kwh` and `battery_make_model`
  from the Design Pack fields, clears the `battery_capacity_missing`
  flag if open (no battery → no missing capacity), re-runs the
  cross-check and re-prices the draft (`battery_cad` → 0, subtotal /
  tax / total recomputed). The battery row disappears from the
  worksheet.
- **Last-row rule:** `battery_kwh` is cleared only when no battery row
  remains after the removal. With two battery rows, removing one leaves
  the price untouched — the installer must correct `battery_kwh` via
  `PATCH /fields/battery_kwh` if the total changed. This never silently
  drops a battery that still has a row.
- **Audit trail:** the removal is recorded as a correction event with
  installer identity, same as any field correction (contract §7:
  corrections never overwrite the original). The audit entry records
  the cleared values and their sources, e.g. "battery_kwh 20 kWh from
  pvsyst-report.pdf p.2 cleared by A. Installer; original retained in
  design-pack history". The original extracted values stay in the
  design-pack history.
- **Re-extraction restores the battery.** Draft-only removal, same rule
  as §1 of chip-followup-decisions: removal is a draft decision, not a
  deletion of evidence; no "removed item" memory is kept at MVP.
- **Refused once approved.** Approved data is frozen — same as all
  removals.
- **Interaction with the flag fix path:** entering `battery_kwh` via
  `PATCH /fields/battery_kwh` prices the battery and keeps the row (the
  §4 test-expectation-2 path). Removing the row is the alternative way
  to close the flag.
- **Re-adding:** no add-row endpoint at MVP. A removed battery comes
  back by re-running extraction, or the installer sets `battery_kwh`
  via `PATCH /fields` (which re-creates the battery line).
- **PVsyst-sourced battery:** the clear applies even when `battery_kwh`
  came from the PVsyst report rather than the BOM. The PVsyst battery
  block and the BOM row are two sources for the same battery; after
  clearing, both agree (no battery), so the cross-check stays clean.

### Changes owed

- Contract (v2.0.5 candidate, with the v1.1.2 reference move): the
  `PATCH .../items` remove semantics gain the battery rule; §6 review
  UI gains the line "removing the battery row removes the battery from
  the price".
- Frontend design doc: one line in §11.1 — removing the battery row
  also removes the battery from the price (last-row rule). GPT owns.
- Oracle: `extract_pack` / the items-edit path in the test harness
  mirrors the rule so the conformance tests can assert it. There is no
  API code to test while coding is paused — the test is written against
  the oracle's edit path, same as the remove mechanism.

### Test expectations

1. Toronto pack, remove the battery row → `battery_cad` 0, total
   $452,000 (system $400,000 + ON 13%), status `ready`, no
   `battery_capacity_missing`, approval allowed.
2. Two-battery pack, remove one battery row → `battery_kwh` unchanged,
   price unchanged.
3. Flag-open pack (stored-energy only), remove the battery row → flag
   clears, status `ready`, draft without battery.
4. Approved job: removal refused (already covered by the remove rule —
   regression).

## Summary of changes owed

| Item | Change | Owner | Version |
| --- | --- | --- | --- |
| §1 decimals + presence | Decimal-aware kWh patterns; presence = Battery section with content / Stored energy / BOM battery row; negation guard; int-when-whole storage | Claude (production) + Chip (oracle/tests) | Oracle reference-0.2.1 candidate |
| §2 flag source | Optional `source` on flag items, reusing `#/$defs/source`; document-derived flags carry it, config flags omit it | Claude (schema + contract refs) | Schema **v1.1.2**; contract v2.0.5 candidate |
| §3 battery-row removal | Removing the last battery row clears `battery_kwh` + `battery_make_model`, clears the flag, re-prices; audit entry records cleared values + sources | Claude (contract) + GPT (one doc line) | Contract v2.0.5 candidate |
| Version hygiene | Branch work (v2.0.4, battery flag, oracle 2.0.4) must land on main before the above is applied, or it lands on the wrong base | Claude | — |
