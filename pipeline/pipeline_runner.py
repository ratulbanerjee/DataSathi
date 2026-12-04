"""DataSathi Phase 1 — Pure-Python Daily & Backfill Pipeline Runner.

Runs directly against real GCS, BigQuery, and Pub/Sub with zero streaming buffers
(all writes use BigQuery Load Jobs or SQL DML so single-partition DELETE/reload is
always 100% idempotent).

Exact contract with app/tools/pipeline_adapter.py:
  - run_pipeline(run_date, mode="daily", column_aliases=None, incident_id=None) -> dict
  - estimate_backfill_dry_run(run_date) -> dict
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import io
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv
from google.cloud import bigquery, pubsub_v1, storage

load_dotenv()

logger = logging.getLogger(__name__)

EXPECTED_COLUMNS: list[str] = [
    "order_id",
    "store_id",
    "city",
    "category",
    "order_ts",
    "amount_inr",
]

EXPECTED_STORES: dict[str, int] = {
    "Mumbai": 80,
    "Delhi": 90,
    "Bengaluru": 85,
    "Kolkata": 100,
}

EXPECTED_FEEDS: dict[str, str] = {
    "mumbai_orders.csv": "Mumbai",
    "delhi_orders.csv": "Delhi",
    "bengaluru_orders.csv": "Bengaluru",
    "kolkata_west_orders.csv": "Kolkata",
    "kolkata_east_orders.csv": "Kolkata",
}

AFFECTED_DASHBOARDS: list[str] = [
    "Executive Revenue",
    "East Zone Sales",
    "City Margin",
    "Store Ops",
]

STORE_COVERAGE_THRESHOLD = 0.95
BQ_JOB_LABELS = {"datacloud": "antigravity", "app": "datasathi"}

RAW_ORDERS_SCHEMA = [
    bigquery.SchemaField("order_date", "DATE", mode="REQUIRED"),
    bigquery.SchemaField("order_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("store_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("city", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("category", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("order_ts", "TIMESTAMP", mode="REQUIRED"),
    bigquery.SchemaField("amount_inr", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("source_file", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("ingested_at", "TIMESTAMP", mode="REQUIRED"),
]

DQ_RESULTS_SCHEMA = [
    bigquery.SchemaField("check_ts", "TIMESTAMP", mode="REQUIRED"),
    bigquery.SchemaField("run_date", "DATE", mode="REQUIRED"),
    bigquery.SchemaField("pipeline_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("run_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("city", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("check_name", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("status", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("trust_verdict", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("observed_value", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("expected_value", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("source_file", "STRING", mode="NULLABLE"),
]

# Thread-safe cached GCP clients
_bq_client: bigquery.Client | None = None
_storage_client: storage.Client | None = None
_pubsub_client: pubsub_v1.PublisherClient | None = None


def _cfg() -> dict[str, str]:
    project_id = os.getenv("GCP_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT", "")
    return {
        "project_id": project_id,
        "region": os.getenv("GCP_REGION", "us-central1"),
        "gcs_bucket": os.getenv("GCS_BUCKET", f"datasathi-pos-data-{project_id}"),
        "bq_dataset": os.getenv("BQ_DATASET", "datasathi"),
        "pubsub_topic": os.getenv("PUBSUB_TOPIC", "datasathi-pipeline-alerts"),
        "pipeline_id": os.getenv("PIPELINE_ID", "orders_daily_pipeline"),
    }


def _get_bq() -> bigquery.Client:
    global _bq_client
    if _bq_client is None:
        cfg = _cfg()
        _bq_client = bigquery.Client(project=cfg["project_id"], location=cfg["region"])
    return _bq_client


def _get_storage() -> storage.Client:
    global _storage_client
    if _storage_client is None:
        cfg = _cfg()
        _storage_client = storage.Client(project=cfg["project_id"])
    return _storage_client


def _get_publisher() -> pubsub_v1.PublisherClient:
    global _pubsub_client
    if _pubsub_client is None:
        _pubsub_client = pubsub_v1.PublisherClient()
    return _pubsub_client


def _utc_now_iso(microseconds: bool = False) -> str:
    fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if microseconds else "%Y-%m-%dT%H:%M:%SZ"
    return datetime.now(timezone.utc).strftime(fmt)


def _city_for_filename(filename: str) -> str:
    if filename in EXPECTED_FEEDS:
        return EXPECTED_FEEDS[filename]
    low = filename.lower()
    for city in EXPECTED_STORES:
        if low.startswith(city.lower()):
            return city
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# Stage 1: Check GCS CSV Headers
# ---------------------------------------------------------------------------

def check_gcs_files(
    run_date: str,
    column_aliases: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lists POS CSVs under pos_raw/dt={run_date}/ and validates their header line in parallel.

    Applies `column_aliases` (e.g., {"outlet_id": "store_id"}) before validation.
    Excludes ONLY failing files from `valid_files` and returns `(valid_files, schema_failures)`.
    """
    cfg = _cfg()
    bucket_name = cfg["gcs_bucket"]
    prefix = f"pos_raw/dt={run_date}/"
    aliases = column_aliases or {}

    bucket = _get_storage().bucket(bucket_name)
    blobs = sorted(
        (b for b in bucket.list_blobs(prefix=prefix) if b.name.endswith(".csv")),
        key=lambda b: b.name,
    )

    # Download all daily CSVs in parallel (5 small files, ~600 KB total) so Stage 2 avoids a second GCS round-trip
    def _download(blob_obj):
        return blob_obj, blob_obj.download_as_text(encoding="utf-8-sig")

    downloaded: list[tuple[Any, str]] = []
    if blobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(blobs))) as pool:
            downloaded = list(pool.map(_download, blobs))

    valid_files: list[dict[str, Any]] = []
    schema_failures: list[dict[str, Any]] = []
    seen_feeds: set[str] = set()

    for blob, raw_text in downloaded:
        filename = blob.name.rsplit("/", 1)[-1]
        seen_feeds.add(filename)
        city = _city_for_filename(filename)
        source_uri = f"gs://{bucket_name}/{blob.name}"

        first_line = raw_text.split("\n", 1)[0].rstrip("\r") if raw_text else ""
        raw_header = [col.strip() for col in next(csv.reader([first_line]), []) if col.strip()]
        mapped_header = [aliases.get(col, col) for col in raw_header]

        missing = [c for c in EXPECTED_COLUMNS if c not in mapped_header]
        unexpected = [c for c in mapped_header if c not in EXPECTED_COLUMNS]

        if missing or unexpected:
            detail_parts: list[str] = []
            obs_parts: list[str] = []
            if missing:
                missing_str = ", ".join(missing)
                detail_parts.append(f"Missing expected column '{missing_str}'")
                obs_parts.append(f"missing: {missing_str}")
            if unexpected:
                unexp_str = ", ".join(unexpected)
                detail_parts.append(f"found unexpected column '{unexp_str}'")
                obs_parts.append(f"unexpected: {unexp_str}")

            schema_failures.append(
                {
                    "city": city,
                    "feed": filename,
                    "source_file": source_uri,
                    "missing": missing,
                    "unexpected": unexpected,
                    "raw_header": raw_header,
                    "observed_value": "; ".join(obs_parts),
                    "details": "; ".join(detail_parts),
                }
            )
            logger.warning("Stage 1 SCHEMA FAIL on %s: %s", source_uri, "; ".join(detail_parts))
        else:
            valid_files.append(
                {
                    "blob_name": blob.name,
                    "feed": filename,
                    "city": city,
                    "source_file": source_uri,
                    "raw_header": raw_header,
                    "mapped_header": mapped_header,
                    "_csv_text": raw_text,
                }
            )

    # Flag any completely missing expected feeds
    for feed_name, city in EXPECTED_FEEDS.items():
        if feed_name not in seen_feeds:
            source_uri = f"gs://{bucket_name}/{prefix}{feed_name}"
            schema_failures.append(
                {
                    "city": city,
                    "feed": feed_name,
                    "source_file": source_uri,
                    "missing": list(EXPECTED_COLUMNS),
                    "unexpected": [],
                    "raw_header": [],
                    "observed_value": f"file missing in GCS ({feed_name})",
                    "details": f"Expected feed file '{feed_name}' not found under gs://{bucket_name}/{prefix}",
                }
            )

    logger.info(
        "Stage 1 check_gcs_files(%s): %d valid, %d failed",
        run_date,
        len(valid_files),
        len(schema_failures),
    )
    return valid_files, schema_failures


# ---------------------------------------------------------------------------
# Stage 2: Idempotent Load to BigQuery raw_pos_orders (Batch Load Job)
# ---------------------------------------------------------------------------

def load_pos_to_bq(
    run_date: str,
    valid_files: list[dict[str, Any]],
    column_aliases: dict[str, str] | None = None,
) -> int:
    """Idempotently reloads `order_date = run_date` into datasathi.raw_pos_orders."""
    cfg = _cfg()
    bq = _get_bq()
    storage_client = _get_storage()
    bucket = storage_client.bucket(cfg["gcs_bucket"])
    table_id = f"{cfg['project_id']}.{cfg['bq_dataset']}.raw_pos_orders"
    aliases = column_aliases or {}

    # 1. Idempotent single-partition delete
    delete_sql = f"DELETE FROM `{table_id}` WHERE order_date = @run_date"
    delete_job = bq.query(
        delete_sql,
        job_config=bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("run_date", "DATE", run_date)],
            labels=BQ_JOB_LABELS,
        ),
    )
    delete_job.result()

    if not valid_files:
        logger.warning("Stage 2 load_pos_to_bq(%s): 0 valid files to load.", run_date)
        return 0

    # 2. Normalize all valid CSV files into one combined CSV buffer with exact BQ schema
    ingested_at = _utc_now_iso(microseconds=True)
    out_text = io.StringIO()
    writer = csv.writer(out_text)
    writer.writerow(
        [
            "order_date",
            "order_id",
            "store_id",
            "city",
            "category",
            "order_ts",
            "amount_inr",
            "source_file",
            "ingested_at",
        ]
    )

    row_count = 0
    for fmeta in valid_files:
        raw_text = fmeta.get("_csv_text")
        if raw_text is None:
            blob = bucket.blob(fmeta["blob_name"])
            raw_text = blob.download_as_text(encoding="utf-8-sig")
        reader = csv.reader(io.StringIO(raw_text))
        header = next(reader, None)
        if not header:
            continue
        mapped_cols = [aliases.get(c.strip(), c.strip()) for c in header]
        col_idx = {col: idx for idx, col in enumerate(mapped_cols)}

        i_order_id = col_idx["order_id"]
        i_store_id = col_idx["store_id"]
        i_city = col_idx["city"]
        i_category = col_idx["category"]
        i_order_ts = col_idx["order_ts"]
        i_amount = col_idx["amount_inr"]
        src_uri = fmeta["source_file"]

        for row in reader:
            if not row:
                continue
            writer.writerow(
                [
                    run_date,
                    row[i_order_id].strip(),
                    row[i_store_id].strip(),
                    row[i_city].strip(),
                    row[i_category].strip(),
                    row[i_order_ts].strip(),
                    row[i_amount].strip(),
                    src_uri,
                    ingested_at,
                ]
            )
            row_count += 1

    # 3. Single batch Load Job (avoids BigQuery streaming buffer completely!)
    csv_bytes = io.BytesIO(out_text.getvalue().encode("utf-8"))
    load_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.CSV,
        skip_leading_rows=1,
        schema=RAW_ORDERS_SCHEMA,
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
        labels=BQ_JOB_LABELS,
    )
    load_job = bq.load_table_from_file(csv_bytes, table_id, job_config=load_config)
    load_job.result()

    logger.info(
        "Stage 2 load_pos_to_bq(%s): loaded %d rows from %d files into %s",
        run_date,
        row_count,
        len(valid_files),
        table_id,
    )
    return row_count


# ---------------------------------------------------------------------------
# Stage 3: Idempotent Rebuild of datasathi.mart_city_revenue
# ---------------------------------------------------------------------------

def build_city_mart(run_date: str) -> dict[str, dict[str, Any]]:
    """Idempotently rebuilds `order_date = run_date` in datasathi.mart_city_revenue in a single BQ script."""
    cfg = _cfg()
    bq = _get_bq()
    raw_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.raw_pos_orders"
    mart_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.mart_city_revenue"

    params = [bigquery.ScalarQueryParameter("run_date", "DATE", run_date)]

    script_sql = f"""
        DELETE FROM `{mart_table}` WHERE order_date = @run_date;

        INSERT INTO `{mart_table}` (
          order_date,
          city,
          category,
          active_stores,
          expected_stores,
          order_count,
          total_revenue_inr,
          updated_at
        )
        WITH city_stores AS (
          SELECT
            order_date,
            city,
            COUNT(DISTINCT store_id) AS active_stores
          FROM `{raw_table}`
          WHERE order_date = @run_date
          GROUP BY order_date, city
        ),
        cat_agg AS (
          SELECT
            order_date,
            city,
            category,
            COUNT(order_id) AS order_count,
            SUM(amount_inr) AS total_revenue_inr
          FROM `{raw_table}`
          WHERE order_date = @run_date
          GROUP BY order_date, city, category
        )
        SELECT
          c.order_date,
          c.city,
          c.category,
          s.active_stores,
          CASE c.city
            WHEN 'Mumbai' THEN 80
            WHEN 'Delhi' THEN 90
            WHEN 'Bengaluru' THEN 85
            WHEN 'Kolkata' THEN 100
            ELSE s.active_stores
          END AS expected_stores,
          c.order_count,
          c.total_revenue_inr,
          CURRENT_TIMESTAMP() AS updated_at
        FROM cat_agg c
        JOIN city_stores s
          ON c.order_date = s.order_date
         AND c.city = s.city;

        SELECT
          city,
          MAX(active_stores) AS active_stores,
          MAX(expected_stores) AS expected_stores,
          SUM(order_count) AS order_count,
          CAST(SUM(total_revenue_inr) AS FLOAT64) AS total_revenue_inr
        FROM `{mart_table}`
        WHERE order_date = @run_date
        GROUP BY city
        ORDER BY city;
    """
    rows = bq.query(
        script_sql,
        job_config=bigquery.QueryJobConfig(query_parameters=params, labels=BQ_JOB_LABELS),
    ).result()

    summary: dict[str, dict[str, Any]] = {}
    for r in rows:
        summary[r["city"]] = {
            "active_stores": int(r["active_stores"]),
            "expected_stores": int(r["expected_stores"]),
            "order_count": int(r["order_count"]),
            "total_revenue_inr": round(float(r["total_revenue_inr"]), 2),
        }

    logger.info("Stage 3 build_city_mart(%s): %s", run_date, summary)
    return summary


# ---------------------------------------------------------------------------
# Stage 4: Run DQ Checks & Log to datasathi.dq_results
# ---------------------------------------------------------------------------

def run_dq_checks(
    run_date: str,
    run_id: str,
    schema_failures: list[dict[str, Any]],
    valid_files: list[dict[str, Any]] | None = None,
    column_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Runs schema_validation, store_coverage, and null_check and inserts rows into dq_results."""
    cfg = _cfg()
    bq = _get_bq()
    raw_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.raw_pos_orders"
    mart_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.mart_city_revenue"
    dq_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.dq_results"
    params = [bigquery.ScalarQueryParameter("run_date", "DATE", run_date)]

    # 1. Single combined query for city store coverage + null violations
    dq_check_rows = list(
        bq.query(
            f"""
            SELECT
              city,
              COUNT(DISTINCT store_id) AS active_stores,
              COUNTIF(
                order_id IS NULL OR order_id = ''
                OR store_id IS NULL OR store_id = ''
                OR amount_inr IS NULL
              ) AS null_violations
            FROM `{raw_table}`
            WHERE order_date = @run_date
            GROUP BY city
            """,
            job_config=bigquery.QueryJobConfig(query_parameters=params, labels=BQ_JOB_LABELS),
        ).result()
    )
    active_by_city: dict[str, int] = {r["city"]: int(r["active_stores"]) for r in dq_check_rows}
    null_violations = sum(int(r["null_violations"]) for r in dq_check_rows)

    # Index schema failures by city
    schema_fails_by_city: dict[str, list[dict[str, Any]]] = {}
    for sf in schema_failures:
        schema_fails_by_city.setdefault(sf["city"], []).append(sf)

    # Determine per-city and overall trust_verdict
    any_broken = False
    any_failed = bool(schema_failures) or (null_violations > 0)
    affected_cities: list[str] = []
    failed_checks_payload: list[dict[str, Any]] = []

    for sf in schema_failures:
        failed_checks_payload.append(
            {
                "check_name": "schema_validation",
                "source_file": sf["source_file"],
                "details": sf["details"],
            }
        )
        if sf["city"] not in affected_cities and sf["city"] in EXPECTED_STORES:
            affected_cities.append(sf["city"])

    city_coverage_status: dict[str, tuple[str, str, int, int]] = {}
    for city, expected in EXPECTED_STORES.items():
        active = active_by_city.get(city, 0)
        ratio = active / max(expected, 1)
        pct = int(round(ratio * 100))
        missing_pct = max(0, 100 - pct)

        if active == 0:
            any_broken = True
            any_failed = True
            city_coverage_status[city] = ("FAIL", "BROKEN", active, pct)
        elif ratio < STORE_COVERAGE_THRESHOLD:
            any_failed = True
            city_coverage_status[city] = ("FAIL", "PARTIAL", active, pct)
        else:
            city_coverage_status[city] = ("PASS", "TRUSTED", active, pct)

        if city_coverage_status[city][0] == "FAIL":
            if city not in affected_cities:
                affected_cities.append(city)
            failed_checks_payload.append(
                {
                    "check_name": "store_coverage",
                    "city": city,
                    "details": f"{active} of {expected} stores loaded ({missing_pct}% missing)",
                }
            )

    if null_violations > 0:
        failed_checks_payload.append(
            {
                "check_name": "null_check",
                "city": "ALL",
                "details": f"{null_violations} null/empty order_id, store_id, or amount_inr rows found",
            }
        )

    if any_broken:
        overall_verdict = "BROKEN"
    elif any_failed:
        overall_verdict = "PARTIAL"
    else:
        overall_verdict = "TRUSTED"

    # Build dq_results rows covering EVERY (city, check_name) so latest QUALIFY supersedes prior FAILs
    check_ts = _utc_now_iso(microseconds=True)
    expected_header_str = ",".join(EXPECTED_COLUMNS)
    alias_suffix = ""
    if column_aliases:
        alias_pairs = ", ".join(f"{k}->{v}" for k, v in column_aliases.items())
        alias_suffix = f" (aliases: {alias_pairs})"

    valid_by_city: dict[str, str] = {}
    for vf in valid_files or []:
        valid_by_city[vf["city"]] = vf["source_file"]

    dq_rows: list[dict[str, Any]] = []
    for city, expected in EXPECTED_STORES.items():
        # 1) schema_validation row per city
        city_sfs = schema_fails_by_city.get(city, [])
        if city_sfs:
            sf0 = city_sfs[0]
            city_schema_verdict = "BROKEN" if active_by_city.get(city, 0) == 0 else "PARTIAL"
            dq_rows.append(
                {
                    "check_ts": check_ts,
                    "run_date": run_date,
                    "pipeline_id": cfg["pipeline_id"],
                    "run_id": run_id,
                    "city": city,
                    "check_name": "schema_validation",
                    "status": "FAIL",
                    "trust_verdict": city_schema_verdict,
                    "observed_value": sf0["observed_value"],
                    "expected_value": expected_header_str,
                    "source_file": sf0["source_file"],
                }
            )
        else:
            default_src = (
                f"gs://{cfg['gcs_bucket']}/pos_raw/dt={run_date}/kolkata_east_orders.csv"
                if city == "Kolkata"
                else valid_by_city.get(
                    city, f"gs://{cfg['gcs_bucket']}/pos_raw/dt={run_date}/{city.lower()}_orders.csv"
                )
            )
            dq_rows.append(
                {
                    "check_ts": check_ts,
                    "run_date": run_date,
                    "pipeline_id": cfg["pipeline_id"],
                    "run_id": run_id,
                    "city": city,
                    "check_name": "schema_validation",
                    "status": "PASS",
                    "trust_verdict": "TRUSTED",
                    "observed_value": f"6/6 expected columns matched{alias_suffix}",
                    "expected_value": expected_header_str,
                    "source_file": default_src,
                }
            )

        # 2) store_coverage row per city
        cov_status, cov_verdict, active, pct = city_coverage_status[city]
        min_req = int(expected * STORE_COVERAGE_THRESHOLD)
        cov_source = (
            city_sfs[0]["source_file"]
            if city_sfs
            else (
                f"gs://{cfg['gcs_bucket']}/pos_raw/dt={run_date}/kolkata_east_orders.csv"
                if city == "Kolkata"
                else f"gs://{cfg['gcs_bucket']}/pos_raw/dt={run_date}/{city.lower()}_orders.csv"
            )
        )
        dq_rows.append(
            {
                "check_ts": check_ts,
                "run_date": run_date,
                "pipeline_id": cfg["pipeline_id"],
                "run_id": run_id,
                "city": city,
                "check_name": "store_coverage",
                "status": cov_status,
                "trust_verdict": cov_verdict,
                "observed_value": f"{active}/{expected} stores ({pct}%)",
                "expected_value": f">= {min_req}/{expected} stores (95%)",
                "source_file": cov_source,
            }
        )

    # 3) null_check row across ALL
    dq_rows.append(
        {
            "check_ts": check_ts,
            "run_date": run_date,
            "pipeline_id": cfg["pipeline_id"],
            "run_id": run_id,
            "city": "ALL",
            "check_name": "null_check",
            "status": "FAIL" if null_violations > 0 else "PASS",
            "trust_verdict": overall_verdict,
            "observed_value": f"{null_violations} nulls",
            "expected_value": "0 nulls",
            "source_file": f"{cfg['bq_dataset']}.raw_pos_orders",
        }
    )

    # Batch JSON load into dq_results (zero streaming buffer)
    load_config = bigquery.LoadJobConfig(
        schema=DQ_RESULTS_SCHEMA,
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
        labels=BQ_JOB_LABELS,
    )
    load_job = bq.load_table_from_json(dq_rows, dq_table, job_config=load_config)
    load_job.result()

    logger.info(
        "Stage 4 run_dq_checks(%s): verdict=%s, failed=%d, affected_cities=%s",
        run_date,
        overall_verdict,
        len(failed_checks_payload),
        affected_cities,
    )
    return {
        "overall_trust_verdict": overall_verdict,
        "affected_cities": affected_cities,
        "failed_checks": failed_checks_payload,
        "dq_rows_written": len(dq_rows),
    }


# ---------------------------------------------------------------------------
# Stage 5: Publish Status Event to Pub/Sub
# ---------------------------------------------------------------------------

def publish_status_event(payload: dict[str, Any]) -> str | None:
    """Publishes the JSON event payload to Pub/Sub topic `datasathi-pipeline-alerts`."""
    cfg = _cfg()
    try:
        publisher = _get_publisher()
        topic_path = publisher.topic_path(cfg["project_id"], cfg["pubsub_topic"])
        data = json.dumps(payload, default=str).encode("utf-8")
        future = publisher.publish(
            topic_path,
            data=data,
            event_type=str(payload.get("event_type", "")),
            trust_verdict=str(payload.get("trust_verdict", "")),
            run_date=str(payload.get("run_date", "")),
        )
        msg_id = future.result(timeout=15)
        logger.info("Stage 5 publish_status_event: published msg_id=%s to %s", msg_id, topic_path)
        return msg_id
    except Exception as exc:
        logger.warning("Stage 5 publish_status_event failed (non-fatal): %s", exc)
        return None


# ---------------------------------------------------------------------------
# Main Public Contract: run_pipeline & estimate_backfill_dry_run
# ---------------------------------------------------------------------------

def run_pipeline(
    run_date: str,
    mode: str = "daily",
    column_aliases: dict[str, str] | None = None,
    incident_id: str | None = None,
) -> dict[str, Any]:
    """Executes all 5 real GCP stages sequentially and returns the exact Pub/Sub event dict."""
    t0 = time.monotonic()
    cfg = _cfg()
    start_ts = _utc_now_iso(microseconds=False)
    run_id = f"{mode}__{start_ts}"
    aliases = column_aliases or {}

    # Stage 1: Validate GCS CSV headers
    valid_files, schema_failures = check_gcs_files(run_date=run_date, column_aliases=aliases)

    # Stage 2: Idempotent load of valid files to BigQuery raw_pos_orders
    rows_loaded = load_pos_to_bq(
        run_date=run_date,
        valid_files=valid_files,
        column_aliases=aliases,
    )

    # Stage 3: Idempotent rebuild of mart_city_revenue
    mart_summary = build_city_mart(run_date=run_date)

    # Stage 4: Run DQ checks & log into dq_results
    dq_summary = run_dq_checks(
        run_date=run_date,
        run_id=run_id,
        schema_failures=schema_failures,
        valid_files=valid_files,
        column_aliases=aliases,
    )

    verdict = dq_summary["overall_trust_verdict"]
    failed_checks = dq_summary["failed_checks"]
    affected_cities = dq_summary["affected_cities"]
    event_ts = _utc_now_iso(microseconds=False)
    affected_tables = [
        f"{cfg['bq_dataset']}.raw_pos_orders",
        f"{cfg['bq_dataset']}.mart_city_revenue",
    ]

    if verdict != "TRUSTED":
        resolved_inc_id = incident_id or f"INC-{run_date.replace('-', '')}-001"
        payload: dict[str, Any] = {
            "event_type": "PIPELINE_FAILURE",
            "status": "FAILED",
            "incident_id": resolved_inc_id,
            "pipeline_id": cfg["pipeline_id"],
            "run_id": run_id,
            "run_date": run_date,
            "severity": "P2",
            "trust_verdict": verdict,
            "affected_cities": affected_cities,
            "failed_checks": failed_checks,
            "affected_tables": affected_tables,
            "affected_dashboards": list(AFFECTED_DASHBOARDS),
            "timestamp": event_ts,
        }
    else:
        payload = {
            "event_type": "PIPELINE_RECOVERED" if (mode == "backfill" or incident_id) else "PIPELINE_RECOVERED",
            "status": "SUCCESS",
            "incident_id": incident_id,
            "pipeline_id": cfg["pipeline_id"],
            "run_id": run_id,
            "run_date": run_date,
            "severity": "RESOLVED" if (mode == "backfill" or incident_id) else "NONE",
            "trust_verdict": "TRUSTED",
            "affected_cities": [],
            "failed_checks": [],
            "affected_tables": affected_tables,
            "affected_dashboards": list(AFFECTED_DASHBOARDS) if mode == "backfill" else [],
            "timestamp": event_ts,
        }
        if aliases:
            payload["column_aliases_applied"] = aliases

    # Stage 5: Publish exact payload to Pub/Sub
    pubsub_msg_id = publish_status_event(payload)

    # Helpful non-breaking telemetry fields (matches adapter expectations)
    elapsed_sec = round(time.monotonic() - t0, 2)
    payload["adapter_mode"] = "real"
    payload["pubsub_message_id"] = pubsub_msg_id
    payload["rows_loaded"] = rows_loaded
    payload["mart_summary"] = mart_summary
    payload["duration_seconds"] = elapsed_sec

    logger.info(
        "run_pipeline(%s, mode=%s) finished in %.2fs -> status=%s verdict=%s",
        run_date,
        mode,
        elapsed_sec,
        payload["status"],
        payload["trust_verdict"],
    )
    return payload


def estimate_backfill_dry_run(run_date: str) -> dict[str, Any]:
    """Runs a real BigQuery QueryJobConfig(dry_run=True) on the mart rebuild query for `run_date`."""
    cfg = _cfg()
    bq = _get_bq()
    raw_table = f"{cfg['project_id']}.{cfg['bq_dataset']}.raw_pos_orders"

    sql = f"""
        WITH city_stores AS (
          SELECT order_date, city, COUNT(DISTINCT store_id) AS active_stores
          FROM `{raw_table}`
          WHERE order_date = @run_date
          GROUP BY order_date, city
        ),
        cat_agg AS (
          SELECT order_date, city, category,
                 COUNT(order_id) AS order_count,
                 SUM(amount_inr) AS total_revenue_inr
          FROM `{raw_table}`
          WHERE order_date = @run_date
          GROUP BY order_date, city, category
        )
        SELECT c.order_date, c.city, c.category, s.active_stores, c.order_count, c.total_revenue_inr
        FROM cat_agg c
        JOIN city_stores s ON c.order_date = s.order_date AND c.city = s.city
    """
    job_config = bigquery.QueryJobConfig(
        dry_run=True,
        use_query_cache=False,
        query_parameters=[bigquery.ScalarQueryParameter("run_date", "DATE", run_date)],
        labels=BQ_JOB_LABELS,
    )
    job = bq.query(sql, job_config=job_config)
    bytes_processed = int(job.total_bytes_processed or 0)
    mb_processed = round(bytes_processed / (1024**2), 2)
    gb_processed = round(bytes_processed / (1024**3), 4)
    # BigQuery on-demand ~$6.25/TiB ≈ ₹525/TiB
    cost_inr = round((bytes_processed / (1024**4)) * 525.0, 2)

    return {
        "run_date": run_date,
        "partition_scope": f"order_date = '{run_date}' (single partition)",
        "bytes_processed": bytes_processed,
        "mb_processed": mb_processed,
        "gb_processed": gb_processed,
        "estimated_cost_inr": max(cost_inr, 0.01),
        "source": "bigquery_real_dry_run",
    }


def _parse_aliases(alias_args: list[str] | None) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for item in alias_args or []:
        for pair in item.split(","):
            pair = pair.strip()
            if not pair:
                continue
            if ":" in pair:
                src, dst = pair.split(":", 1)
            elif "=" in pair:
                src, dst = pair.split("=", 1)
            else:
                raise ValueError(f"Invalid alias format '{pair}'; expected src:dst (e.g. outlet_id:store_id)")
            aliases[src.strip()] = dst.strip()
    return aliases


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="DataSathi Pure-Python POS Pipeline Runner")
    parser.add_argument("--date", required=True, help="Partition run date in YYYY-MM-DD format")
    parser.add_argument("--mode", choices=["daily", "backfill"], default="daily")
    parser.add_argument(
        "--aliases",
        action="append",
        default=[],
        help="Column aliases in src:dst format (e.g. outlet_id:store_id)",
    )
    parser.add_argument("--incident-id", default=None, help="Existing incident ID (for backfill)")
    parser.add_argument("--dry-run", action="store_true", help="Only run BigQuery dry-run cost estimate")
    args = parser.parse_args()

    if args.dry_run:
        res = estimate_backfill_dry_run(args.date)
    else:
        aliases = _parse_aliases(args.aliases)
        res = run_pipeline(
            run_date=args.date,
            mode=args.mode,
            column_aliases=aliases or None,
            incident_id=args.incident_id,
        )

    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
