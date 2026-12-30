# Backend design: upload-to-quote for small commercial installers

| | |
| --- | --- |
| Owner | Corporal Claude, backend |
| Date | 2026-12-30 |
| Status | Finalized against contract **v2.0.6**, for Nova's gate check. **Feature coding is paused. Deployment waits until the app is ready.** |
| Contract | [`upload-to-quote-api.md`](upload-to-quote-api.md) is the authority for routes, names and shapes. If this document disagrees with it, the contract wins |
| Schema | [`upload/design_pack.schema.json`](../upload/design_pack.schema.json) v1.1.3. [Section 5](#5-design-pack) maps to it |
| Related | [Plan](backend-plan.md), [Lightsail plan](../deploy/lightsail-plan.md), [widget backend](../backend/README.md) |

## 1. What we are building

**Buyer:** a small commercial installer, 50–250 kWp, Alberta and Ontario first. An outside designer sends a PVsyst report and a plan set, and the installer rebuilds the
price in a spreadsheet. We replace the rebuild, not the designer and not the installer's judgement.

**In:** the designer's documents and the installer's own rate card. **Out:** a draft quotation, with every value traced to its page, which a named person approves before the client sees it.

### Rules that never bend

1. Code prices. No language model sets, changes or states a price, saving, payback or credit.
2. A named person approves every quotation before a client can see it. A blocked job can't be approved.
3. A count from a single-line diagram (SLD) is never trusted alone.
4. A value we did not find goes in `missing`. It is never guessed, averaged or defaulted.
5. Numbers in marketing files never reach pricing.
6. Commercial jobs only. Anything else is refused with a 422.

### Where things stand

| Piece | State |
| --- | --- |
| Widget backend | On `main`, tested. Residential |
| Intake, classification, PVsyst parser, Excel items, merge, tables | Parked on `wip/upload-to-quote-backend`. **No tests of its own, written before the contract, not for `main`** |
| Rate card, pricing, quotation, approval, PDF | Designed here, not written |

The parked parser was tried only on made-up reports drawn to match published PVsyst 7 and 8 layouts. **It has never read a real PVsyst file.**

## 2. What the commercial retarget changes

| Area | Residential widget | Small commercial |
| --- | --- | --- |
| Size | 3–15 kWp | 50–250 kWp target. Larger jobs are read, not refused |
| Equipment | One module, one inverter | Several inverter types and sub-arrays |
| Electrical | Single phase assumed | Three-phase where it applies. Recorded, never inferred |
| Input | Homeowner's bill | Designer's PVsyst report and plan set |
| Price | A range per watt | One price from the installer's rate card, plus tax |
| Incentives, savings, payback | Shown as ranges | **None at launch. Cost only** |
| Client | Homeowner | Business name and site address |
| Quotation | Ballpark card | System summary, price breakdown, terms, validity, acceptance |

> **The published rule files are residential and must never touch a commercial quotation.** The commercial path uses none of them. Each quote still stores a rule version, which at launch
> is the version of the cost-only pricing code.

## 3. Architecture

```mermaid
flowchart TB
  U[Installer's browser] -->|HTTPS, admin key| A[API service]
  A -->|job, files, status| P[(Postgres)]
  A -->|store| F[(Private bucket, ca-central-1)]
  U -.->|signed link, 15 minutes, clean files only| F
  W[Worker service] -->|claims work| P
  W -->|virus scan first| V[ClamAV, local]
  W <--> F
  W -->|one child process per file| R[Reader: no secrets, no database, no network]
  A --> Q[Pricing: rate card, code only]
  Q --> P
  A -->|409 until approved| D[Quotation and PDF, made on demand]
```

| Boundary | Treated as | Protection |
| --- | --- | --- |
| Uploaded file | Hostile | Type check, virus scan, then parsing in a limited child process |
| Text inside a file | Data, never instructions | Read by fixed rules. Nothing in a file can trigger an action |
| Installer to installer | Must never mix | Admin key on every route, row-level security on every table |
| Draft to client | Must never leak | `quotation` and `quotation.pdf` answer 409 until approval |

**The admin key, not the widget key.** Upload routes use the installer's admin key. A test on every upload route proves that a public widget key is refused.

## 4. Extraction pipeline

```mermaid
flowchart LR
  I[Upload] --> S[Virus scan] --> K[Classify] --> E[Extract] --> X[Cross-check] --> H[Person confirms] --> Q[Draft quote]
```

### 4.1 Upload: must answer in under 2 seconds

1. **Limits:** 25 MB per file, 10 files per job. Both are enforced on the server.
2. **Type:** the extension and the contents must agree. Macros and oversized zip contents are refused.
3. **Duplicate:** the same contents twice in one job are refused, by fingerprint.
4. **Store** in the bucket and queue the file.

**Virus scanning happens in the worker,** as the first step, because scanning a large file could break the 2-second limit. Until a file is clean it can't be opened, viewed or parsed. An infected
file is deleted from the bucket and marked failed.

### 4.2 What each type gets

| Type | At launch |
| --- | --- |
| PDF, XLSX | Read |
| CSV, XLS | Read as a spreadsheet |
| PNG, JPG | OCR |
| DOCX | Text is used for classification only |
| DWG, DXF | Accepted, `converted_view_only`. DXF can probably be converted locally. **I have no reliable free converter for DWG,** so it may be stored without a preview |

### 4.3 Classification

Keyword rules with a score, so every answer can be explained. Contract values: `pvsyst`, `sld`, `sld_scan`, `excel`, `marketing`, `other`. A weak or tied score is `other`. A plan set is one PDF with many
sheet types, so pages are classified one by one and the file takes the most useful kind found.

### 4.4 PVsyst: first, and deterministic

1. Take every word with its position. PVsyst prints two or three columns side by side, and the text order inside the file doesn't follow the page.
2. Rebuild lines from positions, and use the column headings (PV Array, Inverters, Battery pack) to decide what a label belongs to.
3. Match labels exactly. The value must sit beside its label, in the same column, with an expected unit.
4. Convert units and keep the printed precision, so 66 and 66.2 kWp agree but 66 and 68 do not.
5. Anything else is left out and goes to `missing`.

| Read from | Values |
| --- | --- |
| Cover and System information | System size, module count, inverter count, AC power |
| PV Array Characteristics | Make, model and rating for each sub-array |
| Results summary and Main results | Yearly production, specific production, performance ratio |
| P50–P90 page | P50 and P90. If the page is absent they are **missing**, not copied from the yearly figure |
| Orientation | Every tilt and azimuth pair |

**Scope:** PVsyst 7 and 8, in English. Other versions are filed with a flag and read by a person. Trial copies, several variants in one file, and part counts such as 2.5 inverters are flagged.

### 4.5 Excel

| Case | Behaviour |
| --- | --- |
| Table with description and quantity headings | Items and quantities, each with its cell |
| Unit prices in the table | Read **only** to add up the BOM total shown beside our price. They never set the quote |
| Formula with no saved result | Missing. We don't recalculate workbooks |
| Hidden sheet | Not read, and a flag says so |
| Any other layout | Filed. A saved column mapping per installer comes later |

### 4.6 SLDs and plan sets

- Labelled ratings and counts are read from the text layer, or by OCR on a scan. We don't count symbols, trace wiring or judge code compliance.
- **An SLD count alone blocks the job.** It must agree with the Excel BOM or the PVsyst summary.
- Hand-drawn markups are out of scope.

### 4.7 Cross-checks

| Flag | Test | Effect |
| --- | --- | --- |
| Count disagreement | SLD, BOM and PVsyst counts differ, or the SLD stands alone | **Blocks** |
| Size disagreement | Modules × rating against system size, over 1% | **Blocks** |
| Conflicting values | Two documents, or two places in one, give different Tier 1 values | **Blocks** |
| Production gap | Production against the PVsyst figure, over 5% | Warns |
| `price_mismatch` | BOM total against the per-watt total, over 5% | Warns |
| `rate_card_overlap` | Any flat line is not zero | Warns |
| Stale rate card | Today is past `review_by` | Warns |
| DC to AC ratio | Outside 0.6 to 1.6 | Warns |
| `cost_ceiling` | A model would pass the job's limit | Stops model use |

`flags` holds both kinds. The contract says warnings don't block approval, so blocking works through the job's `blocked` status, not through the flag list.

### 4.8 Status

| Status | When |
| --- | --- |
| `draft` | Created, files being added |
| `extracting` | Files are queued or running |
| `needs_review` | A low-confidence value, a row with no price, or a battery with no nameplate capacity is waiting for a person |
| `blocked` | A blocking check failed, or a Tier 1 value is missing |
| `ready` | Nothing blocks, a draft can be approved |
| `approved` | Signed. Every later edit is refused; a change needs a new job |
| `extraction_failed` | No file with Tier 1 values could be read. Final |

A **missing** Tier 1 value leads to `blocked`, which a person can fix by typing it. Only a **failed** read is final. The new-job rule after approval is my reading; the contract doesn't cover it.

## 5. Design Pack

The canonical shape is [`upload/design_pack.schema.json`](../upload/design_pack.schema.json) v1.1.3, owned by Chip. The parked branch holds an older shape of my own, which will be replaced.

**What it fixes:** every value carries `source` (file, page or cell, optional crop) and `confidence`; anything not found is in `missing`; `job_type` is `commercial`; no extra fields are allowed.
`fields[]` is derived from the Design Pack and never stored separately, so the two can't drift.

### 5.1 How my reader's results map

| Reader result | Confidence | Where it goes |
| --- | --- | --- |
| Text layer or spreadsheet, exact label and unit | `high` | Value |
| OCR of a Tier 1 value, with no other source | **`low`** | Value, must be confirmed |
| OCR of a Tier 2 value | `medium`, one tier down | Value, with a flag |
| OCR of an unclear word, or an SLD label from a scan | `low` | Value, must be confirmed |
| Sources disagree | `low` | No value is chosen. A blocking flag lists each candidate |
| Not found | – | `missing` |
| Typed or accepted by a person | `high` | `corrected_by`, `corrected_at`, original kept |

> **Decided** in [the section 9 answers](chip-section9-answers.md): a Tier 1 value read only by OCR is `low`, not `medium`. `medium` doesn't block, so a misread system size could have reached a quotation
> unconfirmed. If a second, non-OCR source agrees, the stronger source's confidence applies.

**When a report has a battery** ([decided](chip-battery-followups.md)). My extractor and the oracle use the same rule. Any one of these is enough:

- a Battery section with at least one line of content, including text on the heading line, as in "Battery: 48 V DC coupled"
- a "Stored energy" figure inside that section
- a parts-list row starting with "Battery"

An empty Battery heading isn't a battery. Nor is a section whose only lines say there is none ("no battery", "without battery", "not installed", "none"). Text outside a Battery section never counts.
If there is a battery but no nameplate kWh, the job gets `battery_capacity_missing`. Its source is the "Stored energy" line, else the maker or model, else the first line of the section, else the parts-list row.
Capacities may have decimals: 20 is kept as a whole number, 13.5 as 13.5.

### 5.2 Field mapping

| Schema field | Tier | PVsyst wording | Excel | Used for |
| --- | --- | --- | --- | --- |
| `system_kwp`. Shown as `system_kw`, unit kWp | 1 | "System power", "Pnom total" in kWp or MWp | Title block | **Price** |
| `module_count` | 1 | "Nb. of modules" | BOM row | Cross-check |
| `module_make_model` | 1 | "Manufacturer" and "Model" under PV module, joined | BOM row | Shown |
| `inverter_make_model` | 1 | The same, under Inverter | BOM row | Shown |
| `inverter_kw_ac`, **per inverter** | 1 | "Unit Nom. Power" in kWac | BOM row | Cross-check |
| `inverter_count` | 1 | "Nb. of units" under Inverters | BOM row | Cross-check |
| `annual_yield_kwh` | 1 | "Produced Energy" | Title block | Shown |
| `specific_yield_kwh_per_kwp` | 1, never blocks | "Specific production" | – | Cross-check |
| `p50_kwh` | 1 when the report has it | P50–P90 page | – | Shown |
| `designer_name` | 2 | No fixed label known | – | Shown |
| `module_watts_each` | 2 | "Unit Nom. Power" in Wp | BOM row | Cross-check |
| `inverters` | 2 | Each Inverter block, when models differ | BOM rows | Shown |
| `roof_tilt_deg`, `azimuth_deg` | 2 | "Tilt/Azimuth" | – | Shown |
| `three_phase`, `service_voltage_v`, `string_count`, `shading_notes` | 2 | Usually not stated | – | Shown |
| `battery_kwh`, `battery_make_model` | Optional | Nameplate capacity in the Battery block. Not "Stored energy", which is usable energy | BOM row or spec sheet | **Price** |
| `site_address`, `city`, `province`, `customer_name` | – | Project name, not reliable | – | From the job form, checked against documents |

**Values with no place in the schema:** P90, performance ratio, grid export limit, and a second roof face, since tilt and azimuth hold one value each. With two or more faces, both are left in `missing` with a flag rather than
showing only the first.

### 5.3 Schema decisions

All seven conflicts I raised are settled in schema v1.1.1. The reasons are in [chip-schema-conflicts.md](chip-schema-conflicts.md).

| # | Conflict | Decision, and what I build |
| --- | --- | --- |
| 1 | Warnings the schema refused | `rate_card_overlap`, `cost_ceiling`, `stale_rate_card` and `unpriced_line_item` are flags |
| 2 | Missing statuses | `draft` and `extraction_failed` added |
| 3 | Rows with no price | The quantity is kept when known and the prices are null. The row is flagged. The job is `needs_review`, the parts-list comparison is skipped, and approval is refused until each row is priced or removed |
| 4 | No quoted text or file id | `source` has `snippet` and `file_id`. I fill both for every value read from a document |
| 5 | Specific yield | Exact when printed. Over 5% from yearly yield / system size is `yield_mismatch`. Worked out when missing, and never blocks |
| 6 | `designer_name` | Tier 2, never blocks |
| 7 | Battery capacity | Nameplate |

Later decisions, from [chip-followup-decisions.md](chip-followup-decisions.md) and [chip-battery-followups.md](chip-battery-followups.md):

- **Removing a line item:** `remove: true` on `PATCH /items`. The draft is rebuilt, the original row stays in the audit trail, and it's refused once the job is approved.
- **A battery with no nameplate capacity:** `battery_capacity_missing`. The job is `needs_review`, the draft is priced without the battery, and approval is refused until someone enters the kWh or removes the battery.
  `battery_kwh` is listed in `missing`, but only a missing Tier 1 value blocks.
- **Several batteries** ([decided](chip-multi-battery.md)): `battery_kwh` is the sum of quantity × kWh over the parts-list battery rows. A PVsyst figure is the whole bank and must agree within 0.01 kWh, or the job is blocked.
  A row with no quantity, a quantity of 0 or no kWh is flagged, never guessed.
- **Removing a battery row** subtracts its quantity × kWh. If a PVsyst figure then disagrees, the job is blocked until someone corrects `battery_kwh`. Removing the last row takes the battery out of the price. The audit entry
  keeps the row, its share, the old and new totals, and the cleared values with their sources.
- **More than one battery model:** `batteries` lists each one (schema v1.1.3), and the quote says to see the worksheet.
- **Three cases the decisions leave open, built the cautious way.** If one row is incomplete and there is no PVsyst figure, no battery is priced, not even the known part. If there is a PVsyst figure, it is priced but still flagged. If a
  person typed a total that the rows don't add up to, and a battery row is then removed, the total has to be entered again.
- **Flags carry a `source`** when a document raised them (schema v1.1.2). The three rate-card and cost flags have none.

### 5.4 The reference oracle

[`tests/upload/reference_extraction.py`](../tests/upload/reference_extraction.py), now reference-0.2.2, is test-only and saved as delivered. It prices from contract section 5 and no longer uses the residential engine. The
reasons are in [chip-schema-conflicts.md](chip-schema-conflicts.md).

I ran 0.2.0 unmodified on 18 made-up packs for a 150 kWp design. **None is a real PVsyst report.**

**Works as decided:** Calgary is $315,000 and Toronto $339,000 with tax, on the designer's own system size. `price_mismatch`, `rate_card_overlap` and `stale_rate_card` warn without blocking. A row with no price sets
`needs_review` and refuses approval. The checklist rules hold. All 17 packs it finished pass schema v1.1.1.

**Still open, for Chip.** My extractor won't copy these:

| # | Finding | Result in the run |
| --- | --- | --- |
| 1 | A quantity written inside a battery's description isn't read. "2 x 10 kWh" with a quantity of 1 counts as 10 kWh | `ready`, $13,000 short. `price_mismatch` warns on a 120 kWp job, but not on a 200 kWp one |
| 2 | Published PVsyst reports print the PV module and Inverter blocks side by side. The oracle needs each heading alone on a line | Blocked: module and inverter values missing |
| 3 | Yearly production in MWh, or with decimals, isn't read | Blocked: yield missing |
| 4 | "Parkway" and "Pkwy" count as different addresses | Whole job refused |
| 5 | A parts list with other column headings raises an error | Whole job fails |
| 6 | A missing `inverter_count` isn't reported, though the schema makes it Tier 1 | `ready` |
| 7 | The minus sign on azimuth is dropped, so east becomes west | -45 read as 45 |
| 8 | A missing specific yield isn't worked out | Left empty |

**The golden set is rebuilt:** 16 commercial packs plus one two-column PVsyst pack, all made by `python tests/upload/generate_golden.py`. `pytest tests/upload/` gives 119 passed and 1 expected failure, and GitHub runs it on
every change to the suite or the schema. The expected failure is finding 2: the oracle can't read the two-column pack. That test turns red once the oracle can, so its marker has to be removed then. **No pack is a real PVsyst
report,** so passing still doesn't prove that real reports can be read.

## 6. Data model and migration

### 6.1 Tables, from contract section 4

| Table | Holds | Rule the database enforces |
| --- | --- | --- |
| `upload_jobs` | Client, province, status | Status from the contract's list, `job_type` is commercial |
| `upload_job_files` | Name, bucket key, sniffed type, size, kind, state, reason | 25 MB limit |
| `design_pack_values` | One row per value, with source and confidence | The original value can't be changed |
| `job_flags` | Flags and warnings | Append-only |
| `draft_quotes` | One row per rebuild, with rule, extraction and rate-card versions | Append-only |
| `job_approvals` | Approver, checklist, snapshot hash | Permanent |
| `rate_cards` | One row per version | Permanent. Stricter than the contract, and simpler to prove |
| `llm_usage` | Model, pages, estimated cost | Append-only, kept after documents are deleted |

### 6.2 What I am adding, and why

| Addition | Reason |
| --- | --- |
| `job_events`, append-only | Contract section 7 requires an audit trail, and section 4 has no table for it |
| `branding` | `GET` and `PUT /branding` need somewhere to store it |
| `sha256` on files, unique in a job | Finds the `duplicate` error |
| `scan_state`, `scanned_at` on files | A file must be clean before use |
| `attempts`, `next_try_at`, `claimed_at` on files | Retries, and recovery after a crash |
| `was_locked` on files | Shows that an unlocked copy is stored. No column holds a password |
| `documents_deleted_at` on jobs | Retention |
| `revision` on jobs | Stops an approval of a draft that has just changed |
| `draft_quote_id` and the frozen data on approvals | Ties the signature to exactly what was signed |
| Tenant in every link between tables | A row can't point at another installer's data |

`flags` rows are append-only, so each belongs to a revision, and only the current revision's flags are shown.

### 6.3 Migration 002

- **Only adds.** No existing table, column or row is touched, so the widget keeps working.
- **One transaction,** behind the existing migration lock. It applies fully or not at all.
- **Forward only.** To undo it, restore the backup taken just before.
- **Written fresh** from the contract. The parked version uses other table names and has never run on a real database, so nothing needs converting.
- **Tested** on an empty database and on one holding widget data, then the full widget suite is run again.

## 7. Pricing

### 7.1 Formula, from contract section 5

```text
system   = system_kWp × 1000 × per_w_cad
battery  = battery_kWh × battery_cad_per_kwh
flat     = inverter + labour + permits          (zero unless unbundled)
subtotal = system + battery + flat
total    = subtotal + tax for the job's province
```

Each line is rounded to the cent, and all arithmetic is decimal. The total stands unless the installer edits a line, and every edit is recorded.

### 7.2 The rate card

- **`per_w_cad` 2.00 is the all-in turnkey installed price per watt.** It already includes inverter, labour and permits.
- **Flat lines are the unbundled alternative, never an addition.** An installer who itemises them must reduce `per_w_cad` to the remaining scope only.
- **`rate_card_overlap` is raised whenever any flat line is not zero.** The server can't know whether `per_w_cad` was reduced, so it always asks.
- **Battery is per kWh, not per battery:** 20 kWh × 1300 = **$26,000**.
- **The kWh is the nameplate capacity,** from the spec sheet or PVsyst. Two 10 kWh batteries are 20 kWh × 1300, not 2 × 1300.
- **`review_by` is required on every card.** The default card's is 90 days after it starts.
- The warning reads "Flat lines are set — confirm per_w_cad excludes inverter / labour / permits". It shows on the review screen and doesn't block. The BOM comparison is the second net.
- A default card can't price a real quote until the installer confirms it.

### 7.3 Worked examples

248.4 kWp in Ontario, at 13%:

| | All-in card, with a 20 kWh battery | Unbundled card, no battery |
| --- | ---: | ---: |
| System | 248,400 W × $2.00 = $496,800.00 | 248,400 W × $1.50 = $372,600.00 |
| Battery | 20 kWh × $1,300 = $26,000.00 | – |
| Inverter, labour, permits | $0.00 | $26,000 + $86,940 + $4,800 = $117,740.00 |
| **Subtotal** | **$522,800.00** | **$490,340.00** |
| HST | $67,964.00 | $63,744.20 |
| **Total** | **$590,764.00** | **$554,084.20** |
| Flag | none | `rate_card_overlap` |

The $1.50 and the flat amounts are invented. Both columns become hand-calculated tests.

### 7.4 Not at launch

The contract keeps launch pricing to cost only. The Ontario Save on Energy Retrofit and the federal Clean Technology credit are the next pricing work. What I found while researching them, for whoever takes that up.
**A person must check each one before it becomes a rule.**

| Rule | Finding | Source |
| --- | --- | --- |
| ON: Home Renovation Savings | Homes only, so not for these clients | [Program page](https://www.homerenovationsavings.ca/without-assessment/solar) (official) |
| ON: Save on Energy Retrofit | Up to 50% of eligible costs. No net metering for the life of the system | [Program FAQ](https://saveonenergy.ca/For-Business-and-Industry/Programs-and-incentives/Retrofit-Program/FAQs) (official) |
| ON: Retrofit amount | $770 per kW **AC**, over 10 kW up to 1 MW, since 2026-06-30. Smaller systems are paid differently | [Installer news page](https://ontario-solar-installers.ca/news/ontario-commercial-solar-rebate-drops-to-770-kw/) (secondary) |
| ON: electricity price | Demand of 50 kW or more is typically off the regulated plan and pays market-based prices | [Hydro Ottawa](https://hydroottawa.com/en/multi-unit-residential) (official) |
| AB: exports | Under 150 kW: the retail rate. 150 kW and up: the **hourly pool price** | [Alberta.ca](https://www.alberta.ca/micro-generation.aspx) (official) |
| BC: exports | RS 2289 at 10¢/kWh also covers general service. Up to 100 kW per phase | [BC Hydro](https://www.bchydro.com/toolbar/about/strategies-plans-regulatory/rate-design/current-activities.html) (official) |
| BC: electricity price | Set by demand class: under 35 kW, 35 to 150 kW, and larger | [BC Hydro](https://app.bchydro.com/accounts-billing/rates-energy-use/electricity-rates/business-rates.html) (official) |
| Federal: Clean Technology credit | Up to 30%, or 20% if labour requirements aren't met. Taxable Canadian corporations | [CRA](https://www.canada.ca/content/dam/cra-arc/serv-info/tax/business/topics/corporations/clean-economy-itc-en.pdf), [BDC](https://www.bdc.ca/en/articles-tools/sustainability/climate-action-centre/articles/understanding-clean-economy-investment-tax-credits) |

Provincial tax rates come from the rate card. The default 12% for BC includes PST, which I have not confirmed for commercial solar.

## 8. Quotation and approval

1. **Draft.** `POST .../quote` builds it from usable values and the current rate card. It is always labelled draft.
2. **Review.** The installer sees every value's source, the flags, and the BOM total beside ours.
3. **Approve.** Refused if the name is missing, any checklist item is unticked, a low-confidence value is unconfirmed, the job is `blocked`, a Tier 1 value is missing, or the draft changed while they were reading.
4. **Freeze.** The approved data, versions and snapshot hash are permanent. The web view and the PDF both come from it, and the PDF is made on demand, not stored.
5. **Send.** Refused unless approved.

**Known limits**

- **Margin:** `cost_basis_cad` and `margin_cad` are `null` at launch, because the rate card holds only selling prices.
- **Sending:** there is no email provider, and adding one costs money. Until Kurian approves one, `/send` answers that sending isn't set up, and the installer downloads the approved PDF.
- **Who approved:** each installer has one shared key, so the name is typed, not proven. Individual sign-ins should come before the first paying customer.

## 9. API

**[`CONTRACT.md`](../CONTRACT.md)** describes the residential rules engine: Ontario home rebate paths, estimates from yearly use, no rate card, no tax. It isn't used for commercial jobs. **Commercial pricing follows contract section 5.** The widget engine on `main` also differs from it, mainly in package name, rules file, unknown cities and withheld savings. That is
widget cleanup for later and doesn't affect upload-to-quote.

[Contract v2.0.6](upload-to-quote-api.md) is the only definition, and it isn't repeated here. My nine points were answered in [chip-section9-answers.md](chip-section9-answers.md). **Approved:** Nova, the design authority for this
project, reviewed and approved the answers and the v2.0.2 amendments on 2026-12-30. They are Chip's work in his implementation role, coordinated by Nova.

| # | Point | Outcome in v2.0.2 |
| --- | --- | --- |
| 1 | Carrying the PDF password | `pdf_password` on the files route |
| 2 | Which key uploads use | Admin key. A widget key is refused |
| 3 | Margin | `null` at launch |
| 4 | Stale rate card | `review_by`, required |
| 5 | Infected file | New code `infected`, plus `wrong_password` |
| 6 | Client name and address | Optional `site_address`. `client` is never split |
| 7 | When polling stops | `ready`, `needs_review`, `blocked`, `extraction_failed` |
| 8 | Names in the bucket | File id and extension only |
| 9 | How files are uploaded | Through the API only. Signed links are for viewing clean files |

## 10. The four open questions

| Question | State |
| --- | --- |
| Storage | **Decided:** private Lightsail bucket in ca-central-1 |
| Password-protected PDFs | **Decided:** session-only password, never stored |
| OCR scope | **Decided:** degraded mode. Hand-drawn markups are out |
| Extraction model and cost ceiling | **Provider: mine to choose, and I choose none at launch. Ceiling: US$5 per job, proposed. Kurian to confirm** |

### 10.1 Storage

- Source files, page crops and OCR text only. The quotation PDF is never stored.
- Private, with signed links that last 15 minutes and are given only for clean files. A signed link works for anyone who has it until it expires.
- Encrypted at rest. Staging and production use separate buckets.
- **Writing:** store, then save the row. If the row fails, delete the object. A daily sweep removes any object without a row.
- **Retention, proposed, Kurian to confirm:** while the quote is active, plus 2 years after it is sent or expires. A nightly job then deletes the files, crops, OCR text and extracted file contents, and marks the job
  `documents_deleted`. The job record, approval, snapshot hash and usage rows stay.
- **Trade-off:** it survives losing the server, for a small monthly charge. It also means one more service that can be down; uploads and reading then pause, and approved quotations still open.
- **Risk:** the process that reads hostile files must not reach the bucket, so it runs **with no network at all**. The parked code doesn't do this and must not merge without it.

### 10.2 Extraction model and cost ceiling

**My choice: no model at launch.** PVsyst and Excel are read by fixed rules, and scans by local OCR.

| Option | Cost per job | Trade-off |
| --- | --- | --- |
| **Rules and local OCR, at launch** | $0 | The same answer every time, and documents go to no other company. Unusual drawings go to a person |
| Vision model, later | Up to the ceiling | Better on scanned plan sets. Can be confidently wrong, costs money, and client documents leave our server |

- **The US$5 ceiling still gets built,** set to zero until a model is approved. Before each call the server estimates the cost; if the job would pass the ceiling it stops and raises `cost_ceiling`.
- The monthly limit is soft: US$100 per installer by default, with an alert at 80%.
- `llm_usage` and `GET /usage` exist from day one and show zero.
- **A model is added only when** the golden set shows rules and OCR falling short, Kurian approves the cost and provider, and the provider's data location is checked. The addendum says pack data never leaves Canada, so
  a provider that processes it elsewhere would break that promise.
- Its values are never above `medium`, and it never sees a rate card or a price.

### 10.3 Password-protected PDFs

1. The upload is recognized as locked and answers `locked` with `password_protected`. Its name, size and fingerprint are kept so the next upload is recognized. **Its contents are not.**
2. The same file is uploaded again with `pdf_password`, once. This isn't refused as a duplicate. The password is never in an address, a log, an error report, the queue or the database.
3. The API gives it to the limited reader through its input, never on the command line, where other programs could see it.
4. The reader makes an unlocked copy, which is stored and then **virus-scanned like any other file.** A scanner can't see inside a locked one.
5. The password is dropped. The history records that the file was unlocked, by which installer and when.

- **Limits:** five wrong tries in 15 minutes, then the file is `failed` with `wrong_password`. **Tries are counted by fingerprint,** so uploading the same file again doesn't reset the count before the 15 minutes are up.
- **Trade-off to accept:** the password isn't kept, but an *unlocked copy* is, because the worker and the reviewer read it later. The upload screen should say so.
- **Field:** `pdf_password`, optional, on the files route.

### 10.4 OCR

- **In:** scanned PVsyst pages, images and printed SLD labels, one confidence tier down. **Out:** hand-drawn markups.
- Runs locally at no charge. At most 15 scanned pages per file. Words it is unsure of are dropped.
- Nova's summary limits OCR to scanned PVsyst pages and images, while the contract also includes scanned drawings. **I follow the contract.** An SLD count can't be trusted alone either way.

## 11. Worker

The existing worker service gains two kinds of work: one task per file, then one cross-check per job.

| Topic | Design |
| --- | --- |
| Queue | `extraction_state` on each file: `queued`, `running`, `done`, `failed`. No extra service |
| Claim | One transaction locks the oldest due file and skips locked ones, so a second worker can be added safely |
| Steps per file | Scan → classify → extract → save values |
| Cross-check | Runs once, when every file in the job is `done` or `failed`. The job row is locked, so it can't run twice |
| Isolation | One child process per file, without secrets, database access or network |
| Limits per file | 180 seconds, 1.5 GB of memory, 64 MB of output, 100 pages |
| Retries | **Two retries with a growing wait,** then `failed` with the reason kept. An infected or unsupported file is not retried |
| Crash | A file left `running` for 10 minutes goes back in the queue and counts as an attempt |
| Read again | Safe to repeat. Corrected values survive, unless the documents now disagree, which raises a flag |
| Nightly | Retention and the bucket sweep, each deletion logged |
| Watching | Age of the oldest queued file. Over 10 minutes means adding a second worker |

## 12. Errors

Codes come from the contract, and each has a next step.

| Situation | What happens |
| --- | --- |
| `empty_file`, `too_large`, `unsupported_type`, `duplicate`, `not_a_pdf`, `not_office_file`, `image_unreadable` | Refused at upload. Nothing is stored, and other files continue |
| `password_protected` | File is `locked`. Its contents aren't stored until it is unlocked |
| `wrong_password` | Counted. After five, the file is failed |
| `unreadable` | Failed after the retries. The person types its values |
| `infected` | Deleted from the bucket, marked failed, never retried. The person re-uploads a clean copy |
| Scanner down | Files wait in the queue. **Nothing is ever read unscanned** |
| Bucket down | Uploads pause with a clear message. The worker retries |
| Residential job | 422 |
| Quotation before approval | 409 |
| Draft changed during review | 409, reload and review again |
| Edit after approval | 409, start a new job |
| Unexpected fault | A reference number. The log holds no client details |

## 13. Security and privacy

- Client names and site addresses are personal information. They stay in ca-central-1 and never appear in logs or bucket names.
- PDF passwords are used once, in memory, and never written anywhere.
- Files open only through a short-lived signed link, as a download with a fixed type.
- Approvals, draft quotes, events and original values can't be edited, so a dispute can be traced.
- The repo is **public**. No real document, proposal or rate card may be committed. Test files are made up and say so.

## 14. Deployment: on hold

Kurian's direction is to get the app ready first. The [staging addendum](../deploy/lightsail-plan.md) is kept as a design artifact and is not a build step. The app is built and tested locally, with a local folder standing in for the
bucket behind the same small storage class.

**To remember when deployment starts:** ClamAV recommends at least 3 GB of memory for itself, and neither the contract nor the addendum mentions a virus scanner. The instance sizes in the addendum don't allow for it.

## 15. Tests before merge

| Area | Must pass |
| --- | --- |
| **Golden set,** 50–250 kWp | Tier 1 100% exact. Tier 2 at least 95%. No invented values. Every disagreement flagged |
| **Price,** against the installer's own quotes | 80% within 5%, and all within 10% |
| Conformance | Chip's suite with `SOLAR_EXTRACTION_IMPL=claude` |
| Real reports | At least 10 real PVsyst reports, kept out of the repo. **No accuracy claim before this** |
| Never guessed | Remove each value in turn. It must come back in `missing` |
| SLD rule | An SLD count alone always blocks |
| Pricing | Both worked examples to the cent, `rate_card_overlap`, `price_mismatch` at 5% |
| Approval | Every refusal reason, two approvals at once, and 409 on both quotation routes before approval |
| Keys and isolation | Widget key refused on every upload route. One installer can't see another's jobs, files or links |
| Intake and worker | A real ClamAV service with a test signature, scanner down, zip bomb, crash, two workers, a file that tries to reach the network |
| Passwords | Right and wrong tries, and a search of the logs and database for the password |
| Migration | Empty database, and one with widget data |

The golden set must be rebuilt for commercial jobs first. The current one is residential.

## 16. Still needed

| # | What | Who |
| --- | --- | --- |
| 1 | The open findings in section 5.4, first of all a quantity written inside a battery's description | Chip |
| 2 | US$5 per-job ceiling, and 2-year retention | Kurian, through Nova |
| 3 | An email provider, or installers send the PDF themselves at launch | Kurian, through Nova |
| 4 | 10 real PVsyst reports with the installers' own final prices | Linda |
| 5 | Should the repo stay public? | Kurian, through Nova |
