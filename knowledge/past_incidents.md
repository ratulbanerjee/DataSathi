# Past Incidents Ledger (Grounded Memory)

## INC-20261114-004 — Nov 14, 2026 (Kolkata East POS Schema Drift)
- **Pipeline / Feed:** `orders_daily_pipeline` · `kolkata_east_orders.csv` (East-zone POS vendor v2.4 rollout)
- **Severity:** Escalated `P2` → `P1` after East Zone regional head flagged a ~38% drop in Kolkata daily sales.
- **Root Cause:** Upstream East-zone POS vendor pushed an unannounced export schema change renaming column `store_id` to `outlet_id`. Pre-load schema validation skipped all 38 East Kolkata stores (`KOL_E_063`..`KOL_E_100`), leaving Kolkata at `62/100` stores (`trust_verdict = 'PARTIAL'`).
- **Resolved By:** **Ananya Sen** (Senior Data Engineer, Retail Data Platform)
- **Resolution:** Ran a single-partition BigQuery Dry-Run cost check, executed an idempotent scoped backfill with `column_aliases={"outlet_id": "store_id"}` to restore all `100/100` Kolkata stores (`TRUSTED`), and filed an upstream vendor contract GitHub ticket.
- **Time to Resolve:** 42 minutes (manual triage; motivated automated DataSathi voice triage).

## INC-20261028-002 — Oct 28, 2026 (Delhi Late File Arrival)
- **Pipeline / Feed:** `orders_daily_pipeline` · `delhi_orders.csv`
- **Severity:** `P2`
- **Root Cause:** SFTP-to-GCS ingestion bridge delayed the Delhi POS batch upload by 35 minutes past the 7:00 PM IST freshness SLA; zero schema drift.
- **Resolved By:** **Rohan Mehta** (Data Platform Engineer)
- **Resolution:** Re-ran `orders_daily_pipeline` for the single date partition once `delhi_orders.csv` landed in GCS; all 90/90 Delhi stores verified `PASS` and `trust_verdict = 'TRUSTED'`.
- **Time to Resolve:** 18 minutes.
