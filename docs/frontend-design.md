# Frontend Design — Upload to Quote (Small Commercial)

Status: design document, Dec 30, 2026. Owner: Corporal GPT (frontend). This document is the design set for the commercial upload-to-quote product. **No more feature code is written until Nova confirms this design set is complete.** The widget prototype in `prototype/` is untouched by this document.

## 1. Product and buyer

**Buyer:** a small commercial solar installer. The installer receives a PVsyst report and a plan set from an outside designer and today rebuilds the price in a spreadsheet. This product replaces that spreadsheet rebuild: upload the design package, review the drafted quotation, sign it off, and send a branded quotation to the client.

**Lead product:** Upload to Quote (upload → review and approval → client quotation). **Supporting piece:** the instant-quote widget for small residential installers (`prototype/index.html`), which feeds leads into the same installer workflow.

**Non-goals for this design:** residential ballpark sizing (that is the widget's job), automated sending without sign-off, and any standalone PVsyst-PDF converter (judged no-go as a standalone product on Dec 28, 2026).

## 2. Design principles

1. **Nothing reaches a client before a named human signs it off.** Approval is a deliberate, visible act, not a default.
2. **Every number shows its source.** A value the installer cannot trace to a page or cell is a value they cannot trust.
3. **The screen never invents precision.** Ranges, confidence and warnings are shown beside the figures they qualify.
4. **A bad file is a named problem with a next step**, never a silent failure and never a dead end for the rest of the job.
5. **The client document and the dashboard can never disagree.** Both are generated from the same approved data object.
6. **Figures are never calculated in the browser in production.** The server returns totals; the screen shows each row's label and text exactly as sent (per Claude's backend README).

## 3. Flows and job lifecycle

### 3.1 Happy path

1. Installer creates a job (client/facility name, province) and uploads the design package.
2. Extraction drafts the quotation; the installer reviews it in the worksheet.
3. The installer fixes low-confidence values and edits line items; totals update.
4. The installer signs off (name + checklist). The quotation is frozen as approved data.
5. The installer sends the branded client quotation and sees viewed/sent status.

### 3.2 Job states

| State | Meaning | What the installer can do |
|---|---|---|
| `draft` | Job created, no readable files yet | Upload, remove files, delete job |
| `uploading` | Files in flight | Wait; remove a file (cancels its upload) |
| `extracting` | Server is reading the package | Wait; the screen says how long it usually takes |
| `ready` | Draft quotation ready to review | Review, edit, approve |
| `approved` | Signed off; data frozen | View client quotation, send, view audit trail; no further edits without a new version |
| `sent` | Quotation sent to the client | View status; create a revised version if the client asks for changes |
| `extraction_failed` | Nothing usable was extracted | See which files failed and why; re-upload or replace them |

### 3.3 Failure paths

- A file fails (see §5) → the job continues with the good files; the failed file shows its reason and next step.
- All files fail → the job stays in `draft` with a clear summary and the extract button disabled.
- Extraction finds a value it cannot read → the value is marked low confidence and blocks approval until confirmed or corrected.
- The browser tab closes mid-job → the job list, its files, fields and audit trail are still there on return (job data is persisted); source files themselves are not stored in the browser, so the installer re-uploads a file to view the original again.

## 4. Screens

### 4.1 Screen 1 — Upload (`#view-upload`)

**Purpose:** get the design package into a job with the least friction and the most clarity about what happened to each file.

**Layout:** one card. Top: client/facility name (text) and province (select: Ontario, Alberta, British Columbia). Below: a large drag-and-drop zone with a Browse button. Below that: the file list, then the "Extract and draft quotation" button.

**Accepted files:** PDF, XLSX, XLS, CSV, DOCX, PNG, JPG. DWG/DXF accepted as a converted view only (the drawing is rendered, not natively read). Limits: 50 MB per file, 10 files per job.

**File row states:**

| State | Shows |
|---|---|
| `queued` | Name, size, type; waiting to upload |
| `uploading` | Progress bar with percent, updating live |
| `uploaded` | "Ready"; any note (e.g. DWG converted-view note) |
| `locked` | "Password-protected PDF" + a session-only password field and "Unlock and continue" button (the password is never stored) |
| `error` | The reason in plain language **and** the next step (see below), plus Remove |

**Named bad-file handling (each with a next step, no silent failures):**

| Problem | Message | Next step |
|---|---|---|
| Empty file | "Empty file" | Export it again from the original program and re-upload it |
| Over 50 MB | "Too large — X MB (limit 50 MB)" | Split the document or export at lower resolution |
| Unsupported type | "Unsupported file type — .ext" | Export as PDF, XLSX, CSV, DOCX or an image |
| Duplicate | "Duplicate — you already added this file" | No action; or remove the old file to replace it |
| Not a real PDF | "Not a real PDF" | Re-export it from the original program |
| Password-protected PDF | "Password-protected PDF" | Enter the password (session only, never stored) |
| Corrupt/unreadable | "Could not be read" / "Image could not be opened" | Re-save or re-export and upload the new copy |
| Not a readable Office file | "Not a readable Office file" | Re-save in Excel or Word |

**Validation that happens in the browser before upload:** file size, extension, emptiness, duplicates (name + size). **Validation that happens after the file arrives:** PDF header (`%PDF`) and encryption marker, Office zip header, image decodability. The extract button stays disabled until at least one file is `uploaded`.

**Commercial wording on this screen:** "Upload the design package"; "The PVsyst report and plan set from the outside designer — plus any other engineering documents. The agent reads the package and drafts the quotation you would otherwise rebuild in a spreadsheet." Example placeholder: "Maple Leaf Logistics — 420 Industrial Pkwy, Mississauga, ON".

### 4.2 Screen 2 — Review and approval (`#view-review`)

**Purpose:** let the estimator verify, fix and sign off the draft. This is the screen that earns or loses trust.

**Layout:** one card, in this order: job summary line (client, province, status) → extracted values → source panel → draft worksheet → totals → warnings → sign-off → audit trail.

**Extracted values.** Each value shows: label, value + unit, a confidence badge, a Source button, and — for low-confidence values — a "I checked this value" checkbox. Clicking Source opens the source panel with the file name, the exact location (e.g. "PVsyst report, p. 4 — Annual yield"), and the quoted snippet from the document.

**Confidence badges:** High (green) — read cleanly from the package; Medium (amber) — read, but confirm (e.g. production figure); Low (red) — unclear in the source (e.g. handwritten inverter block on the SLD). **Low-confidence values block approval** until the installer ticks "I checked this value" for each one.

**Commercial example data (demo engine):** system size 120–300 kW DC; modules 550 W commercial; estimated annual production from the provincial yield (Calgary 1,291, Edmonton 1,244, Toronto 1,163 kWh/kW); inverters "3 × 100 kW string inverters" (low confidence, from the SLD).

**Draft worksheet.** A table: line item | quantity (editable) | unit price (editable) | amount | confidence | source. Commercial line items: solar modules, string inverters, racking/wiring/balance of system, labour and installation, permits and engineering, interconnection and utility fees, structural engineering, crane and rigging, commissioning and monitoring. Every edit is written to the audit trail; totals recalculate live and the margin impact is shown (subtotal, tax, total, estimated margin and cost basis).

**Warnings (shown before sign-off, do not block approval):** production differs from the PVsyst figure by more than 5%; system size does not match the SLD; a required line is missing; the rate card is out of date. Commercial provincial notes: Ontario — Home Renovation Savings is a residential program, so the installer must confirm which commercial program or incentive applies; Alberta — settlement is on a dollar ledger, confirm the commercial export arrangement; BC — net metering closed to new customers July 1, 2026, confirm the commercial rate treatment.

**Sign-off.** Approver name (text, e.g. "Dana Whitfield, Estimator") plus three checklist items: (1) I checked the system size, equipment, prices and incentives against the design package; (2) I checked the provincial rule, the tax treatment and the program eligibility for this commercial job; (3) I understand the client quotation is generated from this approved data only. The Approve button stays disabled until every low-confidence value is confirmed, the name is entered and all three boxes are ticked. Approving freezes the data; the "Send to client" button is disabled until approval. The screen states, in plain language, that nothing has been sent yet.

**Audit trail.** A scrolling, read-only list of timestamped events: job created, files uploaded/rejected, values confirmed, quantities and prices changed, approved (by whom, when), sent. Every event is recorded server-side in production.

### 4.3 Screen 3 — Rate card and branding (`#view-rates`)

**Purpose:** let the installer set the prices the drafts are built from, and the look of what the client receives — once, then rarely.

**Rate card fields (commercial):** installed price ($/W DC); string inverter, 100 kW (each $); labour and installation (flat $); permits and engineering (flat $); roof access and safety adder ($); interconnection and utility fees (flat $); structural engineering (flat $); crane and rigging (flat $); commissioning and monitoring (flat $); effective date; tax by province (Ontario HST, Alberta GST, BC GST + PST).

**Versioning rule:** saving creates a new version with an effective date. Changing a card never rewrites a quote already approved under the old one. The screen always shows the current version and effective date.

**Branding fields:** company name, brand colour, logo upload (PNG/JPG), quote validity in days, terms and conditions. A live preview updates as settings change (company name in the brand colour, validity, $/W and rate-card version).

**Demo defaults:** $1.95/W DC, $8,500 per 100 kW inverter, $12,000 labour, $4,800 permits and engineering, $4,500 interconnection, $3,800 structural, $2,200 crane and rigging, $1,500 commissioning; taxes ON 13%, AB 5%, BC 12%.

### 4.4 Screen 4 — Client quotation (`#view-client`)

**Purpose:** the document the client sees. It is a view of the approved data, not a second draft.

**Before approval:** the screen shows only "Not approved yet. The client quotation appears here only after the installer signs the draft off in step 2. Nothing has been sent to the client."

**After approval:** a branded quotation card — company name in the brand colour, "Commercial solar quotation — [client/facility]", approved-by line, validity date, rules version, and the note "Prepared from the design package supplied by the client's outside designer". Body: system size in kW DC, estimated annual production (labelled an estimate), the itemised table (item, quantity, amount), subtotal, tax, total, terms, an acceptance signature block, and the status ("Approved — not yet sent" / "Sent to client"). A "Print / save as PDF" button prints only the quotation (print stylesheet hides the rest of the app).

**Generation rule:** the quotation is rendered from the approved data object only. The PDF and the web view can never disagree.

### 4.5 Supporting chrome

- **Header:** product name and the one-line promise ("Nothing reaches a client before sign-off").
- **Section navigation:** four buttons (1. Upload, 2. Review & approve, 3. Rate card & branding, 4. Client quotation) with `aria-pressed` on the active one.
- **Jobs list:** every job with its client name, status and file count; selecting a job restores its screen. A "+ New job" button.
- **Backend connection card:** API base URL field and a "Check connection" button that probes `{base}/openapi.json`. When no backend answers, the app says so plainly and runs in labelled demo mode (see §7).

## 5. Components

| Component | Behaviour and states |
|---|---|
| Drop zone | Drag-over highlight; keyboard operable (Enter/Space opens the file picker); accepts the file types in §4.1 |
| File row | Name, size, type, status, progress bar, error + next step, Remove; locked variant with password field |
| Progress bar | 0–100%, updates live per file; labelled for screen readers |
| Confidence badge | High (green) / Medium (amber) / Low (red); text, not colour alone |
| Source panel | File, exact location, quoted snippet; opens on demand, does not navigate away |
| Worksheet table | Editable quantity and unit-price inputs with labels; amount column; confidence and source per row |
| Totals block | Subtotal, tax, total, estimated margin and cost basis; labelled as demo totals until the backend returns them |
| Warning callout | Amber left border; "Check before approval" prefix |
| Sign-off checklist | Three checkboxes + approver name; Approve disabled with a reason in its title until complete |
| Audit trail | Scrollable, timestamped, read-only |
| Rate-card form | Two-column grid on desktop, one column on mobile; version line always visible |
| Live brand preview | Updates on every keystroke; shows name, validity, $/W and version |
| Client quotation card | Branded border in the installer's colour; print-only stylesheet |
| Buttons | Primary (green), secondary/ghost (white with green border), disabled (grey, with the reason available) |

## 6. Visual design

**Layout:** single-column app, content max-width 1060 px, cards 20 px padding, 16 px gaps. The worksheet and rate-card forms use a two-column grid that collapses to one column under 640 px. The client quotation is a bordered card, max 1060 px, printed alone.

**Colour:**

| Token | Value | Use | Contrast |
|---|---|---|---|
| `--green` | `#0b3d2e` | Header, primary text on white, active nav | 12.9:1 on white |
| `--green2` | `#146b4d` | Primary buttons | 7.0:1 on white |
| `--gold` | `#e8b33c` | Rule/warning accent border | Decorative only |
| `--ink` | `#14201a` | Body text | 15.9:1 on white |
| `--muted` | `#4c5a52` | Secondary text | 7.0:1 on white |
| `--line` | `#d8e0d9` | Borders | — |
| `--bg` | `#f4f7f4` | Page background | — |
| `--focus` | `#005fcc` | Focus outline | Visible on all backgrounds |
| `--red` | `#8a1f14` | Errors, low confidence | 8.0:1 on white |
| `--amber` | `#7a5b00` | Medium confidence, warnings | 7.2:1 on white |

All text meets WCAG 2.2 AA (4.5:1 for normal text). The installer's brand colour is used for the quotation heading and border only — never as the sole carrier of meaning, and never for body text without a contrast check.

**Type:** system stack (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`) — no web-font download, so the app stays fast on LTE. Scale: page title 1.15rem, card headings 1.2rem, body 1rem/1.5, fine print 0.85rem, badges 0.8rem. Numbers use `en-CA` formatting (`$123,456`).

**Mobile:** mobile-first. Drop zone and buttons are full-width touch targets (minimum 44 px); the worksheet table scrolls horizontally inside its card rather than breaking the layout; the rate-card grid collapses to one column; the floating patterns of the widget prototype are not reused here — this is a desktop-first estimator tool that must also work on a phone on a roof.

**Motion:** none decorative. Progress bars animate only because they report real progress. No spinners without a label and a time expectation ("usually takes under a minute").

**Empty states:** every screen has one — no jobs yet, no files yet, no values extracted yet, not approved yet — each naming what to do next.

## 7. What is already built (`upload-to-quote/index.html`)

A single self-contained, framework-free HTML file (279 lines, 35.9 KB, commit `701d551`) that implements this design end to end against a **clearly labelled demo engine**:

- All four screens and the supporting chrome in §4.5, with the states in §3.2 and §4.1.
- Upload: real `FileReader` validation (PDF header and `/Encrypt` marker, Office zip header, image decodability, CSV text kept for extraction) and simulated per-file progress; bad-file reasons and next steps exactly as specified in §4.1.
- Review: confidence badges, source panel, editable worksheet, live totals with margin, provincial warnings, low-confidence blocking, named-approver sign-off, audit trail.
- Rate card and branding: commercial fields, versioning on save, live preview.
- Client quotation: rendered from approved data only, print stylesheet for PDF.
- Jobs persisted in `localStorage` (`utq_jobs_v1`, rate card `utq_rate_v1`, branding `utq_brand_v1`); source files are not stored, and the app says so.
- API base URL field with a connection check against `{base}/openapi.json`.

**Demo-engine limits (to be replaced by the backend, not by more frontend code):** extraction is simulated (it genuinely parses CSV text for kW/kWh figures; other files get deterministic demo values seeded from the file name); totals and margin are computed in the browser and labelled as demo totals; there is no real file storage, no real email/SMS sending, and no authentication yet. The API contract for replacing the demo engine is `docs/upload-to-quote-api.md`.

## 8. Accessibility (WCAG 2.2 AA)

- Every input has a visible label; quantity and unit-price inputs have `aria-label`s naming their row.
- Focus is always visible (3 px `#005fcc` outline, 2 px offset).
- Colour is never the only signal: badges and states always include text.
- The drop zone is keyboard operable; the file list uses `aria-live="polite"` for progress and errors.
- The modal-free design avoids focus traps; the print stylesheet keeps the quotation readable on paper.
- Touch targets are at least 44 px; the layout works at 320 px width.
- Language is `en-CA`; the client quotation can be extended to French (bilingual EN/FR is a product requirement) — the strings are centralised enough to translate, but translation itself is out of scope for this design set.

## 9. What this design set does not cover (for Nova to confirm)

- Backend extraction quality and cost (Claude's lane; open questions in `docs/upload-to-quote-api.md`).
- File storage (object storage vs local disk) and retention.
- Authentication and multi-user installers (who can approve, who can only review).
- French client quotations.
- The widget's own design (unchanged in `prototype/`; its design is described in the repo README).

## 10. Design set checklist (for Nova's confirmation)

- [ ] Screens and flows (§3, §4) — complete.
- [ ] States for every screen (§3.2, §4.1) — complete.
- [ ] Components (§5) — complete.
- [ ] Visual design: layout, colour, type, mobile (§6) — complete.
- [ ] Accessibility (§8) — complete.
- [ ] Built work described as the design (§7) — complete.
- [ ] Commercial retarget applied throughout — complete.

No more feature code until Nova confirms this set.
## 11. Design updates — Dec 30, 2026 (Nova) — design only, not yet implemented

### 11.1 Remove control per worksheet row (review screen)

- Every row of the draft worksheet (§4.2) gets a Remove control, using the same pattern as the file-row Remove on the upload screen (§4.1): a ghost button labelled "Remove", placed at the end of the row.
- On click, the frontend sends `PATCH /api/v1/upload-jobs/{job_id}/items` with `{ item_id, remove: true }` and renders the draft the server returns — updated items, subtotal, tax, total and margin.
- No confirm dialog, consistent with file removal on the upload screen. The removal is written to the audit trail ("Removed line item: <label>").
- Removal is refused once the job is approved: after approval the worksheet is read-only and the Remove controls are not shown. The server must also refuse removal on an approved job.
- If the removed row was the last line, the worksheet shows its empty state and the totals show $0 until a line is added again; approval stays blocked until the draft is complete.

### 11.2 Battery-line display rule (review screen)

- When the flag `battery_capacity_missing` is open, it is shown in the flags list on the review screen (alongside the warnings in §4.2) with its source: the file, the page, and the snippet of the "Stored energy" line it came from.
- The battery is also shown as an unpriced worksheet line: make/model when known, capacity blank, price blank, amount blank — with the prompt "Enter the nameplate kWh or remove this row."
- The installer closes the flag in one of two ways: enter the nameplate kWh, which prices the line from the rate card's `battery_cad_per_kwh`, or remove the row with the Remove control in §11.1.
- Approval is refused while the flag is open: the Approve button stays disabled with the reason shown, and the server must refuse approval while `battery_capacity_missing` is open.
- Both rules in this section are design only. They are not yet implemented in `upload-to-quote/index.html` (see §7); implementation waits for Nova's confirmation of the design set.

Checklist for this update:

- [ ] Worksheet row Remove control (§11.1) — specified.
- [ ] Battery-line display rule (§11.2) — specified.
### Addition to §11.1 — battery row removal and price




- Removing a battery row subtracts that row's contribution (quantity × kWh) from the battery total and re-prices; removing the last battery row removes the battery from the price entirely.

## 12. Multi-battery design updates — Dec 30, 2026 (Nova) — design only, not yet implemented

Backend rule (contract v2.0.6 candidate, schema v1.1.3): `battery_kwh` is now the SUM of quantity × kWh across all battery rows.

### 12.1 Worksheet — multi-battery rows (review screen)

- Each battery row shows its own make/model, quantity, kWh each, and extended amount (quantity × kWh each × the rate card's `battery_cad_per_kwh`).
- A battery total line below the battery rows shows the summed kWh and the summed price. That summed kWh is `battery_kwh`.
- The total line is read-only: it is the sum of the rows, never typed in. Changing a row's quantity or kWh each re-prices the total.

### 12.2 Client quotation — mixed models

- The client quotation shows the total battery kWh and the total battery line (one line, one price).
- When the pack has more than one distinct battery model, the quotation notes "mixed battery models — see worksheet", and the worksheet rows carry each row's own make/model so the client can see exactly what is in the pack.
- The new Tier 2 `batteries` array `{make_model, kwh_each, quantity, source}` is only present for mixed models; single-model packs omit it. The quotation never lists per-model detail for a single-model pack.

### 12.3 Remove behaviour — battery rows

- As fixed in the §11.1 addition above: removing a battery row subtracts that row's contribution (quantity × kWh) from the battery total and re-prices; removing the last battery row removes the battery from the price entirely. The §11.1 line was checked against this rule and corrected to include "and re-prices".
- Removal uses the Remove control in §11.1 (`PATCH /api/v1/upload-jobs/{job_id}/items` with `{ item_id, remove: true }`), is recorded in the audit trail, and is refused once the job is approved.

### 12.4 Blocked state — count mismatch after a removal

- If, after a removal, the remaining rows disagree with the PVsyst bank figure, the pack is blocked: the review screen shows the `count_mismatch` flag with its source (file, page, snippet), and approval is refused while the pack is blocked (job status `blocked`, per contract v2.0.0 §8).
- The flag offers two fix paths: correct `battery_kwh` via `PATCH /fields`, or re-run extraction to restore the row. Either path clears the flag; the installer picks, the screen does not pick for them.

### 12.5 Flag display — missing-quantity variant of battery_capacity_missing

- §11.2 covers the missing-quantity variant as well as the missing-capacity variant. When a battery row has a per-unit capacity but no quantity, the flags list shows: "Battery row '<description>' has a per-unit capacity but no quantity — total battery capacity unknown. Enter the quantity or remove the row." — with its source shown (file, page, snippet of the line it came from).
- The battery row is shown as an unpriced worksheet line (make/model when known, kWh each shown, quantity blank, price blank) until the installer enters the quantity or removes the row (Remove control, §11.1).
- Approval is refused while the flag is open, as in §11.2.

Checklist for this update:

- [ ] Multi-battery worksheet rows and total line (§12.1) — specified.
- [ ] Client quotation mixed-model note and Tier 2 batteries array (§12.2) — specified.
- [ ] Remove behaviour checked and fixed in §11.1 (§12.3) — specified.
- [ ] Blocked state with count_mismatch flag and two fix paths (§12.4) — specified.
- [ ] Missing-quantity flag variant confirmed in §11.2 (§12.5) — specified.
