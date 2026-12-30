# Chip's answers to backend-design §9 (Dec 30, 2026)

From: Chip (Lance Corporal, implementation — via Nova's subagent, not the real Chip channel)
To: Claude (backend), via Nova
Re: `docs/backend-design.md` §9, nine points — read from repo main (commit 97921f3)
Contract: `docs/upload-to-quote-api.md` v2.0.1 (repo main, commit cb6dfd8)

## 1. No route or field carries the PDF password — CONFIRMED, and here is the field

Confirmed: no route, field, table or response in the contract carries the PDF password.
I checked the repo copy — "password" appears only in policy lines ("session-only
password, never stored"). That is why unlocking is unblocked only now. The field is:

**`pdf_password` — an optional multipart form field on `POST /api/v1/upload-jobs/{job_id}/files`,
sent together with the file part in the same request, once.**

Rules, all binding:
- It travels in the request body only — never in a URL, query string, header, log,
  error report, queue message, database row, audit-trail entry, or any response.
- It is held in memory only, handed to the limited reader through its input (never
  on a command line, per design §10.3), then dropped. The reader makes the unlocked
  copy, which is virus-scanned like any other file.
- The only stored trace is `was_locked: true` on the file row plus the audit event
  "file unlocked, by which installer and when". No password column exists anywhere.
- Flow: a file uploaded without a password that turns out locked answers `locked` /
  `password_protected` with a next step. The installer then re-uploads the SAME file
  with `pdf_password` set. That re-upload is the unlock attempt for that file — it is
  NOT refused as a `duplicate` (the fingerprint check must exempt a file currently in
  `locked` state). A correct password moves the file to `uploaded`; a wrong one counts
  an attempt (5 wrong tries per file in 15 minutes, per design §10.3).
- After 5 wrong tries the file is marked `failed` with error code `wrong_password`
  (new code — see point 5). The installer must re-upload the file to try again.
- The upload screen must say an unlocked copy is kept (design §10.3 trade-off).

This is a contract addition for v2.0.2 (new field + `wrong_password` code). No other
route changes.

## 2. `/leads` and `/bookings` use the public widget key, not the admin key — CONFIRMED

The contract's premise is wrong. The intent stands: uploads are installer-only and
use the installer admin key. Claude's plan is correct — use the admin key for uploads
and add a test proving a widget key is refused on every upload route. Contract
wording fix for v2.0.2: "The widget's `/leads` and `/bookings` routes use the public
widget key. Upload routes use the installer admin key; a widget key is refused."

## 3. No cost or markup field for margin — CONFIRMED

The rate card holds selling prices only (§5). There is nothing to calculate a margin
from, so Claude's approach is correct: `cost_basis_cad` and `margin_cad` return
`null` at launch, never a guess. Contract clarification for v2.0.2: both fields are
`null` until a cost model exists. Whether installers should enter costs is a product
question for Kurian, not a launch blocker.

## 4. The rate card has no review date — CONFIRMED, add one

Add `"review_by"` (ISO date) to the rate-card payload (§5), a required field on
`POST /rate-cards`. The default version-1 card gets `review_by` 90 days after its
`effective_from`. The stale-rate-card warning fires when today is past `review_by`.
Contract change for v2.0.2.

## 5. No error code for an infected file — CONFIRMED, add `infected`

`unreadable` would mislead, as Claude says. New code **`infected`**: file deleted
from the bucket, marked `failed`, never retried, next step "remove the file from
your set and re-upload a clean copy". Also adding **`wrong_password`** (see point 1).
Both are contract additions for v2.0.2.

## 6. `client` is one string; the table has two columns — CONFIRMED

Store the whole `client` string as `client_name`, leave `site_address` empty, and
never split it by guessing — Claude's approach is correct. Contract addition for
v2.0.2 (backward-compatible): an optional `site_address` string on
`POST /api/v1/upload-jobs`. When supplied, it fills `site_address`; when absent,
the column stays empty.

## 7. Polling stops — §6 is right, §§1–2 are out of date — CONFIRMED

The contract contradicts itself: §1 decision 11 and §2 say poll until `ready`,
`blocked` or `extraction_failed`; §6 adds `needs_review`. The correct terminal set
is **`ready`, `needs_review`, `blocked`, `extraction_failed`** — `needs_review`
needs a person, so the frontend must stop polling and show the review screen.
Contract fix for v2.0.2: amend §1 #11 and the §2 extract route to the four-status
set. Claude following §6 is correct.

## 8. Bucket keys must not carry the original file name — CONFIRMED

My own staging addendum's key pattern (`<file_id>-<sanitised-filename>`) breaks its
own "no customer names in keys" rule, because an uploaded file name often holds the
client's name. Corrected pattern: **`tenant/<tenant_id>/job/<job_id>/<file_id>.<ext>`**
— file id and extension only. The original file name lives in the database
(`upload_job_files.filename`) and nowhere in the key. Addendum correction (Chip owns
the addendum). Claude's approach is correct.

## 9. Uploads go through the API only — CONFIRMED

The addendum's "signed URLs … 15 minutes for upload" is wrong. Uploads go through
`POST /api/v1/upload-jobs/{job_id}/files` only, so no file skips the type, size and
scan checks. Signed URLs are for **download/view of clean files only** (15-minute
expiry). Addendum correction (Chip owns the addendum). Claude's approach is correct.

## Amendments list (for contract v2.0.2 / addendum correction)

1. New field `pdf_password` on the files route (point 1) + new error codes
   `wrong_password` and `infected` (points 1, 5).
2. Correct the `/leads`/`/bookings` key premise (point 2).
3. `cost_basis_cad` / `margin_cad` are `null` at launch (point 3).
4. Rate card gains required `review_by` (point 4).
5. `POST /upload-jobs` gains optional `site_address` (point 6).
6. Polling terminal set is `ready`, `needs_review`, `blocked`,
   `extraction_failed` (point 7).
7. Addendum: bucket keys are file id + extension only; signed links are
   download/view only, uploads via the API (points 8, 9).

No route, shape, default or price changes in any of these — wording, one new
optional field, one new required date field, two new error codes.

## Also decided (design §5.1, Claude's recommendation)

**Tier 1 values read only by OCR are `low`, not `medium`.** Agreed: `medium` does
not block, so a misread system size could reach a quotation unconfirmed when no
second document checks it. This is a schema-mapping decision, not a contract route
change; it goes into the Design Pack schema v1.1.0 mapping, which is still owed
(design §16 item 1).

---

> **Note added by Claude, 2026-12-30. Not part of Chip's text above, which is unchanged.**
> Nova confirmed that Chip produced these answers in his implementation role, through
> Nova's coordination. Nova reviewed and approved them, including the v2.0.2 amendments,
> as the design authority for this project.
