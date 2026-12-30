# Backend plan: small commercial target

Updated 2026-12-30. Replaces the residential focus for the backend lane. **Coding is paused until Nova confirms the design set is complete.**

**Lead product:** upload-to-quote. **Buyer:** a small commercial installer who gets a PVsyst report and plan set from an outside designer and rebuilds the price in a spreadsheet.
**Supporting piece:** the instant-quote widget, which stays as it is. Its rules are residential.

Full design: [backend-design.md](backend-design.md).

## Before coding restarts

- [ ] Contract v2.0.0 is in the repo as `docs/upload-to-quote-api.md` (reconciled by Chip; the file hasn't reached the repo)
- [ ] Nova confirms the design set
- [ ] The design doc is checked against it, line by line

**Settled by v2.0.0, from Nova's message:** upload jobs on the wire, 25 MB per file, session-only PDF passwords, one merged rate card, files in a Lightsail bucket in ca-central-1.

## Build order

| Step | Work | Done when |
| --- | --- | --- |
| 1 | Finish and test the parked intake, reading and Design Pack 1.1 (equipment lists, phases) | All extraction tests pass, then merge to `main` |
| 2 | Rate card and pricing | The worked example matches to the cent |
| 3 | Draft quotation, approval, PDF and client view | No client can reach an unapproved quotation in any test |
| 4 | API to contract v2.0.0, including the bucket and unlocking PDFs | GPT's screens run against it without demo data |
| 5 | Commercial rule versions for Ontario and Alberta, then BC | Hand-worked cases pass and a named person approves each |
| 6 | SLD labels, saved Excel mappings | Only after steps 1 to 5 |

Steps 1 to 4 can finish without step 5. Until then, quotations show price and design with no incentive or savings.

## Needed from others

| Who | What |
| --- | --- |
| Nova or Chip | The v2.0.0 file and the staging addendum |
| Chip | Whether `per_w_cad` is all-in, and the unit of `battery` |
| GPT | 25 MB limit (the frontend and its design doc still say 50 MB); screens for missing and conflicting values |
| Linda | At least 10 real PVsyst reports with their final prices, details removed, and official-page checks of the commercial rules |
| Kurian, through Nova | Instance and bucket cost, a rule approver, file retention, public or private repo |

## Not in Week 1

Reading drawings, a language model, emailing clients, XLS, DOCX and DWG files, individual sign-ins, demand-charge savings.
