# Runbook: POS Schema Drift (`orders_daily_pipeline`)

- **Owner:** Retail Data Platform Team (`#retail-data-oncall`)
- **Pipeline:** `orders_daily_pipeline` (`pipeline/pipeline_runner.py`)
- **Trigger:** `schema_validation` DQ check fails in `datasathi.dq_results` when a regional POS CSV header deviates from the expected contract (`order_id, store_id, city, category, order_ts, amount_inr`), such as `store_id` being renamed to `outlet_id`.

## Triage & Remediation Steps
1. **Inspect GCS Header Diff:** Read the CSV header of the failing feed under `gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=YYYY-MM-DD/<feed>.csv` and identify missing vs. unexpected columns.
2. **Verify Blast Radius:** Check `datasathi.dq_results` and `datasathi.mart_city_revenue` for the affected partition date to confirm store coverage drop (e.g., Kolkata 62/100 stores) and downstream dashboard impact (`Executive Revenue`, `East Zone Sales`, `City Margin`, `Store Ops`).
3. **Verify Upstream Vendor Change:** Confirm with the regional POS vendor whether the column rename (e.g., `store_id` → `outlet_id`) was part of an unannounced POS client rollout.
4. **Run BigQuery Dry-Run Cost Check:** Execute `estimate_backfill_dry_run(run_date)` for the single affected date partition and read back the exact scope (date, column alias mapping, MB scanned, estimated INR cost) to the on-call engineer.
5. **Obtain Explicit Engineer Approval & Backfill:** After explicit approval, run an idempotent single-partition backfill via `run_pipeline(run_date, mode="backfill", column_aliases={"outlet_id": "store_id"}, incident_id=...)`. Never run `DROP`, `TRUNCATE`, or full-table deletes.
6. **Verify & Close the Loop:** Confirm `active_stores = 100/100` for Kolkata and `trust_verdict = 'TRUSTED'` in `datasathi.dq_results`, file an upstream schema-contract GitHub issue for the POS vendor, and post recovery verification in Slack.
