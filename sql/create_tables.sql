-- DataSathi Phase 1 BigQuery Schema Contract
-- Project: <YOUR_GCP_PROJECT_ID> | Dataset: datasathi | Location: us-central1

CREATE SCHEMA IF NOT EXISTS `datasathi`
OPTIONS (
  location = 'us-central1',
  description = 'DataSathi retail POS pipeline tables, marts, DQ checks, and incident ledger'
);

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

-- 4. Shared Incident Ledger (Read/Updated by DataSathi ADK Agents)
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
