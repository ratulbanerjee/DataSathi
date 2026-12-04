# Metric Catalog: `datasathi.mart_city_revenue`

- **Table:** `datasathi.mart_city_revenue` (BigQuery, `us-central1`)
- **Upstream Source:** `datasathi.raw_pos_orders` (ingested from `gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=YYYY-MM-DD/*.csv`)
- **Grain:** `(order_date, city, category)` — partitioned by `order_date`, clustered by `city, category`
- **Owner:** Retail Data Platform Team (`#retail-data-oncall`)
- **Freshness SLA:** **7:00 PM IST** daily (13:30 UTC)

## Key Columns & Definitions
- `total_revenue_inr` (`NUMERIC`): Gross daily POS order revenue in Indian Rupees (INR) per city and product category.
- `order_count` (`INT64`): Total valid POS order count for the `(order_date, city, category)` grain.
- `active_stores` (`INT64`): Distinct store count (`COUNT(DISTINCT store_id)`) reporting orders for that city on `order_date`.
- `expected_stores` (`INT64`): Contracted total active stores for the city:
  - **Mumbai:** 80 stores (`mumbai_orders.csv`)
  - **Delhi:** 90 stores (`delhi_orders.csv`)
  - **Bengaluru:** 85 stores (`bengaluru_orders.csv`)
  - **Kolkata:** 100 stores (`kolkata_west_orders.csv`: 62 + `kolkata_east_orders.csv`: 38)
- **Product Categories:** `Electronics`, `Apparel`, `Groceries`, `Home`
- **Downstream Dashboards:** `Executive Revenue`, `East Zone Sales`, `City Margin`, `Store Ops`
- **Trust Gate Dependency:** Consumers MUST verify `datasathi.dq_results.trust_verdict = 'TRUSTED'` for the target `(run_date, city)` before quoting figures in executive reviews.
