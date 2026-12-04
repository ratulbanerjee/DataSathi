# DataSathi — Phase 1 Data Pipeline Handoff Plan (48-Hour Sprint)

**Owner:** Data Pipeline Track (GCS + BigQuery + Pub/Sub + Python Pipeline)  
**Hackathon Deadline:** **Sunday, Dec 6, 2026**  
**Target Handoff to Ratul (App/Voice Integration):** **Saturday, Dec 5 by 2:00 PM IST**

> **CRITICAL SIMPLIFICATION (Read First):**  
> Because our deadline is **this Sunday (Dec 6)**, we are **NOT using Cloud Composer or local Docker Airflow**.  
> Instead, you will build a clean, pure-Python pipeline (`pipeline/pipeline_runner.py`) running directly against **real GCS, BigQuery, and Pub/Sub**.  
> **Why:** Runs in ~4 seconds on camera, avoids Composer/OAuth delays, protects our \$100 credits, and lets Ratul's FastAPI Cloud Run voice app import and call `run_pipeline(...)` directly!

---

## 1. Folder Ownership (Zero Git Merge Conflicts)

* **Your folders:** `sql/`, `scripts/`, `pipeline/`, `knowledge/`
* **Ratul's folder:** `app/` (FastAPI backend, 4 ADK agents, Gemini Live voice WebSocket, frontend UI)

---

## 2. One-Time Local Setup (5 Minutes)

Once Ratul grants you IAM roles on the GCP project and shares `<PROJECT_ID>`:

```bash
# 1. Authenticate gcloud + Python ADC
gcloud auth login
gcloud config set project <PROJECT_ID>
gcloud auth application-default login
gcloud auth application-default set-quota-project <PROJECT_ID>

# 2. Create Python virtual env and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install google-cloud-bigquery google-cloud-storage google-cloud-pubsub pandas python-dotenv

# 3. Export env vars (or put in local .env — do NOT commit .env)
export GCP_PROJECT_ID="<PROJECT_ID>"
export GCP_REGION="us-central1"
export GCS_BUCKET="datasathi-pos-data-<PROJECT_ID>"
export BQ_DATASET="datasathi"
export PUBSUB_TOPIC="datasathi-pipeline-alerts"
```

Create the GCS bucket and Pub/Sub topic once (if not already created):
```bash
gcloud storage buckets create "gs://${GCS_BUCKET}" --location="${GCP_REGION}" --uniform-bucket-level-access
gcloud pubsub topics create "${PUBSUB_TOPIC}"
```

---

## 3. Scenario #1 Story (Exact End-to-End Behavior)

We simulate daily Indian retail POS CSVs for 4 cities (**Mumbai, Delhi, Bengaluru, Kolkata**). Kolkata has **100 stores**, split across two POS vendor files:
* `kolkata_west_orders.csv` — **62 stores** (`KOL_W_001` .. `KOL_W_062`), clean schema
* `kolkata_east_orders.csv` — **38 stores** (`KOL_E_063` .. `KOL_E_100`), **38% of Kolkata stores**

Expected clean CSV header (all 5 files):
```csv
order_id,store_id,city,category,order_ts,amount_inr
```

### The 3 States Your Pipeline Must Support Cleanly
1. **Clean Baseline (`TRUSTED`):** 7 days of clean POS files loaded → all 4 cities load 100% (`Kolkata = 100/100 stores`) → DQ checks `PASS` → `trust_verdict = 'TRUSTED'`.
2. **Failure State (`PARTIAL` — Scenario #1):** On the demo date (`dt=YYYY-MM-DD`), the East-zone POS vendor pushes a schema change renaming `store_id` → `outlet_id` in `kolkata_east_orders.csv`.
   * Running `pipeline_runner.py` in `mode="daily"` detects the header mismatch, **skips ONLY `kolkata_east_orders.csv`**, loads the other 4 valid files into BigQuery, rebuilds `mart_city_revenue` (so **Kolkata revenue visibly drops ~38%**!), logs failing DQ rows (`schema_validation` + `store_coverage: 62/100`), and publishes a `PIPELINE_FAILURE` JSON alert to Pub/Sub.
3. **Recovery State (Voice-Approved Backfill → `TRUSTED`):** Running `pipeline_runner.py` in `mode="backfill"` with `column_aliases={"outlet_id": "store_id"}` idempotently reloads **that single date partition** applying the column rename, restores all **100/100 Kolkata stores**, passes all DQ checks (`trust_verdict = 'TRUSTED'`), and publishes a `PIPELINE_RECOVERED` JSON event to Pub/Sub.

---

## 4. Shared GCP Resource Contract (Do Not Rename)

| Resource | Exact Name / Pattern |
| :--- | :--- |
| **GCS Bucket** | `gs://datasathi-pos-data-<PROJECT_ID>` |
| **Daily POS Drop Path** | `gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=YYYY-MM-DD/<feed>.csv` |
| **5 Daily CSV Feeds** | `mumbai_orders.csv` (80 stores), `delhi_orders.csv` (90 stores), `bengaluru_orders.csv` (85 stores), `kolkata_west_orders.csv` (62 stores), `kolkata_east_orders.csv` (38 stores) |
| **BigQuery Dataset** | `datasathi` (Location: `us-central1`) |
| **Pub/Sub Topic** | `datasathi-pipeline-alerts` |
| **Pipeline ID (metadata)** | `orders_daily_pipeline` |

---

## 5. Exact Deliverables (Build in This Order)

### Deliverable 1 — `sql/create_tables.sql` (~20 mins)
Create the dataset and all 4 BigQuery tables using this exact schema contract (run once against `<PROJECT_ID>`):

```sql
CREATE SCHEMA IF NOT EXISTS `datasathi` OPTIONS (location = 'us-central1');

-- 1. Raw POS Orders (Partitioned by order_date, Clustered by city, store_id)
CREATE TABLE IF NOT EXISTS `datasathi.raw_pos_orders` (
  order_date DATE NOT NULL,
  order_id STRING NOT NULL,
  store_id STRING NOT NULL,
  city STRING NOT NULL,
  category STRING NOT NULL,
  order_ts TIMESTAMP NOT NULL,
  amount_inr NUMERIC NOT NULL,
  source_file STRING,
  ingested_at TIMESTAMP NOT NULL
)
PARTITION BY order_date
CLUSTER BY city, store_id;

-- 2. City Revenue Mart (Queried by Bengali Stakeholder Flow)
CREATE TABLE IF NOT EXISTS `datasathi.mart_city_revenue` (
  order_date DATE NOT NULL,
  city STRING NOT NULL,
  category STRING NOT NULL,
  active_stores INT64 NOT NULL,
  expected_stores INT64 NOT NULL,
  order_count INT64 NOT NULL,
  total_revenue_inr NUMERIC NOT NULL,
  updated_at TIMESTAMP NOT NULL
)
PARTITION BY order_date
CLUSTER BY city, category;

-- 3. Data Quality Results (Checked First for Trust Verdict)
CREATE TABLE IF NOT EXISTS `datasathi.dq_results` (
  check_ts TIMESTAMP NOT NULL,
  run_date DATE NOT NULL,
  pipeline_id STRING NOT NULL,
  run_id STRING NOT NULL,
  city STRING NOT NULL,
  check_name STRING NOT NULL,       -- 'schema_validation', 'store_coverage', 'null_check', 'freshness'
  status STRING NOT NULL,           -- 'PASS' or 'FAIL'
  trust_verdict STRING NOT NULL,    -- 'TRUSTED', 'PARTIAL', or 'BROKEN'
  observed_value STRING,
  expected_value STRING,
  source_file STRING
);

-- 4. Shared Incident Ledger (Created here; read/updated by Ratul's ADK Agents)
CREATE TABLE IF NOT EXISTS `datasathi.incident_ledger` (
  incident_id STRING NOT NULL,
  created_at TIMESTAMP NOT NULL,
  updated_at TIMESTAMP NOT NULL,
  run_date DATE NOT NULL,
  pipeline_id STRING NOT NULL,
  status STRING NOT NULL,           -- 'OPEN', 'BACKFILL_RUNNING', 'RESOLVED'
  severity STRING NOT NULL,         -- 'P2', 'P1'
  trust_verdict STRING NOT NULL,    -- 'TRUSTED', 'PARTIAL', 'BROKEN'
  affected_cities ARRAY<STRING>,
  root_cause_summary STRING,
  stakeholder_queries INT64,
  diagnosis_seconds FLOAT64,
  dry_run_bytes INT64,
  dry_run_cost_inr FLOAT64,
  github_issue_url STRING,
  slack_thread_ts STRING,
  backfill_run_id STRING,
  resolved_at TIMESTAMP
);
```

---

### Deliverable 2 — `scripts/seed_and_inject.py` (~1 hr)
Generates realistic synthetic retail orders across 4 categories (`Electronics`, `Apparel`, `Groceries`, `Home`) with realistic INR values (e.g., Kolkata daily total ~₹24–28 Lakhs across 100 stores, so dropping 38 East stores causes a clear, dramatic ~₹9–10 Lakh drop!).

**Required importable functions** *(so Ratul's FastAPI demo buttons can call them directly)*:
```python
def seed_clean_history(end_date: str, days: int = 7) -> dict:
    """Generates `days` clean daily CSV sets up to `end_date`, uploads to GCS,
    and runs `run_pipeline` for each day so BigQuery has 7 clean days of history."""

def inject_scenario1_failure(run_date: str) -> dict:
    """Uploads a drifted `kolkata_east_orders.csv` (renaming `store_id` -> `outlet_id`)
    for `run_date` to GCS, then runs `run_pipeline(run_date, mode='daily')` and returns the result."""

def reset_to_clean(run_date: str) -> dict:
    """Re-uploads a clean `kolkata_east_orders.csv` (with `store_id`) for `run_date`,
    runs `run_pipeline(run_date, mode='daily')`, and restores TRUSTED state."""
```

**Required CLI flags:**
```bash
python -m scripts.seed_and_inject --seed-days 7 --date 2026-12-05
python -m scripts.seed_and_inject --inject-scenario1 --date 2026-12-05
python -m scripts.seed_and_inject --reset --date 2026-12-05
```

---

### Deliverable 3 — `pipeline/pipeline_runner.py` (~2 hrs)
Pure Python replacement for the Airflow DAG. Must be runnable **both** from CLI and by importing `run_pipeline(...)` in FastAPI.

**Required Function Signature (Exact Contract with Ratul's `app/`):**
```python
def run_pipeline(
    run_date: str,                                # "YYYY-MM-DD"
    mode: str = "daily",                          # "daily" or "backfill"
    column_aliases: dict[str, str] | None = None, # e.g. {"outlet_id": "store_id"}
    incident_id: str | None = None,               # pass existing ID on backfill
) -> dict:
    """
    Executes 5 real GCP stages sequentially and returns the event payload dict
    (exact same structure published to Pub/Sub):
      1. check_gcs_files(run_date, column_aliases)
      2. load_pos_to_bq(run_date, valid_files, column_aliases)
      3. build_city_mart(run_date)
      4. run_dq_checks(run_date, run_id, schema_failures)
      5. publish_status_event(payload)
    """
```

**Implementation Rules for the 5 Stages:**
1. **`check_gcs_files`:** Lists the 5 CSVs under `pos_raw/dt={run_date}/`. Reads only the header line of each CSV. Applies `column_aliases` if supplied (e.g., maps `outlet_id` → `store_id`). If required columns (`order_id, store_id, city, category, order_ts, amount_inr`) still don't match, records a failure entry (`missing: store_id, unexpected: outlet_id`, `source_file`) and excludes ONLY that file from `valid_files`.
2. **`load_pos_to_bq` (MUST BE IDEMPOTENT):** First deletes existing rows for `order_date = run_date` (`DELETE FROM datasathi.raw_pos_orders WHERE order_date = @run_date`), then loads all `valid_files` (renaming aliased columns in pandas/Python before loading into BigQuery).
3. **`build_city_mart` (MUST BE IDEMPOTENT):** Deletes `order_date = run_date` from `datasathi.mart_city_revenue` and inserts freshly aggregated revenue/order_count/active_stores by `(order_date, city, category)` with `expected_stores` (`Mumbai: 80, Delhi: 90, Bengaluru: 85, Kolkata: 100`).
4. **`run_dq_checks`:** Runs SQL checks against `raw_pos_orders` and `mart_city_revenue` for `run_date`:
   * `schema_validation` (`FAIL` if any file failed header check in Stage 1, else `PASS`)
   * `store_coverage` per city (`FAIL` if `active_stores / expected_stores < 0.95`, e.g., Kolkata `62/100 = 62%` → `38% missing`)
   * `null_check` (`FAIL` if any null `order_id`, `store_id`, or `amount_inr`)
   * Computes overall `trust_verdict`: `'BROKEN'` if 0 stores loaded for a city, `'PARTIAL'` if any check failed (like 62/100 Kolkata stores), `'TRUSTED'` if all checks `PASS`.
   * Inserts rows into `datasathi.dq_results`.
5. **`publish_status_event`:** Publishes the JSON payload (Section 6) to Pub/Sub topic `datasathi-pipeline-alerts`, and **returns that exact dict** from `run_pipeline(...)`. *(Do NOT crash with an unhandled exception — return the dict cleanly with `"status": "FAILED"` or `"SUCCESS"` so FastAPI gets the structured result immediately!)*

**Also include a helper for BigQuery Dry-Run (used by Ratul's Remediation Agent):**
```python
def estimate_backfill_dry_run(run_date: str) -> dict:
    """Runs a real BigQuery QueryJobConfig(dry_run=True) on the mart rebuild query
    for `run_date` and returns {'bytes_processed': int, 'gb_processed': float, 'estimated_cost_inr': float}."""
```

**CLI support:**
```bash
python -m pipeline.pipeline_runner --date 2026-12-05 --mode daily
python -m pipeline.pipeline_runner --date 2026-12-05 --mode backfill --aliases outlet_id:store_id --incident-id INC-20261205-001
```

---

### Deliverable 4 — `knowledge/` Markdown Docs (~20 mins, Super Helpful!)
Create 4 short, realistic English markdown files (10–20 lines each) that Ratul's Root-Cause & Knowledge Agent will cite in Hinglish/Bengali briefings:
1. `knowledge/runbook_schema_drift.md` — Steps to inspect GCS header diff, verify with upstream POS vendor, run scoped backfill with `column_aliases`, and open an upstream schema-contract GitHub issue.
2. `knowledge/runbook_partial_load.md` — How to check store coverage (`<95%` = `PARTIAL`), verify which regional feed failed, and communicate caveats to regional heads.
3. `knowledge/metric_catalog.md` — Defines `mart_city_revenue` (`total_revenue_inr`, `active_stores`, `expected_stores`, grain, freshness SLA 7:00 PM IST, owner: Retail Data Platform team).
4. `knowledge/past_incidents.md` — 2 past incident records (including one from **Nov 14, 2026** where East-zone POS vendor renamed `store_id` → `outlet_id` in `kolkata_east_orders.csv`, resolved by **Ananya Sen** via alias backfill + GitHub ticket — so when the engineer asks *"last time kisne fix kiya?"*, DataSathi has a real grounded answer!).

---

## 6. Exact Pub/Sub Alert JSON Contract (`datasathi-pipeline-alerts`)

Emit (and return from `run_pipeline`) this exact JSON on failure:

```json
{
  "event_type": "PIPELINE_FAILURE",
  "status": "FAILED",
  "incident_id": "INC-20261205-001",
  "pipeline_id": "orders_daily_pipeline",
  "run_id": "daily__2026-12-05T13:30:00Z",
  "run_date": "2026-12-05",
  "severity": "P2",
  "trust_verdict": "PARTIAL",
  "affected_cities": ["Kolkata"],
  "failed_checks": [
    {
      "check_name": "schema_validation",
      "source_file": "gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=2026-12-05/kolkata_east_orders.csv",
      "details": "Missing expected column 'store_id'; found unexpected column 'outlet_id'"
    },
    {
      "check_name": "store_coverage",
      "city": "Kolkata",
      "details": "62 of 100 stores loaded (38% missing)"
    }
  ],
  "affected_tables": ["datasathi.raw_pos_orders", "datasathi.mart_city_revenue"],
  "affected_dashboards": ["Executive Revenue", "East Zone Sales", "City Margin", "Store Ops"],
  "timestamp": "2026-12-05T13:30:15Z"
}
```
*(On successful backfill recovery, emit/return the same schema with `"event_type": "PIPELINE_RECOVERED"`, `"status": "SUCCESS"`, `"trust_verdict": "TRUSTED"`, `"affected_cities": []`, and `"failed_checks": []`.)*

---

## 7. Verification Checklist ("How You Know Phase 1 Is 100% Done")

Run these 3 tests and verify the outputs before pushing to Git:

1. **Test 1 — Clean Baseline:**
   ```bash
   python -m scripts.seed_and_inject --seed-days 7 --date 2026-12-05
   ```
   Verify in BigQuery: `mart_city_revenue` for `Kolkata` on `2026-12-05` shows `active_stores = 100`; latest `dq_results` shows `trust_verdict = 'TRUSTED'`.

2. **Test 2 — Scenario #1 Failure:**
   ```bash
   python -m scripts.seed_and_inject --inject-scenario1 --date 2026-12-05
   ```
   Verify in BigQuery: `mart_city_revenue` for `Kolkata` drops to `active_stores = 62` (~38% revenue drop vs. prior day); `dq_results` has `FAIL` rows with `trust_verdict = 'PARTIAL'`; Pub/Sub receives `PIPELINE_FAILURE`.

3. **Test 3 — Scoped Alias Backfill Recovery:**
   ```bash
   python -m pipeline.pipeline_runner --date 2026-12-05 --mode backfill --aliases outlet_id:store_id --incident-id INC-20261205-001
   ```
   Verify in BigQuery: `mart_city_revenue` for `Kolkata` returns to `active_stores = 100` (full revenue restored, no duplicate rows!); `dq_results` logs `PASS` + `trust_verdict = 'TRUSTED'`; Pub/Sub receives `PIPELINE_RECOVERED`.
