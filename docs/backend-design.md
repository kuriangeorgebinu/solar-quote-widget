# Backend design: upload-to-quote for small commercial installers

| | |
| --- | --- |
| Owner | Corporal Claude, backend |
| Date | 2026-12-30 |
| Status | Design, for Nova's gate check. **Feature coding is paused.** |
| Contract | v2.0.0, reconciled by Chip. **The file has not reached this repo.** Its headline decisions are included here from Nova's message; the rest of [section 9](#9-api-contract-v200) is unverified |
| Related | [Plan](backend-plan.md), [widget backend](../backend/README.md), [Lightsail](../deploy/lightsail/README.md) |

## 1. What we are building

**Buyer:** a small commercial installer. An outside designer sends a PVsyst report and a plan set, and the installer rebuilds the price
in a spreadsheet. We replace the rebuild, not the designer and not the installer's judgement.

**In:** the designer's documents and the installer's own rate card. **Out:** a draft quotation for a commercial client, with every value
traced to its page, which a named person approves before anyone outside sees it.

### Rules that never bend

1. Code prices. No language model sets, changes or states a price, saving, payback or credit.
2. A named person approves every quotation before a client can see it.
3. A count from a single-line diagram (SLD) is never trusted alone.
4. A value we did not find is recorded as missing. It is never guessed, averaged or defaulted.
5. Two documents that disagree are a conflict for a person. The system never picks a winner.

### Where things stand

| Piece | State |
| --- | --- |
| Widget backend: rules engine, booking, consent, CRM, tenants | On `main`, tested |
| Intake, classification, PVsyst parser, Excel items, merge, tables | Parked on branch `wip/upload-to-quote-backend`. **No tests of its own, not reviewed, not for `main`** |
| Rate card, pricing, quotation, approval, PDF, client view | Designed here, not written |
| Commercial provincial rules | Not written. See section 7.4 |

The parked parser was tried only on made-up reports drawn to match published PVsyst 7 and 8 layouts. **It has never read a real PVsyst file.**

## 2. What the commercial retarget changes

| Area | Residential (before) | Small commercial (now) |
| --- | --- | --- |
| Size | 3–15 kWp | Design range 10 kWp to 1 MWp. Nothing in the parser or tables stops larger jobs |
| Equipment | One module, one inverter | Several inverter types and sub-arrays, so equipment becomes a **list** |
| Electrical | Single phase assumed | Phase count, service voltage and grid export limit are recorded |
| Input | Homeowner's bill | Designer's PVsyst report and plan set |
| Price | $/W range | Itemized: equipment, structural, crane, interconnection, commissioning, plus markup |
| Ontario incentive | Home Renovation Savings | **Does not apply to businesses.** Save on Energy Retrofit instead |
| Savings | Home rates and home load shape | Only from the client's own tariff, otherwise left out |
| Client | Homeowner | Business name, contact, site address, purchase-order reference |
| Contents | Ballpark card | Scope, exclusions, assumptions, payment schedule, validity, acceptance block |

> **The published rule files are residential.** They must not be used for a commercial quotation. Rates, load shape, self-use, taxes and the
> Ontario rebate are all wrong for a business. Until commercial versions exist and a person approves them, a commercial quotation shows
> **price and design only**.

## 3. Architecture

```mermaid
flowchart TB
  U[Installer's browser] -->|HTTPS| N[nginx: TLS, size and rate limits]
  C[Client's browser] -->|link, only after approval| N
  N --> A[API service]
  A -->|scan before anything is stored| V[ClamAV, local]
  A --> F[(Private Lightsail bucket, ca-central-1)]
  A --> P[(Postgres)]
  W[Worker service] --> P
  W --> F
  W -->|one child process per file| R[Reader: no secrets, no database, limits]
  A --> Q[Pricing: rate card and rules engine]
  Q --> P
```

- **One Lightsail instance in ca-central-1, no Docker.** The API and the worker are the two system services we already have.
- **Files live in a private Lightsail bucket in the same region.** Scanning, OCR, parsing and pricing all run on our own server, and no document goes to another company's service.
- **No language model is on this path.** Section 10.2 says when one could be added and what it may never do.

**Trust boundaries**

| Boundary | Treated as | Protection |
| --- | --- | --- |
| Uploaded file | Hostile | Type check, virus scan, then parsing in a limited child process |
| Text inside a file | Data, never instructions | Read by fixed rules. Nothing in a file can trigger an action |
| Installer to installer | Must never mix | Row-level security in Postgres on every tenant table |
| Draft to client | Must never leak | No client link exists until approval |

## 4. Extraction pipeline

```mermaid
flowchart LR
  I[Intake] --> K[Classify] --> E[Extract] --> M[Merge] --> X[Cross-check] --> H[Person resolves] --> D[Design ready]
```

### 4.1 Intake

In this order. A failure at any step stores nothing.

1. **Size:** 25 MB per file (contract v2.0.0) and 10 files per pack.
2. **Type:** the extension and the contents must agree. PDF, XLSX, PNG and JPEG in Week 1.
3. **Shape:** spreadsheets with macros or oversized zip contents are refused, and so are images over 60 megapixels.
4. **Virus scan:** ClamAV over a local socket. **If the scanner is down or unclear, the file is refused.** It is never let through unscanned.
5. **Duplicate:** the same contents twice in one pack are refused.
6. **Store:** in the bucket, under a name we generate. The uploaded name is only for display.

A locked PDF takes one extra step before the scan. See section 10.3.

### 4.2 Classification

Keyword rules with a score, so every answer can be explained: `pvsyst_report`, `single_line_diagram`, `bill_of_materials`, `calculation`,
`datasheet`, `layout_drawing`, `marketing`, `unknown`. A weak or tied score is `unknown`. A person can correct the kind, which triggers a new read.
A plan set is one PDF with many sheet types, so **plan sets are classified page by page** (the parked code does whole files only).

### 4.3 PVsyst PDF: first, and deterministic

1. Take every word with its position. PVsyst prints two or three columns side by side, and the text order inside the file doesn't follow the page.
2. Rebuild lines from positions, and use the column headings (PV Array, Inverters, Battery pack) to decide what a label belongs to.
3. Match labels exactly. The value must sit beside its label, in the same column, with an expected unit.
4. Convert units (Wp, kWp, MWp; kWh, MWh, GWh) and keep the printed precision, so 66 and 66.2 kWp agree but 66 and 68 do not.
5. Anything else is left out and stays missing.

| Read from | Values |
| --- | --- |
| Cover and System information | System size, module count, inverter count, AC power |
| PV Array Characteristics | Make, model and rating for each sub-array |
| Results summary and Main results | Yearly production, specific production, performance ratio |
| P50–P90 page | P50 and P90. If the page is absent they are **missing**, not copied from the yearly figure |
| Orientation | Every tilt and azimuth pair |

**Scope:** PVsyst 7 and 8, in English. Other versions and languages are filed with a note and read by a person.
**Flagged:** trial copies, several variants in one file, part counts such as 2.5 inverters.
**Scanned pages:** read by local OCR through the same rules, and always need a person's confirmation.

### 4.4 Excel

| Case | Behaviour |
| --- | --- |
| Table with description and quantity headings | Items and quantities are read, each with its cell reference |
| Formula with no saved result | Quantity is missing. We don't recalculate workbooks |
| Hidden sheet | Not read, and the note says so |
| Prices in the file | **Ignored.** Prices come only from the rate card |
| Any other layout | Filed. A saved column mapping per installer comes after Week 1 |

### 4.5 Single-line diagrams and plan sets

- **Week 1:** classified, filed and viewable. Nothing is read from them.
- **Later:** labelled ratings only (inverter model, AC rating, breaker, service voltage), from the text layer first and OCR second.
- **Always:** an SLD value is `unconfirmed`. It becomes usable only when a PVsyst or spreadsheet value agrees or a person confirms it. If it
  disagrees with a stronger source, the field becomes a conflict.
- **Never:** we don't count symbols, trace wiring, or judge code compliance.

### 4.6 Merge and cross-checks

| Check | Limit | If it fails |
| --- | --- | --- |
| Modules × rating = system size, summed over sub-arrays | 1% | Blocks approval |
| System size × specific production = yearly production | 1% | Blocks approval |
| P50 = yearly production | 1% | Blocks approval |
| P90 is not above P50 | – | Blocks approval |
| Inverter count × rating = AC power | 1% | Blocks approval |
| DC to AC ratio | 0.6 to 1.6 | Warning |
| Spreadsheet module or inverter count = PVsyst count | exact | Blocks approval |

## 5. Design Pack

The one agreed shape for everything read from documents. Version 1.0 exists only on the parked branch. Version **1.1** below is the commercial target.

### 5.1 Each value

| Part | Meaning |
| --- | --- |
| `status` | `found`, `confirmed`, `unconfirmed`, `conflict` or `missing` |
| `value`, `unit` | Decimal numbers are sent as text, so no digits are lost |
| `confidence` | A fixed score by method, not a measured probability: 0.99 found in several places, 0.97 text layer, 0.95 spreadsheet, 0.6 OCR |
| `sources` | File, page or cell, method, and the exact words read |
| `candidates` | Every competing value, when there is a conflict |
| `note` | What a person should do |

**Only `found` and `confirmed` values can reach pricing.** A person's confirmation keeps the original reading and records who and when.

### 5.2 Fields

| Group | Fields | New in 1.1 |
| --- | --- | --- |
| System | `system_kwp`, `system_kwac`, `annual_yield_kwh`, `specific_yield`, `performance_ratio`, `p50_kwh`, `p90_kwh`, `tilt_azimuth` | `system_kwac` replaces `inverter_kwac` |
| Modules (list) | `make`, `model`, `rating_wp`, `count` | List instead of single values |
| Inverters (list) | `make`, `model`, `rating_kwac`, `count`, `phases` | List, and phases |
| Battery | `make`, `model`, `count`, `energy_kwh` | |
| Electrical | `service_phases`, `service_voltage`, `export_limit_kwac` | All new |
| Site | `mounting` (roof, canopy, ground), `roof_type` | All new. Entered by a person in Week 1 |
| Line items | `code`, `description`, `quantity`, `unit` | |

**Three-phase:** a PVsyst report may not state the service. We don't infer it from size. It stays missing until a document or a person says so, and it is
required only when a rate-card item depends on it.

### 5.3 Mapping

| Design Pack | PVsyst wording | Excel | Priced by |
| --- | --- | --- | --- |
| `system_kwp` | "System power", "Pnom total" in kWp or MWp | – | Per-watt DC items |
| `system_kwac` | "Pnom total" or "Total power" in kWac | – | Per-kW AC items, Ontario incentive |
| `modules[].count` | "Nb. of modules"; "Number of PV modules" per sub-array | Item code match | Module price |
| `modules[].model` | "Model" under PV module | Item code | Picks the rate-card item |
| `inverters[].count` | "Nb. of units" under Inverters | Item code match | Inverter price |
| `annual_yield_kwh` | "Produced Energy" | – | Shown to the client, never priced |
| `export_limit_kwac` | "Grid power limit" | – | Shown, and checked against the utility limit |

Internally the size keeps its unit (`system_kwp`), because a commercial job has both a DC and an AC size and "kW" alone is ambiguous. The name on the wire follows contract
v2.0.0, once the file can be read.

## 6. Data model and migration

### 6.1 Tables

| Table | Holds | Rules the database enforces |
| --- | --- | --- |
| `rate_cards` | One row per version | Never updated or deleted |
| `packs` | Client, site, province, status, current design, revision | Revision rises on every design change |
| `pack_files` | Name, type, size, hash, scan time, kind, result | Scan time required, 25 MB limit, no duplicate contents in a pack |
| `pack_edits` | Who changed which value, before and after | Never updated or deleted |
| `quotes` | Number, contents, content hash, versions used, status, approver | Contents can't change. No link without approval. Approval needs a name |

"Pack" is the internal table name. On the wire it is an **upload job** (contract v2.0.0), and one mapping layer translates between them.

**Quote states:** `draft` → `approved`, `rejected` or `replaced`; `approved` → `withdrawn`. Nothing else is allowed, and the database refuses it.

Every table carries `tenant_id` with row-level security, and links between tables include the tenant, so a row can't point at another installer's data.

### 6.2 Migration `002`

- **Only adds.** No existing table, column or row is touched, so the widget keeps working during and after it.
- **One transaction,** behind the existing migration lock. It applies fully or not at all.
- **Forward only.** To undo it, restore the backup taken just before. The deploy step takes that backup.
- **Tested** on an empty database and on one holding widget data, then the full widget suite is run again.

**Changes needed to the parked version before it can merge**

1. Add `attempts` and `last_error` to `packs`. Today a file that always crashes the worker would be retried forever.
2. Add `storage_key`, `purge_after` and `purged_at` to `pack_files`, for the bucket and retention.
3. Check every column against contract v2.0.0. Changes are cheap now, because the migration has never run on a real database.
4. Add `was_locked` to `pack_files`, so the history shows that an unlocked copy was stored. The password itself has no column anywhere.
5. Store the design schema version, so a 1.0 design is never read as 1.1.

## 7. Pricing

### 7.1 Flow

```mermaid
flowchart LR
  D[Design: usable values only] --> L[Match rate-card items]
  R[Rate card version] --> L
  L --> S[Lines] --> M[Markup] --> B[Price before tax] --> T[Tax] --> O[Total]
  B --> G[Rules engine: incentive, if commercial rules are approved]
  O --> Q[Draft quotation]
  G --> Q
```

A quotation can't be drafted while a needed value is missing, unconfirmed or in conflict, or while any equipment has no price.
The response lists exactly what is missing.

### 7.2 Rate card

Each item has a code, a description, a category, a unit price and one basis:

| Basis | Example |
| --- | --- |
| `per_module`, `per_inverter`, `per_battery`, matched to a model | Module, string inverter |
| `per_watt_dc`, `per_kw_ac` | Racking, wiring, labour, monitoring |
| `fixed` | Structural review, interconnection, crane, commissioning |
| `per_unit`, matched to an uploaded item code | Disconnects, combiner boxes |

The card also holds the markup percentage, tax by province, validity in days, the payment schedule, exclusions and terms.

**Contract v2.0.0 has a merged rate card,** with `per_w_cad` at 2.00 and `battery` at 1300 as sample values. I have not seen its other fields, so the table above is the pricing
model, not the wire format.

> **To confirm in the contract:** is `per_w_cad` an all-in installed price? If so, it must not be added to separate inverter, labour or permit lines, or those costs are counted twice.
> At 248.4 kWp, $2.00 per watt alone is $496,800. The server must accept either an all-in price or itemized lines, and refuse a card that mixes them. The unit of `battery` (per kWh
> or per battery) also needs stating.

### 7.3 Order and rounding

Lines (each rounded to the cent) → subtotal → markup → price before tax → tax → total. All arithmetic is decimal. **Markup is a percentage added to cost,** not a
margin, and the screen must say so. A 15% markup is a 13.04% margin.

**Worked example. Every price is invented.** 248.4 kWp, 432 modules of 575 W, four 50 kW inverters:

| Line | Quantity × price | Amount |
| --- | --- | ---: |
| Modules | 432 × $210.00 | $90,720.00 |
| Inverters | 4 × $6,500.00 | $26,000.00 |
| Racking | 248,400 W × $0.22 | $54,648.00 |
| Electrical materials | 248,400 W × $0.20 | $49,680.00 |
| Labour | 248,400 W × $0.35 | $86,940.00 |
| Structural review | fixed | $3,800.00 |
| Interconnection | fixed | $4,500.00 |
| Crane | fixed | $2,200.00 |
| Commissioning | fixed | $1,500.00 |
| **Subtotal** | | **$319,988.00** |
| Markup 15% | | $47,998.20 |
| **Price before tax** | $1.48 per W | **$367,986.20** |
| HST 13% | | $47,838.21 |
| **Total** | | **$415,824.41** |

This becomes the first hand-calculated pricing test.

### 7.4 Provincial rules for business

Researched 2026-12-30. "Official" means a government or utility page. **A person must check each one before it is published as a rule version.**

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

**How the quotation uses them**

- **Incentive:** an amount appears only from an approved commercial rule version, marked as an estimate that depends on program approval. For the example above, 200 kW AC ×
  $770 = $154,000, under the 50% limit of $183,993.10.
- **Federal credit:** described in words with no dollar figure, because it depends on the client's own tax position.
- **Savings and payback:** left out unless the client's tariff is entered. When shown, they come from code as a range. **Savings on demand charges are never claimed,**
  because solar may not lower the monthly peak.
- **Tax:** set by the installer on the rate card. The sample 12% for BC includes PST, which I have not confirmed for commercial solar.

## 8. The quotation and approval

1. **Draft.** Code fills a fixed template: client, site, system summary, lines or grouped prices, tax, total, incentive if allowed, scope, exclusions, assumptions, payment
   schedule, validity and an acceptance block. Every page says **DRAFT**.
2. **Review.** The installer sees each value's source, each open question, and cost and markup. The client version never shows cost, markup or sources.
3. **Approve.** Needs a typed name, the checklist, and the hash of the version on screen. It is refused if the design or the rate card's validity has changed, a blocking check
   fails, or the quotation has expired.
4. **Freeze.** The approved contents can't change. A correction is a new quotation with a new number.
5. **Deliver.** Approval creates a private link and a PDF from the same frozen data. **In Week 1 the installer sends it themselves.** We have no email provider, and adding one costs
   money and needs Kurian.

**Known limit:** each installer has one shared key, so the approver's name is typed and not proven. Individual sign-ins should come before the first paying customer.

## 9. API: contract v2.0.0

**The contract file is not in this repo yet.** It is described as a local working copy at `docs/upload-to-quote-api.md`. I could not find it in the repo or on any branch, and
a search of Kurian's user folder on his PC found no copy (app-data folders were not searched). The file here is still the older version. Nothing below is copied from v2.0.0.

| Topic | Version A: packs | Version B: jobs | v2.0.0, from Nova's message |
| --- | --- | --- | --- |
| Main object | `packs` | `upload-jobs` | **`upload-jobs`** |
| File limit | 25 MB | 50 MB | **25 MB** |
| Locked PDFs | Not known | Session password | **Accepted. Session only, never stored** |
| Rate card | Not known | Fixed fields | **Merged:** `per_w_cad` 2.00, `battery` 1300 |
| Storage | Not stated | Open question | **Lightsail bucket, ca-central-1** |
| Size field | `system_kwp` | `system_kw` | Not stated to me |
| Framing | Commercial | Homeowner | Not stated to me. Commercial is Kurian's decision |

**To check as soon as the file arrives**

| Topic | What the backend needs |
| --- | --- |
| Routes, field names, status values, error codes | Taken from the file as written |
| File types | PDF, XLSX, PNG and JPEG are designed. XLS, CSV, DOCX, DWG and DXF are not |
| Value states | A way to say `missing` and `conflict`, not only high, medium and low |
| Failed checks | Sizes that don't add up must block approval, not only warn |
| Approval | Tied to the hash of the version on screen |
| Sending | No email provider exists. Approval creates a link and PDF, and the installer sends them |
| Live check | `/healthz`, because `/openapi.json` is off in production |

Any mismatch goes to Chip. This document changes to fit the contract, not the other way round, unless a rule in section 1 would be broken.

## 10. The four open questions

| Question | State |
| --- | --- |
| 10.1 Storage | **Decided:** Lightsail bucket in ca-central-1 |
| 10.2 Extraction model and cost ceiling | **Open.** My recommendation: no model, $0 per job |
| 10.3 Locked PDFs | **Decided:** accepted, session-only password, never stored |
| 10.4 OCR scope | **Open.** My recommendation: scanned PVsyst pages and images, not drawings |

The 25 MB limit is also decided, but it wasn't one of these four. I have not seen the staging addendum. If it settles 10.2 or 10.4, its decision applies.

### 10.1 Where do files live?

**Decided: a private Lightsail object-storage bucket in ca-central-1.** This replaces my local-disk recommendation. It survives losing the server, which local disk does not.

| Plan | US$ a month | Fits |
| --- | --- | --- |
| 5 GB | 1 | About 20 full packs |
| **100 GB, proposed** | **3** | About 400 full packs |
| 250 GB | 5 | About 1,000 full packs |

A full pack is at most 250 MB. Prices are AWS's published ones and need checking for Montreal. **Not created. Kurian's approval comes first.**

- **Access:** the instance is attached to the bucket, so there are no access keys to store or leak. Both must be in the same region.
- **Private:** all objects are private, and the browser never gets a bucket address. Downloads pass through the API, which checks the installer first.
- **Names:** `files/{installer id}/{pack id}/{file id}`, all generated by us.
- **Writing:** scan, then store, then save the database row. If the row fails, the object is deleted. A daily sweep removes any object without a row after 24 hours.
- **Reading:** the worker copies one file to a private temporary folder, reads it and deletes the copy.
- **Bucket unavailable:** uploads and reading pause with a clear message. Existing quotations still work.
- **Retention:** source files are deleted 90 days after the quotation is decided. Versioning stays off, so deleting really deletes. *The period needs Kurian or Nova.*
- **Backups:** the nightly database dump goes to the same bucket under `backups/`, so it no longer sits on the disk it protects.
- **Limits:** 2 GB per installer, and an alert at 80% of the plan, because going over costs extra.

**A risk this creates:** the attachment gives every program on the server access to the whole bucket. The process that reads hostile files must not have it, so it runs **with no network
at all**. The parked code limits its memory and time but not its network, and must not merge without this.

### 10.2 Which model reads the documents, and what is the cost ceiling per job?

**Open. My recommendation: no model, and a ceiling of $0 per job.** PVsyst and Excel are read by fixed rules, and scans by local OCR.

| Option | Cost per job | Trade-off |
| --- | --- | --- |
| **Rules and local OCR** | $0 | Same answer every time, explainable, documents stay in Canada. Unknown layouts go to a person |
| Hosted vision model | Not priced. Needs an account | Better on messy drawings. Can be confidently wrong, and client documents leave the server |

**If a model is added later,** only for drawings, and only with Kurian's approval:

- A hard ceiling of **US$1.00 per job**, counted on the server, and a monthly cap per installer. At the ceiling it stops and a person fills in the rest. The $1.00 is my proposal,
  not a measured cost.
- Its output is always `unconfirmed`, and it never sees rate cards or prices.
- It must beat rules and OCR on our own test set before it is switched on.

### 10.3 Password-protected PDFs?

**Decided: accepted, with a session-only password that is never stored.** This replaces my recommendation to refuse them.

1. The file is recognized as locked. The person is asked for the password. Nothing is stored yet.
2. The password arrives once, in the body of an HTTPS request. It is never in an address, a log, an error report, the queue or the database.
3. The API passes it to the limited reader process through its input, never on the command line, where other programs could see it.
4. The reader makes an unlocked copy in memory. **That copy is virus-scanned,** because a scanner can't see inside a locked file.
5. The password is dropped. The clean unlocked copy goes to the bucket, and the history records that the file was unlocked, by whom and when.

- **Wrong password:** a clear message, and five tries per file in 15 minutes.
- **If the page is closed first:** the file must be uploaded again, because neither it nor the password was kept.
- **Trade-off to accept:** we keep an *unlocked* copy, because the worker and the reviewer both need to read it later. The upload screen should say so.
- Unlocking happens in the request, not in the worker, so a password is never queued.

### 10.4 Is OCR in scope?

**Open. My recommendation: yes for scanned PVsyst pages and images, not for reading drawings.**

| Option | Cost | Trade-off |
| --- | --- | --- |
| **Local OCR, always confirmed by a person** | $0, some processor time | Saves typing. A misread digit is caught by the confirmation and the cross-checks |
| Manual entry only | $0 | Safest, but slower for the installer |

- Limits: 15 scanned pages per file, and words the OCR is unsure of are dropped.
- Every OCR value is `unconfirmed` and blocks pricing until a person accepts it.
- Drawings stay view-only until section 4.5 is built.

## 11. Worker

One worker service, one pack at a time, separate from the API so a slow file never blocks the site.

| Topic | Design |
| --- | --- |
| Queue | A status on the pack in Postgres. No extra service |
| Claim | One transaction locks the oldest queued pack and skips locked ones, so a second worker can be added safely |
| States | `open` → `queued` → `reading` → `ready`, or `failed` |
| Isolation | One child process per file, without secrets, database access **or network** |
| Files | Copied from the bucket to a private temporary folder, deleted after reading |
| Limits per file | 180 seconds, 1.5 GB of memory, 64 MB of output, 100 pages |
| One bad file | Marked failed with a reason. The other files continue |
| Crash or restart | A pack left in `reading` for 45 minutes is queued again. The longest honest run is 30 minutes |
| Retries | **Two attempts,** then `failed` with a message. Not in the parked code yet |
| Read again | Safe to repeat. Confirmed values survive, unless the documents now disagree, which raises a conflict |
| Polling | Every 2 seconds for packs, 30 seconds for CRM deliveries |
| Watching | Log the age of the oldest queued pack. Alert at 10 minutes |

## 12. Errors

Every error says what happened and what to do next. Codes and response shape follow contract v2.0.0.

| Situation | What the person sees | What the system does |
| --- | --- | --- |
| Too big, wrong type, macros, duplicate | The reason and the next step | Stores nothing |
| Locked PDF | Asks for the password | Stores nothing until it is unlocked and scanned |
| Wrong password | Try again, with tries left | Never logs the attempt's contents |
| Bucket unavailable | Uploads are paused, try again shortly | Stores nothing, retries reading later, alerts |
| Virus found | The file was stopped by the scan | Stores nothing, logs the hash |
| Scanner down | Uploads are paused, try again shortly | Refuses every upload and alerts |
| Storage limit reached | Storage is full, remove old packs | Refuses uploads. Quotations still work |
| File can't be read | This file couldn't be read, enter its values yourself | Marks the file failed and continues |
| Unsupported PVsyst version | Which version, and what is supported | Files it and reads nothing |
| Values disagree | Each value with its source | Blocks pricing |
| No price for a part | The model that has no price | Blocks the draft |
| No approved commercial rules | Price only, no incentive or savings | Still allows the quotation |
| Someone else changed the draft | Reload and review again | Refuses the approval |
| Unexpected fault | Something went wrong, with a reference | Logs it without client details |

## 13. Security and privacy

- PDF passwords are used once, in memory, and never written anywhere.
- Uploads need the installer's key. Files are never served back as web pages, only as downloads with a fixed type.
- Client links carry a long random token, can be withdrawn, and are kept out of search engines.
- Logs hold ids and reasons, never document text, client names or prices.
- Design and quotation history can't be edited, so a dispute can be traced.
- The repo is **public**. No real document, proposal or rate card may be committed. Test files are made up and say so.

## 14. Deployment impact

**The virus scanner changes the size we need.** ClamAV recommends at least 3 GB of memory for itself, and more when other programs share the server. The 2 GB instance proposed
earlier is too small.

| | Earlier proposal | Now |
| --- | --- | --- |
| Instance | 2 GB, US$12 a month | **4 GB, US$24 a month** |
| Bucket | none | 100 GB, US$3 a month |
| Snapshots | about US$3 | about US$3 to 4 |
| **Total** | about US$15 | **about US$30 to 31 a month** |

These are before tax and still need checking in the ca-central-1 console. **Nothing is launched or paid for.** This needs Kurian's approval through Nova. Even 4 GB is close to the limit, so memory must be
measured with the full signature set before the first customer. Extra packages: `clamav-daemon`, `clamav-freshclam`, `tesseract-ocr`, `fonts-dejavu-core`.

## 15. Tests before merge

| Area | Must pass |
| --- | --- |
| PVsyst | Every field on versions 7 and 8, scrambled text order, several sub-arrays, scans, wrong units, other versions |
| **Real reports** | At least 10 real PVsyst reports, kept out of the repo. **No accuracy claim before this** |
| Never guessed | Remove each value in turn; it must come back missing |
| SLD rule | An SLD value alone never reaches pricing |
| Pricing | The worked example to the cent, plus properties: no negative lines, total = parts, same input gives same output |
| Approval | Each blocking reason, a changed draft, two approvals at once |
| Isolation | One installer can't see another's packs, files, rate cards or quotations |
| Intake | A real ClamAV service with a test signature, scanner down, zip bomb, disguised file |
| Worker | Crash in the middle, two workers, a file that never finishes, **a file that tries to reach the network** |
| Bucket | Bucket down, row fails after storing, sweep, expiry, one installer asking for another's file |
| Locked PDFs | Right and wrong passwords, a virus inside a locked file, and a search of logs and database for the password |
| Migration | Empty database and one with widget data |

## 16. Still needed

| # | Question | Who |
| --- | --- | --- |
| 1 | The contract v2.0.0 file and the staging addendum, as text or in the repo | Nova or Chip |
| 2 | Is `per_w_cad` all-in, and what unit is `battery`? | Chip |
| 3 | No model, $0 per job? | Nova |
| 4 | OCR for scanned PVsyst pages and images only? | Nova |
| 5 | 4 GB instance and 100 GB bucket, about US$30 to 31 a month before tax | Kurian, through Nova |
| 6 | Who checks and approves commercial rules | Kurian, through Nova |
| 7 | Delete source files after 90 days? | Kurian or Nova |
| 8 | Where 10 real PVsyst reports will come from | Linda |
| 9 | Should the repo stay public? | Kurian, through Nova |
