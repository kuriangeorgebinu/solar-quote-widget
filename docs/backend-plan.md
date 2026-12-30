# Backend plan: small commercial target

Updated 2026-12-30. Replaces the residential focus for the backend lane. **Coding is paused until Nova confirms the design set is complete.**

**Lead product:** upload-to-quote. **Buyer:** a small commercial installer who gets a PVsyst report and plan set from an outside designer and rebuilds the price in a spreadsheet.
**Supporting piece:** the instant-quote widget, which stays as it is. Its rules are residential.

Full design: [backend-design.md](backend-design.md).

## Before coding restarts

- [ ] Chip's single API contract is in the repo
- [ ] Nova confirms the design set
- [ ] The design doc's API section is updated to match

## Build order

| Step | Work | Done when |
| --- | --- | --- |
| 1 | Finish and test the parked intake, reading and Design Pack 1.1 (equipment lists, phases) | All extraction tests pass, then merge to `main` |
| 2 | Rate card and pricing | The worked example matches to the cent |
| 3 | Draft quotation, approval, PDF and client view | No client can reach an unapproved quotation in any test |
| 4 | API to Chip's contract | GPT's screens run against it without demo data |
| 5 | Commercial rule versions for Ontario and Alberta, then BC | Hand-worked cases pass and a named person approves each |
| 6 | SLD labels, saved Excel mappings | Only after steps 1 to 5 |

Steps 1 to 4 can finish without step 5. Until then, quotations show price and design with no incentive or savings.

## Needed from others

| Who | What |
| --- | --- |
| Chip | The single API contract |
| GPT | Itemized rate card; screens for missing and conflicting values |
| Linda | At least 10 real PVsyst reports with their final prices, details removed, and official-page checks of the commercial rules |
| Kurian, through Nova | Instance size and cost, a rule approver, file retention, public or private repo |

## Not in Week 1

Reading drawings, a language model, emailing clients, locked PDFs, XLS, DOCX and DWG files, individual sign-ins, demand-charge savings.
