# Lightsail plan

> **Design artifact only. Deployment is on hold** (Kurian, December 30, 2026): the app comes first. Nothing here is a build step, and nothing has been created.
>
> Chip's base plan, which the addendum calls "the base plan above", hasn't reached this repo. The addendum below is his text with two corrections, to
> bucket keys and signed links, from points 8 and 9 of [the section 9 answers](../docs/chip-section9-answers.md). It cites contract v2.0.0; the current contract is v2.0.4.

## Addendum — Upload-to-Quote staging (Dec 30, 2026; Chip, implementation)
Status: PLAN ONLY. Nothing has been created. Nothing bills yet. This addendum covers
only what the upload-to-quote module adds on top of the base plan above. Buyer: small
commercial installers, 50–250 kWp. The reconciled API contract is
`docs/upload-to-quote-api.md` v2.0.0; the canonical Design Pack schema is
`upload/design_pack.schema.json` v1.1.0.

### Object-storage bucket for packs
- **Service:** Lightsail object storage, bucket in **ca-central-1** (same region as
  the instance and DB — pack data never leaves Canada). Two buckets:
  `sqw-packs-staging` and `sqw-packs-prod`. Verify bucket pricing in the console
  before creating (bucket + storage + requests are billed separately from the
  instance bundles above).
- **Keys:** `tenant/<tenant_id>/job/<job_id>/<file_id>.<ext>` — file id and extension
  only. Keys carry no customer names — customer name/address and the original file name
  live in the database, not in the object key.
- **Access:** private bucket, **signed URLs only**, for download/view of clean files
  only, short expiry (15 minutes). Uploads go through the API only, so no file skips the
  type, size and scan checks. No public access, no public URLs. The backend signs; the
  browser never holds bucket credentials.
- **Encryption:** bucket encryption at rest on. The $15 managed-DB tier has no data
  encryption per the pricing guides (see base plan) — the bucket is the one store
  that is encrypted at pilot scale; if Kurian wants the DB encrypted too, that is
  the $30 tier.
- **Contents:** source documents only (PVsyst PDFs, SLDs, Excel, images). Rendered
  crops and OCR text are derived data and live beside the source under the same
  job prefix. The client-facing quotation PDF is generated from the approved data
  object and is NOT stored in the bucket — it is rendered on demand.
- **Size planning:** 25 MB per file, 10 files per job → 250 MB max per job. At pilot
  scale (tens of jobs) storage is a few GB; growth is linear in jobs, so the bucket
  size is watched, not capped, at launch.

### Async extraction worker
- **Existing worker, extended:** extraction runs in the existing background worker
  (`app.cli worker`, `sqw-worker.service` on Lightsail — already shipped in the
  repo). One worker job per file, then one job-level cross-check job. VLM calls take
  30–120 s per job; the upload route returns in under 2 s and the frontend polls
  `GET /api/v1/upload-jobs/{id}`.
- **Retries:** a failed file job retries twice with backoff, then marks the file
  `failed` with the reason kept — a failed file never blocks the other files in
  the job. A job whose Tier 1 extraction fails is `extraction_failed` (terminal).
- **Scale at pilot:** one worker process on the same $12 instance as the API. If
  queue depth grows (jobs waiting > 10 minutes at pilot volume), the next step is
  a second worker on the same box, not a bigger box — decide from the queue metrics,
  not in advance.
- **Staging worker:** staging runs its own worker against the staging bucket and
  staging database, so a staging extraction can never touch production packs.

### LLM cost metering
- **Recorded per call:** every extraction call writes a row to `llm_usage`
  (tenant, job, model, pages, `cost_usd_estimate`). Monthly totals feed
  `GET /api/v1/usage`, which the installer dashboard shows.
- **Per-job cost ceiling (proposed, Kurian to confirm): $5 USD per job at pilot.**
  The ceiling is configurable per tenant. A job whose estimated VLM cost would
  exceed the ceiling stops extraction and flags `cost_ceiling` for the installer to
  confirm or split the pack — it never silently spends past the ceiling.
- **Monthly soft cap:** per-tenant monthly soft cap (default $100 USD at pilot,
  configurable). Alert at 80% of the cap, shown in the dashboard and in usage.
  The cap is soft: it alerts, it does not block a job mid-flight — a hard block
  mid-extraction would strand a paying installer's job.
- **Why metering is in the contract, not an afterthought:** a 20-page scanned
  commercial plan set at high-resolution VLM calls costs dollars per job, not
  cents, and commercial plan sets run longer than residential packs. Unmetered,
  one heavy job eats the margin on the whole month. The $149–249/mo price point
  has to absorb this cost or pass it through — that pricing decision is Kurian's,
  not engineering's, and it needs the metered numbers from the pilot to be real.

### Document retention
- **Proposed retention (Kurian to confirm): source documents are retained while
  the quote is active, plus 2 years after the quote is sent or expires, then
  deleted.** Deletion is tenant-scoped and removes the bucket objects and the
  extracted file content; the job metadata, approval record, snapshot hash and
  `llm_usage` rows are kept for audit and are never deleted.
- **Why 2 years:** a commercial quotation is a business record the installer may
  need to defend (warranty, interconnection, tax-credit paperwork). Shorter would
  strand them; longer is storage they pay for and personal data they hold.
- **Deletion is a job, not a manual step:** a nightly cleanup job deletes expired
  packs and logs each deletion. A deleted pack's job record stays, marked
  `documents_deleted`, so an installer asking about an old quote gets an answer,
  not a 404.
- **Data residency and privacy:** customer name and site address in a pack are
  personal information (PIPEDA). They live in ca-central-1 only — database,
  bucket and worker. The CDN (us-east-1, per the base plan) serves the static
  frontend only, never pack documents. No pack data is sent to any third party
  except the extraction provider (Claude's call, §11 of the contract), and only
  the document content needed for that extraction.

### Staging environment for the upload module
- **Staging:** separate **$7 micro instance** (1 GB RAM), Postgres on-instance
  (no managed DB on staging), staging bucket `sqw-packs-staging`, staging worker.
  Staging total: $7/mo + bucket usage. Staging never shares a database or a bucket
  with production.
- **Production:** Option A from the base plan ($12 instance + $15 managed DB +
  $2.50 CDN = $29.50 USD/mo) + bucket usage + LLM usage. Same box as the widget.
- **Staging deploy checklist (before any production deploy):** golden set green
  against staging; one end-to-end commercial pack (synthetic until real packs
  exist) through upload → extract → review → approve → PDF on staging; usage
  metering shows the job cost; retention cleanup job runs dry-run clean; signed
  URLs expire as configured; a residential pack is refused at intake (422) on
  staging.
- **Costs to confirm with Kurian before creating anything:** the $7 staging
  instance, the bucket pricing in ca-central-1, the $5/job cost ceiling, the
  2-year retention period. No payment method is added by anyone on the crew.
