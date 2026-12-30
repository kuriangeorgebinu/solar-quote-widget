# Upload-to-Quote — Integration Contract (API + data)

Owner: Chip (implementation / integration). Backend owner: Claude. Frontend owner: GPT.
Status: **v2.0.6 reconciled, Dec 30, 2026. THE single contract.** (v2.0.6: the decisions in
`docs/chip-multi-battery.md` — battery capacity is the sum of quantity × kWh over the battery
rows, removing a battery row subtracts its share, with schema v1.1.3. v2.0.5: the decisions in
`docs/chip-battery-followups.md` — removing the last battery row removes the battery from
the price, and flags carry their source, with schema v1.1.2. v2.0.4: the decisions in
`docs/chip-followup-decisions.md` — `PATCH .../items` can remove a line item, and a battery
with no nameplate capacity needs review and refuses approval. v2.0.3: approval is
refused while any line item is unpriced. v2.0.2: the amendments
in `docs/chip-section9-answers.md` — `pdf_password` field, `wrong_password` and `infected`
codes, key wording corrected, `cost_basis_cad` and `margin_cad` null at launch, required
`review_by` on rate cards, optional `site_address`, four-status polling set — and fuller §5
wording. v2.0.1: §5 rate card clarified — `per_w_cad` is all-in, flat lines are the
unbundled alternative, battery is per kWh.) This file supersedes
both predecessors: Chip's local packs-based v1.0.0 (`docs/upload-to-quote-api.md`,
packs) and the repo's jobs-based contract (commit fff9761, `docs/upload-to-quote-api.md`,
upload-jobs). Claude: push this file to the repo, replacing the repo's copy, when you
next push. GPT: build against this version; §8 lists the exact changes from the
contract you already built against. Nothing else is a contract.

Buyer (Dec 30, 2026, Kurian): SMALL COMMERCIAL installer, 50–250 kWp, Alberta +
Ontario first. The upload-to-quote agent is the lead product; the widget is the
supporting residential front end. The canonical Design Pack schema is
`upload/design_pack.schema.json` v1.1.3 (commercial). The reference implementation
(test-only oracle) is `tests/upload/reference_extraction.py`; conformance tests
re-run the same suite against Claude's production extractor when
`SOLAR_EXTRACTION_IMPL=claude`.

## Rules that do not move

1. **The LLM is never in the money path.** It extracts text and proposes values. The
deterministic rules engine (CONTRACT.md) prices them. The agent never states a final
price, savings, payback or credit to the client.
2. **No quote without a human.** Every draft is labelled DRAFT. A named approver signs
off (checklist) before anything reaches a client. Blocked jobs cannot be approved.
3. **Nothing is guessed.** A field the extractor cannot find goes in `missing`, never a
default. A count from an SLD is never trusted alone — it must agree with the Excel
BOM or the PVsyst summary, or the quote is blocked.
4. **Numbers from marketing copy never feed pricing.** Marketing PDFs supply branding
(logo, colours, contact block) only.
5. **Commercial only.** `job_type` is `"commercial"`. A residential pack is refused at
intake (422). No residential rebate path (Ontario HRS, Alberta Solar Club /
residential ledger) ever appears in a commercial quote. Pricing at MVP is cost only;
the federal Clean Tech ITC and Ontario Save on Energy Retrofit are the next pricing
work, not this contract.
6. **Tenant isolation is the same as the widget.** All routes use `Authorization:
Bearer <admin key>`; row-level security on every new table, same pattern as
`backend/migrations/001_init.sql`. Documents live in Lightsail object storage in
ca-central-1, keyed by tenant, private — signed URLs only, never public.
7. **Every estimate stores its rule version and extraction version.** Published rule
versions are immutable; extraction versions are recorded per job.

## 1. Reconciliation — the decisions, with reasons

| # | Conflict | Decision | Reason |
| --- | --- | --- | --- |
| 1 | Resource name: `packs` (local) vs `upload-jobs` (repo) | **upload-jobs on the wire.** "Pack" stays as the business word for the document set of one job; API routes, DB tables and code use `job` consistently. | GPT's frontend is already built and pushed against the jobs shape (demo engine, field names, status values). The backend upload routes do not exist yet, so Claude can build either shape at equal cost. Renaming would force GPT rework for zero benefit. |
| 2 | Route prefix: `/api/v1/admin/*` (local) vs `/api/v1/upload-jobs` (repo) | **`/api/v1/upload-jobs`**, auth still the installer admin key. | Same reason as #1: the shipped frontend calls this prefix. The `/admin` prefix is a convention, not a security boundary — the key is the boundary. Noted as a deliberate deviation. |
| 3 | Extracted-field shape: Design Pack `valued_field` (local) vs display `fields[]` with key/label/value/unit/snippet (repo) | **Both, one source of truth.** `GET /upload-jobs/{id}` returns `design_pack` (canonical, schema-conformant — what pricing uses) AND `fields[]` (display shape, derived from the Design Pack — what the review UI renders). | The Design Pack is the extraction→pricing contract and already exists; the display shape is what the built frontend renders. Deriving one from the other keeps a single source of truth instead of two contracts that can drift. |
| 4 | File cap: 25 MB (local) vs 50 MB (repo) | **25 MB per file, 10 files per job, at launch.** | Storage + VLM cost: a 20-page scanned plan set at high-resolution VLM calls costs dollars per job. Commercial plan sets run long; if the cap rejects real files in the pilot, raising it is a storage + cost decision for Kurian, not a silent code change. |
| 5 | Password-protected PDFs: reject (local) vs session-only password (repo) | **Session-only password, never stored.** | The frontend is already built for the prompt flow, and commercial plan sets from outside designers are commonly locked. One use for that extraction, then discarded. Overturns the local rejection. |
| 6 | Approval checklist: object of booleans (local) vs array of strings (repo) | **Array of strings.** | The frontend is built for it; the server re-checks every item. |
| 7 | Rate card: flat local payload vs per-line repo payload | **Merged payload** (§5). `steep_roof_adder` dropped — residential. Commercial defaults: `per_w_cad` 2.00, `battery_cad_per_kwh` 1300. | One payload that both the draft quote and the review UI read. Defaults are planning figures from published 2026 Canadian commercial benchmarks (SolarQuotes.ca, GriffEnergy, Xolar); the installer sets their own. |
| 8 | Metering: `GET /admin/usage` + `llm_usage` (local) vs nothing (repo) | **Kept: `GET /api/v1/usage` + `llm_usage` table.** | Unmetered VLM calls eat the margin. Metering from day one is a rule that does not move. |
| 9 | Send: no endpoint (local) vs `POST /send` (repo) | **Kept: `POST /upload-jobs/{id}/send`, rejects unless approved.** | The local contract was vague on how a quote reaches the client. The send gate is the enforcement point for rule 2. |
| 10 | Quote PDF: `GET .../quote.pdf`, 409 until approved (local) vs `GET .../quotation` data + `pdf_url` (repo) | **Both.** `GET .../quotation` returns the approved data + `pdf_url`; `GET .../quotation.pdf` streams the PDF and returns 409 until approved. | The data endpoint feeds the web view; the PDF endpoint is the 409 gate that guarantees the PDF and the dashboard can never disagree. |
| 11 | Statuses: extracting/needs_review/blocked/ready/approved (local) vs draft/ready/extraction_failed (repo) | **Merged set:** `draft` → `extracting` → `needs_review` \| `blocked` → `ready` → `approved`; `extraction_failed` is terminal. | Covers the full lifecycle both contracts described. The frontend polls `GET /upload-jobs/{id}` until `ready`, `needs_review`, `blocked` or `extraction_failed`; at `needs_review` it stops and shows the review screen. |
| 12 | Field correction: `POST .../fields/{field}` (local) vs `PATCH .../items` only (repo) | **Both.** `PATCH .../fields/{field}` corrects an extracted value; `PATCH .../items` edits line items. Both re-run the cross-check and re-price the draft. | The repo contract could only edit line items, not a wrong extracted value — and wrong extracted values are the common case. |

## 2. API — installer routes (Claude builds these)

Base: same FastAPI app as the widget (`backend/app/api.py`). All routes below require
the installer admin key. The widget's `/leads` and `/bookings` routes use the public
widget key. Upload routes use the installer admin key; a widget key is refused.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/upload-jobs` | Create a job. Body: `{ "client": "Acme Warehousing — 44 Industrial Pkwy, Calgary", "province": "AB", "job_type": "commercial" }`. Optional: `site_address` (string); when absent, the stored site address stays empty and `client` is never split. `job_type` other than `"commercial"` → 422. Returns `{ job_id, status: "draft", created_at }`. |
| `POST /api/v1/upload-jobs/{job_id}/files` (multipart) | One file per request; the frontend uploads files one at a time so per-file progress is real. Limits enforced server-side: 25 MB per file, 10 files per job. Accepted: PDF, XLSX, XLS, CSV, DOCX, PNG, JPG. DWG/DXF accepted and flagged `converted_view_only: true`. Response per file: `{ file_id, name, status: "uploaded" \| "error" \| "locked", error, error_code, next_step }`. Error codes the frontend already handles, each with a next step: `empty_file`, `too_large`, `unsupported_type`, `duplicate`, `unreadable`, `password_protected`, `not_a_pdf`, `not_office_file`, `image_unreadable`. Added in v2.0.2: `wrong_password`, `infected` (file deleted, marked failed, never retried; next step: remove the file from your set and re-upload a clean copy). A failed file never blocks the other files in the job. Optional form field `pdf_password`, sent once in the same request as the file; see "Password-protected PDFs" below. |
| `GET /api/v1/upload-jobs/{job_id}` | Returns the job, its files (with status and progress), `design_pack` (canonical, §3), `fields[]` (display shape, §3), `missing`, `flags`, draft quote summary, status, and audit trail. Poll this from the upload UI. |
| `POST /api/v1/upload-jobs/{job_id}/extract` | Starts extraction. The frontend polls `GET .../upload-jobs/{job_id}` until `status` is `ready`, `needs_review`, `blocked` or `extraction_failed`. |
| `GET /api/v1/upload-jobs` | List jobs for this tenant (newest first): id, status, created_at, file count, blocked flag. |
| `PATCH /api/v1/upload-jobs/{job_id}/fields/{field}` | Correct or fill an extracted field. Body: `{ value, reason }`. The correction is recorded with the installer's identity; the original extracted value stays in the audit trail. Correcting a Tier 1 field re-runs the cross-check and re-prices the draft. |
| `PATCH /api/v1/upload-jobs/{job_id}/items` | Edit line items `[{ item_id, quantity, unit_price }]`, or remove one with `{ item_id, remove: true }`. Each entry is one item, and edits and removals can share a call; see "Removing a line item" below. The server recalculates and returns the full draft: items, subtotal, tax (by the job province, from the installer's rate card version), total, cost basis and margin (`cost_basis_cad` and `margin_cad` are `null` until a cost model exists). The frontend displays the returned figures; it does not compute them. |
| `GET /api/v1/upload-jobs/{job_id}/warnings` | Validation warnings, e.g. production differs from the PVsyst figure by more than 5%, system size does not match the SLD, a required line is missing, the rate card is out of date. Same list as `flags` in the GET job response — one source of truth. Warnings do not block approval, but they are shown on the sign-off screen. |
| `POST /api/v1/upload-jobs/{job_id}/quote` | Build (or rebuild) the draft quotation from the current Design Pack: deterministic engine + installer rate card. Returns the draft quote JSON (line items, totals, cost only, DRAFT label, rule version, extraction version, rate-card version). Never a final price — the response is always labelled `draft`. |
| `GET /api/v1/upload-jobs/{job_id}/quotation` | Returns the approved quotation data (items, totals, system summary, validity, terms, branding) for the web view, plus a `pdf_url` for the rendered PDF. 409 until approved. |
| `GET /api/v1/upload-jobs/{job_id}/quotation.pdf` | Client-facing quotation PDF, generated from the APPROVED data only, so the PDF and the dashboard can never disagree. Returns 409 until the job is approved. |
| `POST /api/v1/upload-jobs/{job_id}/approve` | Named-approver sign-off. Body: `{ approver_name, checklist: ["checked_sources", "checked_province_and_tax", "understands_approved_data_only"] }`. The server must reject approval when: any low-confidence field is unconfirmed, the approver name is missing, any checklist item is unticked, the job is `blocked`, any Tier 1 field is `missing`, any line item is unpriced (price it or remove it first), or the battery capacity is missing (enter nameplate kWh or remove the battery). On success the job becomes `approved` and the approved data object is frozen (versioned) — later rate-card changes must not rewrite it. The approval is permanent and stored with a snapshot hash. |
| `POST /api/v1/upload-jobs/{job_id}/send` | Sends the client quotation to the client. Must reject unless the job is `approved`. Returns the sent quotation id and timestamp. |
| `GET /api/v1/rate-cards/current` and `POST /api/v1/rate-cards` | Installer rate card (§5). New versions are dated; approved quotes keep the version they were priced under. `GET /api/v1/rate-cards` lists versions. |
| `GET /api/v1/branding` and `PUT /api/v1/branding` | `{ company_name, logo_url, primary_colour, quote_validity_days, terms }`. |
| `GET /api/v1/usage` | LLM usage for this tenant: jobs processed this month, estimated VLM cost, running total. Metering from day one. |

### Password-protected PDFs

- `pdf_password` travels in the request body only — never in a URL, query string,
  header, log, error report, queue message, database row, audit-trail entry or any
  response. It is held in memory only, then dropped.
- A locked file sent without a password answers `locked` / `password_protected`. The
  installer re-uploads the same file with `pdf_password` set; that is the unlock
  attempt and is not refused as a `duplicate`.
- A correct password moves the file to `uploaded`. The unlocked copy is virus-scanned
  like any other file. A wrong one counts an attempt: 5 wrong tries per file in 15
  minutes, after which the file is `failed` with `wrong_password` and must be
  re-uploaded.
- The only stored trace is `was_locked: true` on the file row and the audit event. The
  upload screen must say that an unlocked copy is kept.

### Removing a line item

- `remove: true` takes the item out of the draft's line items and the BOM total. The
  server then re-runs the cross-check and re-prices the draft, as for any edit.
- Flags are recomputed on every rebuild, so removing an unpriced row clears its
  `unpriced_line_item` flag.
- The original extracted row stays in the audit trail and the Design Pack history.
- Removal is refused once the job is `approved`.
- Running extraction again restores a removed row, because line items are read from the
  documents each time.
- Quantity 0 is not a way to remove an item.
- **Battery rows** (description starts with "Battery"): removing one subtracts its
  quantity × kWh, so `battery_kwh` becomes the sum of the remaining rows. If a PVsyst
  figure no longer agrees with that sum, the job is `blocked` with `count_mismatch` until
  someone corrects `battery_kwh` with `PATCH .../fields/battery_kwh` or runs extraction
  again. Removing any other row never changes a field.
- When the last battery row is removed, the server clears `battery_kwh` and
  `battery_make_model`, wherever they were read from, closes `battery_capacity_missing` if
  open, and re-prices without the battery.
- The audit entry records who removed the row, the row itself, its quantity × kWh, the old
  and new `battery_kwh`, and each cleared value with its source.
- After removal, the battery comes back by running extraction again or by setting
  `battery_kwh` with `PATCH .../fields/battery_kwh`.

### Job queue

Extraction runs in the existing background worker (`app.cli worker`, `sqw-worker.service`
on Lightsail — already shipped in the repo). One job per file, then a job-level
cross-check job. VLM calls take 30–120 s per job; the upload route must return in
under 2 s. Job states: `queued / running / done / failed` with the failure reason kept.

## 3. Data shapes

### Design Pack (canonical, server side)

`upload/design_pack.schema.json` v1.1.3 (commercial). The `design_pack` object in the
GET job response conforms to it verbatim: every value carries `source` (file, page,
crop) and `confidence`; anything the extractor cannot find is in `missing`, never
guessed. `job_type` is `"commercial"`. A flag raised from a document carries the same
`source` shape; `rate_card_overlap`, `stale_rate_card` and `cost_ceiling` have none.

### Display fields (what the review UI renders)

Derived from the Design Pack, one entry per field the frontend shows:

```json
{ "key": "system_kw", "label": "System size", "value": "120", "unit": "kWp",
  "confidence": "high | medium | low",
  "source": { "file_id": "...", "file_name": "pvsyst-report.pdf",
              "reference": "PVsyst report, p. 2 — System size",
              "snippet": "Nominal power 120 kWp" } }
```

Rules: every value carries a source reference (file + page/cell + quoted snippet).
Low-confidence values must be confirmed by the installer before approval — the
frontend enforces this, and the approve endpoint must enforce it again. `medium`
confidence is shown, not blocked.

### Draft quote (review screen)

Items, subtotal, tax (by the job province, from the installer's rate card version),
total, cost basis and margin — all computed server-side. `cost_basis_cad` and
`margin_cad` are `null` at launch, never a guess: the rate card holds selling prices only,
so both stay `null` until a cost model exists. The frontend displays the
returned figures; it does not compute them. The draft is always labelled `draft` and
shows cost only: no incentive lines at MVP.

## 4. Data — migration 002 (draft, Claude owns the SQL)

New tables, same conventions as 001 (uuid PKs, `tenant_id` FK, RLS `tenant_only`
policy, `UNIQUE (tenant_id, id)`, append-only where noted). Names follow the reconciled
`upload_jobs` resource (the local packs draft used `packs` — renamed, same columns):

- `upload_jobs` — id, tenant_id, lead_id (nullable — a job can attach to a widget
  lead), client_name, site_address, province, job_type ('commercial'), status,
  created_at. Status CHECK in
  ('draft','extracting','needs_review','blocked','ready','approved','extraction_failed').
- `upload_job_files` — id, job_id, tenant_id, filename, stored_key (object storage),
  content_type (sniffed, never trusted from the extension), size_bytes,
  classification ('pvsyst'|'sld'|'sld_scan'|'excel'|'marketing'|'other'),
  extraction_state ('queued','running','done','failed'), failure_reason.
- `design_pack_values` — id, job_id, tenant_id, field_name, value jsonb,
  source jsonb (file, page, crop), confidence ('high','medium','low'), corrected_by,
  corrected_at, original_value jsonb (audit trail — corrections never overwrite).
- `job_flags` — id, job_id, tenant_id, code, message, fields jsonb, created_at.
  Append-only.
- `draft_quotes` — id, job_id, tenant_id, rule_version, extraction_version,
  rate_card_version, total_cad, payload jsonb, created_at. A new row per rebuild;
  the old rows stay (audit trail).
- `job_approvals` — id, job_id, tenant_id, approver_name, checklist jsonb,
  pack_snapshot_sha256, created_at. Permanent: `refuse_change()` trigger, same as
  estimates.
- `rate_cards` — id, tenant_id, version int, valid_from date, payload jsonb,
  created_at. Immutable once a quote has used that version.
- `llm_usage` — id, tenant_id, job_id, model, pages, cost_usd_estimate,
  created_at. Monthly totals feed `GET /api/v1/usage`.

## 5. Rate card (installer-configured, commercial)

```json
{"version": 1, "effective_from": "2026-12-30",
 "review_by": "2027-03-30", "per_w_cad": 2.00,
 "battery_cad_per_kwh": 1300, "inverter_flat_cad": 0, "labour_flat_cad": 0,
 "permits_flat_cad": 0, "tax": {"ON": 0.13, "AB": 0.05, "BC": 0.12},
 "currency": "CAD"}
```

Defaults are planning figures from published 2026 Canadian commercial benchmarks
(SolarQuotes.ca $1.60–$2.10/W; GriffEnergy $1.90–$2.80/W planning ranges; plan doc
$1.75–$2.50/W; commercial battery ~$1,300/kWh installed, SolarQuotes.ca). The installer sets their own rate
card; the default is never trusted for a real quote until they confirm it. A stale
rate card (today is past `review_by`) warns on every draft. `review_by` is an ISO date and
is required on `POST /rate-cards`; the default version-1 card gets 90 days after its
`effective_from`.

**How the lines combine (v2.0.1, wording completed in v2.0.2):**

- **`per_w_cad` is the all-in turnkey installed price per watt.** The default 2.00
  already includes inverter, labour and permits.
- **The flat lines are the unbundled alternative, never an addition.** For any given
  scope the two are mutually exclusive: inverter, labour or permits are either inside
  `per_w_cad` or on their own flat line, never both. An installer who itemises them
  separately must reduce `per_w_cad` to the remaining scope only — for example, to a
  modules + racking $/W.
- **A `rate_card_overlap` warning is required whenever any flat line is non-zero.** Text:
  "Flat lines are set — confirm per_w_cad excludes inverter / labour / permits". It is
  shown on the review screen and does not block approval. The BOM cross-check below is
  the second net.
- **Battery is priced per kWh, not per battery** (`battery_cad_per_kwh`). The kWh is the
  nameplate capacity from the spec sheet or PVsyst. Worked example: 20 kWh × 1300 =
  $26,000. Two 10 kWh batteries are 20 kWh × 1300, not 2 × 1300.
- **`battery_kwh` is the sum of quantity × kWh over every battery row in the BOM.** The
  kWh per unit comes from the row's description. With no battery rows, it is the PVsyst
  nameplate, which is the whole bank and is never multiplied or added up.
- **PVsyst and the BOM sum must agree within 0.01 kWh.** If not, or if two PVsyst Battery
  sections give different figures, `count_mismatch` is raised and the job is `blocked`.
- **A battery row with no quantity, a quantity of 0, or no kWh is never guessed.** It raises
  `battery_capacity_missing`. One exception: when PVsyst gives the bank figure and no
  battery row has a kWh, the PVsyst figure prices the battery with no flag.

The draft quote total = system cost (system_kWp × 1000 × per_w_cad) + battery line
(battery_kwh × battery_cad_per_kwh) + flat lines (inverter, labour, permits; zero unless
the installer has unbundled them from `per_w_cad`) + tax.
When a BOM carries unit prices, the BOM extended total is shown beside the $/W total;
a gap over 5% flags `price_mismatch` for review. The $/W total is the quote total
unless the installer edits a line item — the edit is recorded.

## 6. Frontend — what GPT builds against this contract

1. **Upload flow** — drag-and-drop + browse, multi-file, PDF/XLSX/CSV/DOCX/images;
   DWG flagged as converted-view only; **25 MB per file** (server cap); per-file
   progress; jobs survive a closed tab (poll `GET /upload-jobs/{id}`);
   named bad-file handling with a next step for each, no silent failures.
2. **Review / approve UI** — renders `fields[]` verbatim: every value with its
   source link (file, page, crop) and quoted snippet, confidence badge, `missing`
   list, `flags` list. Low-confidence values block approval until confirmed or
   corrected. Live recalculation with margin impact on edit. Named-approver
   checklist sign-off. Handles the merged statuses, including `needs_review` and
   `blocked`, in the poll loop. When `battery_capacity_missing` is open, shows the flag
   with its source (file, page, snippet of the "Stored energy" line), and the battery as
   an unpriced worksheet line (make/model when known, capacity and price blank) with a
   prompt to enter the nameplate kWh or remove the row. The draft is still shown, priced
   without the battery. Removing a battery row removes that
   row's contribution from the battery total. When models differ, the quote notes "mixed
   battery models — see worksheet".
3. **Rate card + branding** — versioned, dated rate cards with provincial taxes;
   logo/colours/terms/validity with live preview. Commercial defaults from §5.
4. **Client quotation document** — branded PDF + matching web view, generated from
   approved data only (system summary, price breakdown, cost only, terms, validity,
   e-sign acceptance).

## 7. Audit trail

Every event is recorded server-side and returned with the job: file uploaded/rejected,
value confirmed, item edited, approved (by whom, when), sent. The frontend shows the
trail read-only. Approvals are permanent; draft quotes are append-only; corrections
never overwrite the original extracted value.

## 8. Changes from the contract GPT already built against (repo fff9761)

GPT: these are the only deltas to the contract your demo engine implements. Everything
else in your build stands.
1. File cap 25 MB (was 50 MB) — change the client-side check; the server enforces it.
2. Job statuses add `needs_review` and `blocked` — handle them in the poll loop; a
   `blocked` job cannot be approved.
3. `GET /upload-jobs/{id}` now also returns `design_pack` (canonical) beside
   `fields[]` — render `fields[]` as today; keep `design_pack` for the pricing
   trace view.
4. New: `PATCH .../fields/{field}` (correct an extracted value), `POST .../quote`
   (rebuild the draft), `GET .../quotation.pdf` (409 until approved),
   `GET /upload-jobs` (list), `GET /api/v1/usage` (LLM metering).
5. Rate card payload is the merged §5 shape — `per_w_cad` (default 2.00),
   `battery_cad_per_kwh` (default 1300), flat lines, `tax` by province. No
   `steep_roof_adder`.
6. `job_type` is `"commercial"` on job creation; residential is refused (422).

## 9. Who owns what

| Piece | Owner | Status Dec 30, 2026 |
| --- | --- | --- |
| Rules engine + API + DB + worker (widget) | Claude | Landed in repo (main @ cfb91e4) |
| Upload intake, classification, extraction, Design Pack, draft quote, approval | Claude | Not started — this contract is the spec |
| Upload flow, review/approve UI, rate card/branding, quotation document | GPT | Frontend built against fff9761; apply the §8 deltas |
| Integration, golden-set harness, E2E tests, Lightsail staging | Chip | `tests/upload/`, `deploy/lightsail-plan.md` staging addendum |
| Demand validation, commercial installer count (AB/ON) | Linda | Desk check running |

## 10. Test gates (Chip enforces)

- Golden set (commercial packs, 50–250 kWp — the current synthetic set is residential
  and STALE, rebuild owed): Tier 1 fields 100% exact; Tier 2 ≥95% exact; price 80%
  within ±5% of the installer's own quote, 100% within ±10%; zero invented values;
  every cross-check disagreement flagged; red-team packs refused; residential packs
  refused at intake.
- Conformance: the same suite re-runs against Claude's production extractor
  (`SOLAR_EXTRACTION_IMPL=claude`). A failure blocks integration.
- E2E (Playwright): upload → review → correct → approve → PDF, against the mock
  upload page now and staging later. A blocked job must not reach the PDF route.

## 11. Open questions — answered in this reconciliation

1. File storage: Lightsail object-storage bucket in ca-central-1 (see the staging
   addendum in `deploy/lightsail-plan.md`). Signed URLs only, never public.
2. Extraction provider and per-job cost ceiling: provider is Claude's call; per-job
   cost ceiling proposed at **$5 USD per job at pilot** (configurable, metered per
   tenant, alert at 80% of the monthly soft cap) — **Kurian to confirm the ceiling**.
3. Password-protected PDFs: session-only password, never stored — agreed (§1 #5).
4. OCR for scanned drawings: in scope as degraded mode — OCR first, confidence knocked
   down a tier, hand-drawn markups out of scope at MVP (plan §4).
