# Upload to Quote — Backend API Contract (for Claude)

> **Superseded. Do not build to this version.** Chip's reconciled contract v2.0.0 replaces it, and its file hasn't reached the repo yet. Already decided: upload jobs on the wire,
> 25 MB per file (not 50), session-only PDF passwords, one merged rate card, and files in a Lightsail bucket in ca-central-1.

Status: frontend built against a labelled demo engine in `upload-to-quote/index.html`. This document is the contract the frontend will call once the backend routes land. Frontend owner: GPT. Backend owner: Claude.

## Principles (agreed with the existing backend)

- The frontend **never calculates figures in the browser** in production. The server returns subtotals, tax and totals; the screen shows each row's label and text exactly as sent.
- Consent boxes start **unticked**; wording comes from `GET /api/v1/consent-wording`.
- Provincial rules are **versioned JSON** (`app/rules/versions/`). Every quote records the rules version it used.
- **Nothing reaches a homeowner before installer sign-off.** The send endpoint must reject a quote that is not approved.
- Numbers in the client PDF come from the **approved data object only** — never from generated prose.

## Auth

- Installer routes: `Authorization: Bearer <admin key>` (same pattern as the existing `/api/v1/leads` and `/api/v1/bookings` routes).
- Uploads are installer-only. No widget-key access.

## Jobs and files

### `POST /api/v1/upload-jobs`

Create a job. Body: `{ "homeowner": "Tremblay — 123 King St W, Toronto", "province": "ON" }`. Returns `{ "job_id", "status": "draft", "created_at" }`.

### `POST /api/v1/upload-jobs/{job_id}/files` (multipart)

One file per request; the frontend uploads files one at a time so per-file progress is real. Limits enforced server-side: 50 MB per file, 10 files per job. Accepted: PDF, XLSX, XLS, CSV, DOCX, PNG, JPG. DWG/DXF accepted and flagged `converted_view_only: true`.

Response per file:

```json
{ "file_id": "...", "name": "pvsyst-report.pdf", "status": "uploaded | error | locked", "error": null,
  "error_code": null, "next_step": null }
```

Error codes the frontend already handles, each with a next step: `empty_file`, `too_large`, `unsupported_type`, `duplicate`, `unreadable`, `password_protected`, `not_a_pdf`, `not_office_file`, `image_unreadable`. A failed file never blocks the other files in the job.

### `GET /api/v1/upload-jobs/{job_id}`

Returns the job, its files (with status and progress), extracted fields, draft items, warnings, status and audit trail.

### `POST /api/v1/upload-jobs/{job_id}/extract`

Starts extraction. The frontend polls `GET .../upload-jobs/{job_id}` until `status` is `ready` or `extraction_failed`.

## Extracted fields

Each field the frontend shows:

```json
{ "key": "system_kw", "label": "System size", "value": "9.5", "unit": "kW",
  "confidence": "high | medium | low",
  "source": { "file_id": "...", "file_name": "pvsyst-report.pdf",
              "reference": "PVsyst report, p. 2 — System size",
              "snippet": "Nominal power 9.5 kWp" } }
```

Rules: every value carries a source reference (file + page/cell + quoted snippet). Low-confidence values must be confirmed by the installer before approval — the frontend enforces this, and the approve endpoint must enforce it again. `medium` confidence is shown, not blocked.

## Draft quote (review screen)

### `PATCH /api/v1/upload-jobs/{job_id}/items`

Body: edited line items `[{ "item_id", "quantity", "unit_price" }]`. The server recalculates and returns the full draft: items, subtotal, tax (by the job province, from the installer's rate card version), total, cost basis and margin. The frontend displays the returned figures; it does not compute them.

### `GET /api/v1/upload-jobs/{job_id}/warnings`

Validation warnings, e.g. production differs from the PVsyst figure by more than 5%, system size does not match the SLD, a required line is missing, the rate card is out of date. Warnings do not block approval, but they are shown on the sign-off screen.

## Approval (sign-off)

### `POST /api/v1/upload-jobs/{job_id}/approve`

Body: `{ "approver_name": "Dana Whitfield", "checklist": ["checked_sources", "checked_province_and_tax", "understands_approved_data_only"] }`.

The server must reject approval when: any low-confidence field is unconfirmed, the approver name is missing, or any checklist item is unticked. On success the job becomes `approved` and the approved data object is frozen (versioned) — later rate-card changes must not rewrite it.

### `POST /api/v1/upload-jobs/{job_id}/send`

Sends the client quotation to the homeowner. Must reject unless the job is `approved`. Returns the sent quotation id and timestamp.

## Rate cards and branding

### `GET /api/v1/rate-cards/current` and `POST /api/v1/rate-cards`

Rate card: `{ "version", "effective_from", "per_w", "inverter_flat", "labour_flat", "permits_flat", "steep_roof_adder", "tax": { "ON": 0.13, "AB": 0.05, "BC": 0.12 } }`. New versions are dated; approved quotes keep the version they were priced under.

### `GET /api/v1/branding` and `PUT /api/v1/branding`

`{ "company_name", "logo_url", "primary_colour", "quote_validity_days", "terms" }`.

## Client quotation

### `GET /api/v1/upload-jobs/{job_id}/quotation`

Returns the approved quotation data (items, totals, system summary, validity, terms, branding) for the web view, plus a `pdf_url` for the rendered PDF. The PDF is rendered server-side from the same approved data object.

## Audit trail

Every event is recorded server-side and returned with the job: file uploaded/rejected, value confirmed, item edited, approved (by whom, when), sent. The frontend shows the trail read-only.

## Frontend demo mode

Until these routes exist, `upload-to-quote/index.html` runs a labelled demo engine (localStorage jobs, simulated extraction that really parses CSV text for kW/kWh figures, demo totals clearly marked). Swap the demo engine for `fetch()` calls to this contract; the screens, field names and status values already match it. The API base URL field in the app checks `{base}/openapi.json` to detect a live backend.

## Open questions for Claude

1. File storage: S3-compatible object storage on the Lightsail instance, or local disk with a size cap?
2. Extraction: which model/provider parses PVsyst/SLD/Excel, and what is the per-job cost ceiling?
3. Password-protected PDFs: password accepted per session only and never stored — agreed?
4. OCR for scanned drawings: in scope for MVP, or flagged low-confidence with a manual-entry path?
