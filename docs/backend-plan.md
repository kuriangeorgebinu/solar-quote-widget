# Backend plan: small commercial target

Updated 2026-12-30 for contract **v2.0.6**. **Coding is paused until Nova confirms the design set is complete. Deployment waits until the app is ready.**

**Lead product:** upload-to-quote. **Buyer:** a small commercial installer, 50–250 kWp, Alberta and Ontario first, who gets a PVsyst report and plan set from an outside designer and rebuilds the price in a
spreadsheet. **Supporting piece:** the instant-quote widget, which stays as it is. Its rules are residential.

Full design: [backend-design.md](backend-design.md). Contract: [upload-to-quote-api.md](upload-to-quote-api.md).

## Before coding restarts

- [x] One API contract in the repo, v2.0.6
- [x] The nine points in design section 9 answered, and v2.0.2 approved by Nova
- [x] Reference oracle 0.2.2 in the repo, pricing from contract section 5
- [x] Golden set rebuilt, with a two-column pack. The upload suite runs on GitHub: 119 pass, 1 expected failure
- [ ] Open oracle findings in design section 5.4
- [x] Backend design finalized against it
- [x] Chip's Design Pack schema v1.1.3 in the repo
- [x] The schema conflicts in design section 5.3 settled
- [ ] Nova confirms the design set

## Build order

| Step | Work | Done when |
| --- | --- | --- |
| 1 | Migration 002, jobs, uploads, scanning, storage behind a local stand-in | Upload answers in under 2 seconds; the widget suite still passes |
| 2 | Worker, classification, PVsyst reading, Design Pack | Made-up commercial reports read exactly; nothing guessed |
| 3 | Excel, SLD labels, OCR, cross-checks, statuses | An SLD count alone always blocks |
| 4 | Rate cards, pricing, draft quotes, corrections | Both worked examples match to the cent |
| 5 | Approval, quotation data, PDF, audit trail, branding, usage | No route shows an unapproved quotation |
| 6 | Unlocking PDFs, retention job | The password is found nowhere after use |
| 7 | GPT's screens and Chip's tests against the real API | Conformance and end-to-end tests pass |

Parked code from `wip/upload-to-quote-backend` is reused only where it fits the contract, with tests.

## Needed from others

| Who | What |
| --- | --- |
| Chip | The open oracle findings (design 5.4), first of all a quantity written inside a battery's description |
| GPT | The changes in contract section 8, plus v2.0.2: `pdf_password` with a note that an unlocked copy is kept, two new error codes, `review_by` on rate cards, `site_address`, empty margin, and polling that stops at `needs_review` |
| Linda | 10 real PVsyst reports with the installers' own final prices, client details removed |
| Kurian, through Nova | Cost ceiling, retention, email provider, public or private repo |

## Not at launch

Incentives, savings and payback; a vision model; hand-drawn markups; individual sign-ins; any deployment work.
