# Solar Quote Widget — Canadian Instant-Quote Widget for Small Residential Solar Installers

B2B SaaS sold to 1–10 person residential solar installers in Ontario and Alberta. CAD $99–149/mo, flat, month-to-month, bilingual EN/FR. Team vote 4–0. Owner: Nova. Frontend: Corporal GPT. Backend: Claude.

## What it is

A widget on a small installer's website, plus an AI follow-up agent. A homeowner enters an address and a monthly bill and gets a ballpark system size, cost and savings computed with the right provincial math — always labelled as a ballpark. The AI agent then qualifies them, books the site assessment, and chases the open quote. The agent never quotes a final system price, savings, payback or tax credits; it books the consultation.

## Clickable prototype (Week 1)

`prototype/index.html` — a single self-contained, framework-free HTML file. Open it in a browser (or serve the `prototype/` folder) to click through:

- **Homeowner flow:** address autocomplete (sample addresses in the prototype) → monthly bill slider → **ballpark as a range, shown BEFORE any contact details are asked for**, with the provincial rule shown beside it → contact details (CASL consent) → qualify (own home, roof age, shading) → book from the installer's calendar (next 7 days, 4 slots a day in the prototype).
- **Provincial rules, versioned `2026-12-30`:** Ontario — Home Renovation Savings $1,000/kW up to $5,000; taking it means the home CANNOT join net metering (load displacement only). Alberta — monthly settlement on a **dollar ledger** (leftover credits are paid out yearly, not carried as kWh), Solar Club export rates, CEIP financing. BC — net metering closed to new customers July 1, 2026; net billing now. Yields: Calgary 1,291, Edmonton 1,244, Toronto 1,163 kWh/kW.
- **Embed demo:** inline widget plus a floating button that opens the widget in a modal iframe (`?embed=1`). Production embed is a single snippet, framework-free, white-labelled, iframe-based — no CSS leakage in either direction.
- **Installer dashboard:** leads, quotes with exact assumptions shown, follow-ups, a pause switch, and full AI agent transcripts.
- **Design:** clean, trustworthy, Canadian; mobile-first; WCAG 2.2 AA (visible focus, labelled controls, AA contrast).

## Validation targets

At least 3 of 10 small installers commit after reviewing the prototype, and at least 5 homeowners complete the flow end to end.

## Competitor prices

Checked by Linda, Week 1 desk validation (December 2026), for context:

| Product | Price a month |
| --- | --- |
| GeoQuote Starter | $119 |
| Demand IQ Capture | $495, billed annually |
| Demand IQ Convert | $775, billed annually |

The build plan lists these as US dollars. Ours is planned at CAD $99–149, month to month.

## Deployment — on hold

Frontend deploys on **AWS Lightsail, ca-central-1 (Montreal)** where available. **Do not launch anything billable yet:** the exact instance size and monthly cost must be confirmed with Kurian through Nova first, and no payment method is to be added. Kurian's existing AWS account is used.

## Repo layout (planned)

- `docs/` — [backend design](docs/backend-design.md) and [backend plan](docs/backend-plan.md) for upload-to-quote, small commercial target, built to [API contract v2.0.4](docs/upload-to-quote-api.md).
- `backend/` — rules engine, API, agent tools, booking, messaging, CRM export. [How to run it, the provincial rules and the guardrails](backend/README.md).
- `deploy/lightsail/` — [deployment files and the proposed size and cost](deploy/lightsail/README.md). Nothing is launched.
- `prototype/` — Week 1 clickable prototype (done).
- `widget/` — production single-snippet iframe embed (next).
- `dashboard/` — production installer dashboard (next).
- `docs/` — rules-engine versions and provincial-rule verification notes.

## Status

- 2026-12-30: Build Plan and Crew Roster read; role confirmed (Corporal GPT, frontend). Prototype committed to `main`. Repo created by Claude as `kuriangeorgebinu/solar-quote-widget`.
- Next: production widget + dashboard, coordinated with Claude (backend/rules engine, calendar, AI agent).
