# Backend design: upload-to-quote for small commercial installers

| | |
| --- | --- |
| Owner | Corporal Claude, backend |
| Date | 2026-12-30 |
| Status | Design, for Nova's gate check. **Feature coding is paused.** |
| Pending | [Section 9, the API](#9-api-pending-chips-reconciled-contract), waits for Chip's single contract |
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
  A --> F[(Private files on local disk)]
  A --> P[(Postgres)]
  W[Worker service] --> P
  W --> F
  W -->|one child process per file| R[Reader: no secrets, no database, limits]
  A --> Q[Pricing: rate card and rules engine]
  Q --> P
```

- **One Lightsail instance in ca-central-1, no Docker.** The API and the worker are the two system services we already have.
- **Nothing leaves the server.** Scanning, OCR, parsing and pricing all run locally.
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

1. **Size:** 25 MB per file and 10 files per pack, from Nova's brief. The final figures come from Chip's contract.
2. **Type:** the extension and the contents must agree. PDF, XLSX, PNG and JPEG in Week 1.
3. **Shape:** spreadsheets with macros or oversized zip contents are refused, and so are images over 60 megapixels.
4. **Virus scan:** ClamAV over a local socket. **If the scanner is down or unclear, the file is refused.** It is never let through unscanned.
5. **Duplicate:** the same contents twice in one pack are refused.
6. **Store:** under a name we generate. The uploaded name is only for display.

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

`system_kwp` against `system_kw` in the outward API is one of the conflicts Chip is settling. Internally the name keeps its unit, because a commercial job
has both a DC and an AC size and "kW" alone is ambiguous.

## 6. Data model and migration

### 6.1 Tables

| Table | Holds | Rules the database enforces |
| --- | --- | --- |
| `rate_cards` | One row per version | Never updated or deleted |
| `packs` | Client, site, province, status, current design, revision | Revision rises on every design change |
| `pack_files` | Name, type, size, hash, scan time, kind, result | Scan time required, 25 MB limit, no duplicate contents in a pack |
| `pack_edits` | Who changed which value, before and after | Never updated or deleted |
| `quotes` | Number, contents, content hash, versions used, status, approver | Contents can't change. No link without approval. Approval needs a name |

"Pack" is the internal table name. It doesn't decide the public name.

**Quote states:** `draft` → `approved`, `rejected` or `replaced`; `approved` → `withdrawn`. Nothing else is allowed, and the database refuses it.

Every table carries `tenant_id` with row-level security, and links between tables include the tenant, so a row can't point at another installer's data.

### 6.2 Migration `002`

- **Only adds.** No existing table, column or row is touched, so the widget keeps working during and after it.
- **One transaction,** behind the existing migration lock. It applies fully or not at all.
- **Forward only.** To undo it, restore the backup taken just before. The deploy step takes that backup.
- **Tested** on an empty database and on one holding widget data, then the full widget suite is run again.

**Changes needed to the parked version before it can merge**

1. Add `attempts` and `last_error` to `packs`. Today a file that always crashes the worker would be retried forever.
2. Add `purge_after` to `pack_files`, for retention.
3. Rename columns if Chip's contract needs it. This is cheap now, because the migration has never run on a real database.
4. Store the design schema version, so a 1.0 design is never read as 1.1.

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

> **For GPT and Chip:** the frontend's sample card has "Installed price ($/W DC)" **and** separate inverter, labour and permit lines. An installed price already
> includes those, so adding both counts them twice. The card needs either itemized lines or one all-in price per watt, never both. I recommend itemized,
> because that is what the installer's spreadsheet does today.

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

## 9. API: pending Chip's reconciled contract

**Nothing here is decided.** Chip owns merging the two versions into one. This design will be updated to match it, and neither shape is built until then.

| | Version A: packs | Version B: jobs |
| --- | --- | --- |
| Where | Chip's local copy. I have not seen it, so this column comes from Nova's message | [`docs/upload-to-quote-api.md`](upload-to-quote-api.md), written on the frontend side |
| **Main object** | `POST /api/v1/admin/packs` | `POST /api/v1/upload-jobs` |
| **File limit** | 25 MB | 50 MB |
| **Size field** | `system_kwp` | `system_kw` |
| **Framing** | Commercial | Homeowner. The frontend itself has since moved to commercial wording |

**Further differences in version B for Chip to settle**

| Topic | Version B says | Conflict |
| --- | --- | --- |
| File types | Also XLS, CSV, DOCX, DWG and DXF | Nova's brief: PDF, XLSX and images |
| Confidence | high, medium, low | The Design Pack has a status and a score. `missing` and `conflict` have no place in version B |
| Failed checks | Warnings never block approval | Sizes that don't add up must block |
| Approval | Name and checklist | Also needs the hash of the version seen, so a changed draft can't be approved by mistake |
| Sending | The server sends to the client | No email provider in Week 1 |
| Price edits | Unit prices can be edited on the draft | Fine for a person, if the rate-card price stays visible and the edit is logged |
| Rate card | Fixed fields with an installed price per watt | Counts costs twice. See section 7.2 |
| Connection check | Reads `/openapi.json` | Turned off in production. `/healthz` works |

**What the backend needs from any shape:** installer-only access to uploads, reading done in the background with a status to poll, a route to confirm a value, one list of what
blocks approval, approval tied to a content hash, and no client access before approval.

## 10. The four open questions

### 10.1 Where do files live?

**Recommendation: private local disk on the instance, with a cap.**

| Option | Cost | Trade-off |
| --- | --- | --- |
| **Local disk** | None beyond the instance | Simple and private. Lost with the disk unless snapshots are on |
| Object storage bucket in ca-central-1 | A new monthly charge, not priced yet | Survives the instance. Needs access keys and Kurian's approval |

- **Caps:** 2 GB per installer and 20 GB in total. A full pack is at most 250 MB. Uploads stop with a clear message before the disk fills, so the database is never starved.
- **Retention:** source files are deleted 90 days after the quotation is decided. The extracted values, sources and quotation stay. *Kurian or Nova to confirm the period.*
- **Main risk:** losing the disk. Daily snapshots cover it, with up to a day of loss.
- **Move to a bucket when** there is a second server or storage passes 20 GB. All file access goes through one small class, so this is a contained change.

### 10.2 Which model reads the documents, and what is the cost ceiling per job?

**Recommendation: no model. Ceiling: $0 per job.** PVsyst and Excel are read by fixed rules, and scans by local OCR.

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

**Recommendation: refuse them in Week 1, with a clear next step.** "This PDF is locked. Save an unlocked copy and upload that."

| Option | Trade-off |
| --- | --- |
| **Refuse** | One extra step for the installer. We never handle a password |
| Accept a password for the session | Smoother, but passwords can end up in logs or error reports, and the reader must receive one |

I agree with the "per session, never stored" idea if installers ask for it. It would be sent once, kept in memory only and never logged. The virus scan is also weaker on a locked file, so the
unlocked copy would have to be scanned again before reading.

### 10.4 Is OCR in scope?

**Recommendation: yes, for scanned PVsyst pages and images. Not for reading drawings.**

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
| Isolation | One child process per file, without secrets or database access |
| Limits per file | 180 seconds, 1.5 GB of memory, 64 MB of output, 100 pages |
| One bad file | Marked failed with a reason. The other files continue |
| Crash or restart | A pack left in `reading` for 45 minutes is queued again. The longest honest run is 30 minutes |
| Retries | **Two attempts,** then `failed` with a message. Not in the parked code yet |
| Read again | Safe to repeat. Confirmed values survive, unless the documents now disagree, which raises a conflict |
| Polling | Every 2 seconds for packs, 30 seconds for CRM deliveries |
| Watching | Log the age of the oldest queued pack. Alert at 10 minutes |

## 12. Errors

Every error says what happened and what to do next. Codes and response shape follow Chip's contract.

| Situation | What the person sees | What the system does |
| --- | --- | --- |
| Too big, wrong type, macros, duplicate, locked | The reason and the next step | Stores nothing |
| Virus found | The file was stopped by the scan | Stores nothing, logs the hash |
| Scanner down | Uploads are paused, try again shortly | Refuses every upload and alerts |
| Disk cap reached | Storage is full, remove old packs | Refuses uploads. Quotations still work |
| File can't be read | This file couldn't be read, enter its values yourself | Marks the file failed and continues |
| Unsupported PVsyst version | Which version, and what is supported | Files it and reads nothing |
| Values disagree | Each value with its source | Blocks pricing |
| No price for a part | The model that has no price | Blocks the draft |
| No approved commercial rules | Price only, no incentive or savings | Still allows the quotation |
| Someone else changed the draft | Reload and review again | Refuses the approval |
| Unexpected fault | Something went wrong, with a reference | Logs it without client details |

## 13. Security and privacy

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
| Snapshots | about US$3 | about US$3 to 4 |

Both are before tax and still need checking in the ca-central-1 console. **Nothing is launched or paid for.** This needs Kurian's approval through Nova. Even 4 GB is close to the limit, so memory must be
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
| Worker | Crash in the middle, two workers, a file that never finishes |
| Migration | Empty database and one with widget data |

## 16. Decisions still needed

| # | Question | Who |
| --- | --- | --- |
| 1 | One API contract | Chip |
| 2 | Instance size, US$24 a month | Kurian, through Nova |
| 3 | Who checks and approves commercial rules | Kurian, through Nova |
| 4 | Keep source files for 90 days? | Kurian or Nova |
| 5 | Itemized rate card, or one price per watt | GPT and Chip. I recommend itemized |
| 6 | Where 10 real PVsyst reports will come from | Linda |
| 7 | Should the repo stay public? | Kurian, through Nova |
