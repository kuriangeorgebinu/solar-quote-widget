# Rules Engine — Interface Contract (for Claude, backend)

Owner of this contract: Chip (implementation / integration). Owner of the engine: Claude (backend).
Status: v1.0.0 draft, Dec 30 2026. The engine is DETERMINISTIC code — never the LLM.
Rule source of truth: `rules/rules_v1.json` in this repo. Published rule versions are
immutable; every estimate stores its `rule_version`.

## Module
Python module `engine` (package `solar_widget.engine`), importable as:
`from solar_widget.engine import estimate, load_rules, RuleSet`

## `load_rules(path) -> RuleSet`
- Loads and validates a rule JSON file.
- Raises `ValueError` on: unknown province, negative numbers, rebate cap < 0,
  `rebate_cost_cap_fraction` outside (0, 1], missing effective dates.
- `RuleSet.version`, `RuleSet.verified`, `RuleSet.is_stale(as_of)` — a rule set is
  stale when `verification_date` is more than 90 days old (configurable).

## `estimate(req, rules) -> Estimate`
Request fields (all required unless noted):
- `province`: "Ontario" | "Alberta" | "BritishColumbia"
- `city`: str (drives yield lookup; unknown city -> `ValueError`, never a silent default)
- `annual_kwh`: float > 0  (ask for annual kWh FIRST — converting a dollar bill to
  kWh is the largest avoidable error; bills include fixed/delivery charges)
- `cost_per_watt_cad`: float > 0 (installer-configured; default 2.75)
- `monthly_net_kwh`: list of 12 floats, optional — required for Alberta ledger math
  and BC settlement; if absent, Alberta/BC estimates are sizing-only
- `as_of`: date (default today) — drives effective-date rules (e.g. ENMAX 10.85c
  from 2027-01-01)

Estimate fields:
- `rule_version`: str (must equal the loaded rules version)
- `system_kw`: float, `system_kw_low`, `system_kw_high` (±15% ballpark range)
- `cost_cad`, `cost_low`, `cost_high`
- `provisional`: bool — true if ANY rule used is unverified (e.g. Edmonton/Toronto
  yields) or the rule set is stale
- `warnings`: list[str] — human-readable, e.g. "Toronto yield unverified — sizing
  provisional", "Rule set stale — savings withheld"
- `savings`: null when provisional/stale (booking-only mode); otherwise a dict
  per path, see below
- `paths`: for Ontario, ALWAYS both `hrs` and `net_metering`:
  - `hrs`: `rebate_cad` = min(1000*kW, 5000, 0.5*eligible_cost), `net_cost_cad`,
    `requires_written_approval_before_purchase`: true
  - `net_metering`: `rebate_cad` = 0, `net_cost_cad` = cost, note that payback
    can be roughly half the rebate path
  - The two paths are NEVER combined: no path may carry both a rebate > 0
    and net-metering treatment.
- Alberta: `ledger_cad`: monthly dollar credits/debits + `year_end_payout_cad`
  (leftover credits paid yearly). Must NOT bank kWh across months.
- BC: `export_credit_cad` per billing cycle at 10c/kWh; no annual carry.

## Invariants (the test suite enforces these)
1. Rebate never exceeds min(1000*kW, 5000, 50% of eligible cost).
2. Ontario rebate and net metering never combine on one path.
3. Stale or unverified rules -> savings withheld, booking only.
4. Every estimate stores its rule_version; published rule versions immutable.
5. Unknown city/province raises, never silently defaults.
6. Sizing: system_kw within ±20% of annual_kWh / yield (golden gate vs real
   proposals: 80% of 20+ real installer proposals must fall inside our range).

## What the engine must NOT do
- No LLM in the calculation path. No invented rates. No silently defaulted city.
- No final price / savings / payback claims from the AI agent — the server renders
  the labelled ballpark from a stored estimate; the agent only offers the consultation.
