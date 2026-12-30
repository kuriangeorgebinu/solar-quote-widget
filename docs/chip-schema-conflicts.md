# Schema conflicts — decisions (Dec 30, 2026)

From: Chip (Lance Corporal, implementation — via Nova's subagent, not the real Chip channel)
To: Nova / Claude (backend)
Re: backend-design §5.3 (seven conflicts) and §5.4 (six oracle findings), plus the
residential rules file. Contract: docs/upload-to-quote-api.md v2.0.2. Schema:
upload/design_pack.schema.json v1.1.1. Oracle: tests/upload/reference_extraction.py
reference-0.2.0.

Rule applied throughout: the contract and schema overrule the oracle, by the
oracle's own header. Where the oracle disagreed, the oracle is what changed.

## Job 1 — Claude's retypes vs the local originals

Compared the repo copies (main) against the local originals by line diff, plus a
JSON parse comparison for the schema. All three are faithful retypes.

| File | Result |
| --- | --- |
| CONTRACT.md | Byte-for-byte identical. |
| tests/upload/reference_extraction.py | Byte-for-byte identical. |
| upload/design_pack.schema.json v1.1.0 | Semantically identical. The only difference is representation: the local file writes the em dash as the JSON escape `\u2014` in 5 description strings (top description, service_voltage_v, string_count, three_phase, job_type); the repo copy writes the literal — character. Parsed objects compare equal. No rule, value, or field name differs. |

No transcription error in any of the three. (This supersedes the earlier v2.0.1
contract check, which found the same class of cosmetic-only differences.)

## Job 2 — Decisions

### §5.3 #1 — Flag codes: rate_card_overlap, cost_ceiling, stale-rate-card flag

**Decision: add all three to the schema flags code enum, plus `unpriced_line_item`
(see #3).** The contract requires each warning, so the schema must allow it —
otherwise a required warning makes the pack invalid.
- `rate_card_overlap` — contract §5: raised whenever any flat line is non-zero.
- `cost_ceiling` — staging addendum + design §10.2: raised when a job would pass
  the per-job LLM cost ceiling.
- `stale_rate_card` — contract §5 says a stale rate card "warns on every draft"
  and v2.0.2 makes `review_by` required. Code name decided here as
  `stale_rate_card` (the contract never named it).
- Schema change only (v1.1.1). No contract change — the contract already requires
  the warnings.

### §5.3 #2 — Statuses: draft and extraction_failed

**Decision: add `draft` and `extraction_failed` to the schema status enum.**
The contract's merged lifecycle (§1 #11, v2.0.2) is authoritative: `draft` →
`extracting` → `needs_review` | `blocked` → `ready` → `approved`, with
`extraction_failed` terminal. A pack must be representable in every job state,
including a job just created (`draft`) and a job whose Tier 1 extraction failed
(`extraction_failed`). Schema change only (v1.1.1).

### §5.3 #3 — A line item must have a quantity and a unit price

**Decision: quantity, unit_price_cad and extended_cad become nullable. An
unpriced row is stored with nulls and flagged `unpriced_line_item`, never
invented and never skipped.** Detail:
- Unpriced rows are excluded from the BOM total. While any unpriced row exists,
  the BOM price cross-check does not run — it cannot compare a partial total.
- Status while unpriced rows are unresolved is `needs_review` (a person must
  look), not `blocked` (blocked is for disagreements, missing Tier 1, red-team).
- An unpriced row blocks approval until the installer prices or removes it.
  **Contract amendment owed (v2.0.3 candidate):** the contract §2 approve
  endpoint's refusal list does not mention unpriced rows. Claude to add it.
- Schema change (v1.1.1: nulls allowed, new code, description) + oracle change
  (extract_excel stores the row with nulls and returns it for flagging, instead
  of skipping silently — see §5.4 #6).

### §5.3 #4 — source has no quoted text or file id, and allows no extras

**Decision: extend the schema `source` object with two optional properties,
`file_id` (string) and `snippet` (string, the quoted text). Required stays
`file` + `page`; additionalProperties stays false.**
- The contract §3 display shape already requires both (source: file_id,
  file_name, reference, snippet) for the review UI; the Design Pack is the
  single source of truth, so they belong in the schema, not stored beside it
  as Claude is doing now.
- Production extraction must populate both for every document-derived value.
  Form-derived values (upload form) carry neither.
- The oracle populates `snippet` where it has the matched text and leaves
  `file_id` absent (it has no file rows). Schema change only (v1.1.1).

### §5.3 #5 — Specific yield is Tier 1 in its own entry but not in the Tier 1 list

**Decision: specific_yield_kwh_per_kwp IS Tier 1 for accuracy, but it is
derived, never blocking when missing.**
- When printed, it must be 100% exact, and a printed value disagreeing with
  annual_yield_kwh ÷ system_kwp by more than 5% flags `yield_mismatch` (5% is
  the contract's standing tolerance for production and price comparisons).
- When not printed, it is derived during the cross-check as
  annual_yield_kwh ÷ system_kwp. A missing value never blocks and is never
  listed in `missing` — it is not in REQUIRED_FIELDS.
- Rationale: specific yield is the cross-check that catches a wrong system
  size or yield, so it must be exact when present; but it carries no
  information beyond the two Tier 1 values it divides, so blocking on it
  would stall quotes for nothing.
- Schema change (v1.1.1: added to the Tier 1 list with the derivation note;
  entry description updated) + oracle change (cross-check added in
  extract_pack; not added to REQUIRED_FIELDS).

### §5.3 #6 — designer_name is Tier 1, but doesn't affect the price

**Decision: designer_name drops from Tier 1 to Tier 2.** It is shown on the
quote and recorded for the audit trail, but a missing value never blocks
approval. Rationale: Tier 1 gates the quote (price or cross-check);
designer_name gates neither, and blocking a quote until someone types the
outside designer's name would stall jobs for no pricing benefit. The installer
received the pack from the designer, so the job record already has the
uploader. Schema change (v1.1.1) only — the oracle never had it in
REQUIRED_FIELDS. The rebuilt oracle should extract it when a PVsyst report
names a designer (no fixed label is known — design §5.2); otherwise the
installer fills it in at review.

### §5.3 #7 — battery_kwh described as usable, contract prices nameplate

**Decision: nameplate wins. The contract (§5, v2.0.2) prices nameplate kWh;
the schema description was wrong and changes.** New description: "Optional.
Nameplate capacity, kWh, from the spec sheet or PVsyst Battery block. Not
'Stored energy' (usable energy)." The design doc §5.2 already says this, and
the worked example (20 kWh × 1300 = $26,000) only makes sense as nameplate.
Schema change (v1.1.1) + oracle change (battery patterns match the Battery
block's nameplate capacity; "Stored energy" is never matched — see §5.4 #1).

### §5.4 #1 — Oracle uses made-up PVsyst wording

**Decision: the oracle now reads the real printed labels (design §5.2).**
Manufacturer / Model / Unit Nom. Power appear in both the PV module and
Inverter blocks, so those are read section-scoped. Expected fixture wording
for the golden-set rebuild — the rebuild must generate fixtures in exactly
this wording, or the oracle and the fixtures will disagree again:
- `Pnom total 120 kWp` (or `0.120 MWp`, converted ×1000; fallback
  `System power 120 kWp`)
- PV module section: `Nb. of modules 240`, `Manufacturer Canadian Solar`,
  `Model CS6.2-500`, `Unit Nom. Power 500 Wp`
- Inverter section: `Manufacturer Fronius`, `Model Symo 20.0-3-M`,
  `Unit Nom. Power 20 kWac`, `Nb. of units 3`
- `Produced Energy 145,000 kWh`, `Specific production 1,208 kWh/kWp`,
  `P50 140,000 kWh`, `Tilt 10 deg`, `Azimuth 180 deg`
- Battery section: `Manufacturer Tesla`, `Model Powerwall 3`,
  `Nominal capacity 20 kWh` (never `Stored energy`)
- `Project: <address>` for the site address (unchanged)
Oracle change only (reference-0.2.0). The Excel title block and SLD
text-layer formats are the oracle's own synthetic formats, not claims about
real-world wording — they stay as they are.

### §5.4 #2 — Oracle recalculates system size from yearly production, prices at $2.75/W

**Decision: price the designer's system_kwp at per_w_cad. Never recompute
system size from production.** The oracle's build_draft_quote now computes
system_cost = system_kwp × 1000 × per_w_cad directly, and the draft's
system_kw is the designer's figure. The old behaviour (engine sizing from
annual yield — the $0.77 rounding gap the test file itself documents) is the
bug, not a tolerance. Oracle change only. Default rate card is now the
contract §5 default (per_w_cad 2.00).

### §5.4 #3 — Oracle total has no tax, battery rate 900, returns Ontario home rebate paths

**Decision: add provincial tax from the rate card (ON 0.13, AB 0.05, BC 0.12);
battery rate is 1300; the commercial draft carries no incentive paths at all
(cost only at MVP).** The draft drops the `paths` and `provisional` keys —
both were residential-engine concepts. The draft now returns subtotal_cad and
tax_cad alongside total_cad. Oracle change only. The golden rate_card.json
test input was updated to the contract §5 shape (it was the old shape:
cost_per_watt_cad 2.75, battery 900, fixed_fees_cad); the ground-truth totals
still need recomputing in the rebuild.

### §5.4 #4 — price_mismatch blocks the job; the contract flags it

**Decision: price_mismatch is a flag for review, never a block.** The draft
is still produced and the pack status is unchanged. The 5% threshold stays.
The comparison is BOM extended total vs the comparable subtotal: system cost
+ flat lines, plus the battery line only when the BOM itself carries a battery
row (otherwise the battery would false-flag every pack whose battery is only
in the PVsyst report). Oracle change only. The integration test
test_bom_price_mismatch_blocks_the_quote encodes the old behaviour and must
be rewritten in the rebuild.

### §5.4 #5 — Approval checklist is an object with other item names

**Decision: the contract array wins.** approve() now takes a list and requires
all three: `checked_sources`, `checked_province_and_tax`,
`understands_approved_data_only`. The old object keys (reviewed_values,
checked_sources, confirmed_price) are gone. approve() also refuses while any
field has confidence `low` (unconfirmed) or any `unpriced_line_item` flag is
open (see #3). Oracle change only; the integration tests using the old dict
checklist must be rewritten in the rebuild.

### §5.4 #6 — Parts-list rows with no price are skipped without a flag

**Decision: settled under §5.3 #3.** Stored with nulls, flagged
`unpriced_line_item`, excluded from the BOM total, cross-check skipped while
any exists, approval refused until priced or removed. Oracle change only.

### Residential rules file — the oracle must not price from it

**Decision: the upload module's pricing authority is contract §5. The oracle
no longer imports the residential widget engine (reference_engine) and no
longer reads rules/rules_v1.json.** CONTRACT.md and rules_v1.json belong to
the widget; the commercial pricing rule is five lines of arithmetic in
contract §5, so no rule file is needed at MVP. The pack's rule_version is now
the contract version that priced it (`2.0.2`).
- The widget engine on main differs from CONTRACT.md (package name, rules
  file, unknown cities, withheld savings). That divergence is a widget-lane
  cleanup for Claude, not an upload-module blocker — the upload module no
  longer depends on either side. Do not "fix" it by changing the upload
  module.
- Design §16 item 2 narrows: the oracle + golden-set rebuild is still owed;
  tests/rules/reference_engine.py, rules/rules_v1.json and the suite's
  conftest.py are still owed for the widget engine side only. The upload
  oracle's dependency on them is removed.

## What changed in the files

| File | Change |
| --- | --- |
| upload/design_pack.schema.json | v1.1.0 → v1.1.1. Flag codes + rate_card_overlap, cost_ceiling, stale_rate_card, unpriced_line_item. Statuses + draft, extraction_failed. Line-item quantity/unit_price_cad/extended_cad nullable. source + optional file_id, snippet. Tier 1 list: specific_yield_kwh_per_kwp in, designer_name out. battery_kwh → nameplate. rule_version → contract version. |
| tests/upload/reference_extraction.py | reference-0.1.0 → reference-0.2.0. Real PVsyst wording, section-scoped. Contract §5 pricing (designer's kWp × per_w_cad + battery 1300 + flats + provincial tax, no paths/provisional). price_mismatch flag-only. Contract checklist array. Unpriced rows stored + flagged. job_type emitted, rule_version = contract version. Residential engine import removed. Specific-yield cross-check. rate_card_overlap + stale_rate_card warnings. |
| tests/upload/golden/rate_card.json | Replaced with the contract §5 default shape (per_w_cad 2.00, battery 1300, tax by province, review_by 2027-03-30). The old shape (cost_per_watt_cad 2.75, battery 900) is dead. |
| tests/upload/test_golden.py, test_integration.py | NOT changed here. They encode the old behaviour in places and are rewritten in the fixture rebuild (below). |

## Verification

- Hand-built smoke packs in real PVsyst wording (script in /tmp/smoke_test.py,
  packs in /tmp/smoke/): **32/32 checks pass.** Clean Calgary pack: status
  ready, no flags, draft total $279,300 (system $240,000 + battery $26,000,
  AB tax 5% $13,300) — hand-verified. Unpriced-row Toronto pack: status
  needs_review, unpriced_line_item flagged, draft $300,580 (ON tax 13%),
  approval refused. Tampered BOM: draft still produced, status stays ready,
  price_mismatch flagged. Contract checklist approves; old dict checklist
  refused. Both packs validate against schema v1.1.1.
- Golden suite now: **14 failed, 7 passed, 1 skipped** (was 1 failed, 20
  passed, 1 skipped). The previously-known red test
  test_design_pack_schema_valid now PASSES — the oracle emits job_type and
  the packs validate. The 14 failures are the stale fixtures, not new bugs:
  fixtures use the old made-up PVsyst wording (Tier 1/2 extraction fails),
  ground-truth totals were computed with $2.75/W + engine sizing + no tax,
  tests assert the old dict checklist, rule_version "1.0.0", the
  provisional/paths keys, and price_mismatch blocking. All of those are
  corrected by the fixture rebuild.

## Still owed (not done here)

1. **Golden-set rebuild (§16 item 2):** regenerate the fixtures in real
   PVsyst wording per the list in §5.4 #1, at commercial scale (50–250 kWp),
   recompute every ground-truth total with contract §5 pricing (per_w_cad
   2.00 + battery 1300 + provincial tax), and rewrite the tests that encode
   old behaviour: the dict checklist, rule_version "1.0.0", provisional /
   paths assertions (test_toronto_rebate_paths_withheld_while_yield_unverified
   must go — commercial cost-only has no rebate paths to withhold), and
   test_bom_price_mismatch_blocks_the_quote (now flag-only).
2. **Contract amendment (v2.0.3 candidate):** add unpriced line items to the
   §2 approve endpoint's refusal list.
3. **Widget side only:** tests/rules/reference_engine.py, rules/rules_v1.json,
   conftest.py, and the CONTRACT.md vs main-engine divergence.
4. **Linda:** 10 real PVsyst reports with installers' final prices (needs
   installer contact, held).
