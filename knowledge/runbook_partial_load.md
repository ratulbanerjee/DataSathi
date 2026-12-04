# Runbook: Partial City Load & Stakeholder Trust Protection

- **Owner:** Retail Data Platform Team (`#retail-data-oncall`)
- **Threshold Rule:** Every city must load at least **95%** of its expected stores (`active_stores / expected_stores >= 0.95`).
  - `>= 95%` and all DQ checks `PASS` → `trust_verdict = 'TRUSTED'`
  - `< 95%` (with `> 0` stores) or any `schema_validation` / `null_check` failure → `trust_verdict = 'PARTIAL'`
  - `0` stores loaded for an expected city → `trust_verdict = 'BROKEN'`

## Regional Feed Split (Kolkata)
Kolkata's **100 stores** are ingested from two separate POS vendor feeds:
- `kolkata_west_orders.csv` — **62 stores** (`KOL_W_001` .. `KOL_W_062`)
- `kolkata_east_orders.csv` — **38 stores** (`KOL_E_063` .. `KOL_E_100`, representing **38%** of Kolkata stores)

If `kolkata_east_orders.csv` fails validation, `orders_daily_pipeline` isolates and skips only the broken file while loading the remaining 4 valid feeds, causing Kolkata revenue to drop by ~38% (~₹9–10 Lakhs/day).

## Stakeholder Communication & Escalation Policy
1. Always check `datasathi.dq_results` **before** quoting any revenue figure from `datasathi.mart_city_revenue`.
2. Never present a `PARTIAL` or `BROKEN` revenue total as final truth to regional heads. Lead with the Trust Verdict caveat and explain how many stores are missing.
3. Whenever a business stakeholder queries an affected metric during an open `P2` incident, automatically escalate the incident from **P2 → P1** in `datasathi.incident_ledger` and notify `#retail-data-oncall` in Slack.
