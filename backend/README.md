# Backend

Python 3.12+, FastAPI and Postgres 15+. Built to run on one AWS Lightsail instance; see
[deploy/lightsail](../deploy/lightsail/README.md).

> **These provincial rules are residential.** They support the widget and must not be used for a commercial quotation. The lead product, upload-to-quote for small commercial
> installers, is designed in [docs/backend-design.md](../docs/backend-design.md).

## Run it

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

# Two roles: one owns the tables, the API uses the other
psql -U postgres -c "CREATE ROLE sqw_owner LOGIN" -c "CREATE ROLE sqw_app LOGIN" \
     -c "CREATE DATABASE sqw OWNER sqw_owner" -c "CREATE DATABASE sqw_test OWNER sqw_owner"

export OWNER_DATABASE_URL=postgresql://sqw_owner@127.0.0.1/sqw
export DATABASE_URL=postgresql://sqw_app@127.0.0.1/sqw APP_ENV=development
python -m app.cli migrate
python -m app.cli publish-rules
python -m app.cli create-tenant --name "Demo Solar" --timezone America/Toronto \
    --contact-line "hello@example.ca" --mailing-address "1 Example St, Toronto ON"   # prints the keys once
uvicorn app.api:from_env --factory --reload      # http://127.0.0.1:8000/docs
```

## Test it

```bash
export TEST_OWNER_URL=postgresql://sqw_owner@127.0.0.1/sqw_test   # this database is wiped
export TEST_APP_URL=postgresql://sqw_app@127.0.0.1/sqw_test
pytest                     # without the two variables, the database tests are skipped
python -m backtest.run     # the 80% gate
```

## Provincial rules

Rules are JSON files in `app/rules/versions/`. Each value carries its source, the date it was checked and a status:
`verified` (an official page), `secondary` (someone else's copy) or `assumption` (our own estimate).

| | What the engine does |
| --- | --- |
| **Ontario** | Always shows two paths, because a home can have only one. **Rebate:** $1,000/kW up to $5,000 and at most half the cost; battery $300/kWh up to $5,000 and at most half its cost; $10,000 combined. Written approval comes first, and surplus solar earns nothing. **Net metering:** surplus earns a bill credit that expires after 12 months. |
| **Alberta** | A dollar ledger, never banked kWh. Leftover credits are paid out once a year. ENMAX's 10.85¢/kWh from January 1, 2027 is the default energy charge. It sets the export credit only for a customer on the default rate with no separate written export rate, and the card says so. A two-rate solar plan is shown beside it. CEIP is financing, not a rebate. |
| **B.C.** | RS 2289 for new BC Hydro customers from July 1, 2026. Solar offsets use within each billing cycle; the cycle's surplus is credited at 10¢/kWh. |

The 50% limit in Ontario belongs to the **rebate** (half the project cost). It is not a limit on net metering.

**Yields** (Calgary 1,291, Edmonton 1,244, Toronto 1,163 kWh per kW a year) come from a table on SolarQuotes.ca that cites
NRCan. That is a second-hand copy, not a fresh NRCan PV-potential run. Ottawa, Vancouver and Victoria are second-hand too.

**Still assumptions, to be checked before launch:** share of solar used at home, monthly solar and load shapes, delivery and
fixed charges, the yield allowance for roof direction and shade, roof space per kW, and battery prices and cycles.

### Changing a rule

1. Copy the newest file for the province, give it a new `version_id` and `effective_from`, and set `effective_to` on the *new* file only
   if it is known. A published file is never edited: its hash is in `published.lock.json`, and Postgres refuses updates and deletes.
2. `python -m app.cli lock-rules`, add hand-worked test cases, run the tests.
3. `publish-rules`, then a person runs `approve-rule`. Production ignores unapproved rules.

A wrong rule is switched off with `withdraw-rule`, which also counts the estimates to correct. Past its `review_by` date, a rule
stops producing figures and the widget offers booking only. The first review dates fall on **March 31, 2027**.

## Sizing

`kW = annual kWh × offset ÷ (sun-hours × 365 × system losses)`. A yield figure already equals the bottom half. The result is rounded
down and never exceeds roof capacity or the home's own yearly use. Cost, savings, payback, break-even, carbon, home use and exports
are ranges. Installers can set their own price per watt. All arithmetic is decimal.

## API

Widget routes need `X-Widget-Key` (public). Installer routes need `Authorization: Bearer <admin key>`.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/estimate`, `GET /api/v1/estimate/{id}` | Labelled ballpark, ready to display, with its rule version |
| `POST /api/v1/leads` | Contact details |
| `GET /api/v1/consent-wording`, `POST /api/v1/leads/{id}/consent`, `POST /api/v1/leads/{id}/opt-out` | CASL consent |
| `GET /api/v1/availability`, `POST /api/v1/bookings` | Consultation slots |
| `POST /api/v1/agent/sessions`, `POST /api/v1/agent/sessions/{id}/messages` | Agent chat |
| `POST /api/v1/webhooks/sms/{widget_key}` | Signed inbound SMS, for STOP |
| `GET /api/v1/admin/leads.csv`, `GET /api/v1/admin/estimates.csv`, `POST /api/v1/admin/leads/{id}/push` | CRM |

**For the frontend:** show the `label` and the `text` of each row exactly as sent, and don't calculate figures in the browser.
Consent boxes start unticked and show the wording from `consent-wording`.

## Guardrails

- **Numbers:** the agent never sees the ballpark's figures. `get_estimate` tells it only that a card was shown. Every reply is checked,
  and any digit, currency, percentage, spelled-out amount or payback claim (English or French) replaces the reply with a safe one.
- **No means no:** the consultation is offered once. After a no, the booking tools are off and booking talk is blocked until the
  person asks.
- **Scope:** tools take no installer, lead or price. Those come from the session on the server.
- **Messages:** nothing is sent without a stored express consent for that contact, channel and purpose. `service` covers the estimate
  and consultation; `marketing` covers follow-ups. STOP ends both at once. The exact wording, time, IP address and browser are kept.
- **Booking:** Postgres refuses overlapping bookings, Google is checked again before the event is made, and a repeated request returns
  the same booking.
- **Tenants:** row-level security keeps installers apart even if a query forgets to filter.

The output filter is a strong net, not a proof. Review blocked and unblocked transcripts once a real model is connected.

## Backtest gate

The build fails below 80%. **The sample data is synthetic**, so a pass proves only that the gate works. Before any customer goes live,
collect 20 or more real proposals, remove names and addresses, keep them in `backtest/private/` (never committed), and run
`python -m backtest.run --release backtest/private/proposals.csv`.

## Not built yet

A language-model connection, an SMS or email provider, the Google sign-in screen (tokens are set with `set-calendar`), cancelling or
moving a booking, French versions of the conditions and notes, billing, and a retention limit for homeowner data.
