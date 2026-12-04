"""DataSathi Phase 1 — Synthetic Indian Retail POS Data Seeder & Scenario #1 Injector.

Generates realistic daily Indian retail POS CSVs for 4 cities (5 feeds) across 4 categories,
uploads them to GCS (`gs://datasathi-pos-data-<PROJECT_ID>/pos_raw/dt=YYYY-MM-DD/<feed>.csv`),
and triggers `pipeline.pipeline_runner.run_pipeline(...)`.

Required importable functions (contract with app/tools/pipeline_adapter.py):
  - seed_clean_history(end_date: str, days: int = 7) -> dict
  - inject_scenario1_failure(run_date: str) -> dict
  - reset_to_clean(run_date: str) -> dict
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import random
from datetime import date, datetime, timedelta
from typing import Any

from dotenv import load_dotenv
from google.cloud import storage

from pipeline.pipeline_runner import EXPECTED_COLUMNS, run_pipeline

load_dotenv()

logger = logging.getLogger(__name__)

# 5 daily POS vendor CSV feeds (355 total stores across 4 cities)
# Kolkata = 62 West + 38 East = 100 stores (East is 38% of Kolkata stores & ~38% of Kolkata revenue)
FEEDS: list[dict[str, Any]] = [
    {
        "filename": "mumbai_orders.csv",
        "city": "Mumbai",
        "store_prefix": "MUM",
        "start_idx": 1,
        "store_count": 80,
        "rev_scale": 1.24,  # ~₹33 Lakhs/day across 80 stores
    },
    {
        "filename": "delhi_orders.csv",
        "city": "Delhi",
        "store_prefix": "DEL",
        "start_idx": 1,
        "store_count": 90,
        "rev_scale": 1.22,  # ~₹36.5 Lakhs/day across 90 stores
    },
    {
        "filename": "bengaluru_orders.csv",
        "city": "Bengaluru",
        "store_prefix": "BLR",
        "start_idx": 1,
        "store_count": 85,
        "rev_scale": 1.19,  # ~₹33.7 Lakhs/day across 85 stores
    },
    {
        "filename": "kolkata_west_orders.csv",
        "city": "Kolkata",
        "store_prefix": "KOL_W",
        "start_idx": 1,
        "store_count": 62,
        "rev_scale": 1.00,  # ~₹16.4 Lakhs/day across 62 West stores
    },
    {
        "filename": "kolkata_east_orders.csv",
        "city": "Kolkata",
        "store_prefix": "KOL_E",
        "start_idx": 63,
        "store_count": 38,
        "rev_scale": 1.00,  # ~₹10.0 Lakhs/day across 38 East stores (total Kolkata ~₹26.4 Lakhs/day)
    },
]

# Calibrated per-store-per-day order counts & ticket sizes (INR) across 4 categories.
# At rev_scale=1.00, 1 store produces ~₹26,400/day -> 100 Kolkata stores ≈ ₹26.40 Lakhs/day!
CATEGORY_PROFILES: list[dict[str, Any]] = [
    {"category": "Electronics", "orders_per_store": 4, "min_amt": 2000, "max_amt": 3200},  # ~₹10,400/store
    {"category": "Apparel",     "orders_per_store": 6, "min_amt": 900,  "max_amt": 1400},  # ~₹6,900/store
    {"category": "Groceries",   "orders_per_store": 9, "min_amt": 420,  "max_amt": 740},   # ~₹5,220/store
    {"category": "Home",        "orders_per_store": 3, "min_amt": 1000, "max_amt": 1600},  # ~₹3,900/store
]

_storage_client: storage.Client | None = None


def _cfg() -> dict[str, str]:
    project_id = os.getenv("GCP_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT", "")
    return {
        "project_id": project_id,
        "gcs_bucket": os.getenv("GCS_BUCKET", f"datasathi-pos-data-{project_id}"),
    }


def _get_storage() -> storage.Client:
    global _storage_client
    if _storage_client is None:
        _storage_client = storage.Client(project=_cfg()["project_id"])
    return _storage_client


def _deterministic_rng(run_date: str, feed_name: str) -> random.Random:
    seed_hex = hashlib.sha256(f"datasathi:{run_date}:{feed_name}".encode("utf-8")).hexdigest()[:16]
    return random.Random(int(seed_hex, 16))


def _generate_feed_csv(
    run_date: str,
    feed: dict[str, Any],
    store_col_name: str = "store_id",
) -> tuple[str, int]:
    """Generates a deterministic, realistic POS CSV for one feed on `run_date`."""
    rng = _deterministic_rng(run_date, feed["filename"])
    # Mild realistic day-to-day retail demand factor (0.96 .. 1.05)
    day_factor = 0.96 + (rng.random() * 0.09)
    scale = feed["rev_scale"] * day_factor

    header = [store_col_name if c == "store_id" else c for c in EXPECTED_COLUMNS]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)

    dt_compact = run_date.replace("-", "")
    prefix = feed["store_prefix"]
    city = feed["city"]
    start_idx = feed["start_idx"]
    store_count = feed["store_count"]

    seq = 1
    row_count = 0
    for i in range(start_idx, start_idx + store_count):
        store_id = f"{prefix}_{i:03d}"
        for prof in CATEGORY_PROFILES:
            category = prof["category"]
            n_orders = prof["orders_per_store"]
            for _ in range(n_orders):
                # Store operating hours 09:00 .. 21:59 IST -> 03:30 .. 16:29 UTC
                hour = rng.randint(4, 15)
                minute = rng.randint(0, 59)
                second = rng.randint(0, 59)
                order_ts = f"{run_date}T{hour:02d}:{minute:02d}:{second:02d}Z"
                raw_amt = rng.uniform(prof["min_amt"], prof["max_amt"]) * scale
                amount_inr = f"{round(raw_amt, 2):.2f}"
                order_id = f"ORD-{dt_compact}-{prefix}-{seq:06d}"
                writer.writerow([order_id, store_id, city, category, order_ts, amount_inr])
                seq += 1
                row_count += 1

    return buf.getvalue(), row_count


def _upload_feed(run_date: str, filename: str, csv_content: str) -> str:
    cfg = _cfg()
    bucket_name = cfg["gcs_bucket"]
    blob_path = f"pos_raw/dt={run_date}/{filename}"
    bucket = _get_storage().bucket(bucket_name)
    blob = bucket.blob(blob_path)
    blob.upload_from_string(csv_content, content_type="text/csv")
    uri = f"gs://{bucket_name}/{blob_path}"
    logger.info("Uploaded %s (%d bytes)", uri, len(csv_content.encode("utf-8")))
    return uri


def _ensure_clean_feeds_exist(run_date: str, skip_filename: str | None = None) -> list[str]:
    """Ensures all clean feeds (except `skip_filename` if provided) exist in GCS for `run_date`."""
    cfg = _cfg()
    bucket = _get_storage().bucket(cfg["gcs_bucket"])
    uploaded: list[str] = []
    for feed in FEEDS:
        if skip_filename and feed["filename"] == skip_filename:
            continue
        blob_path = f"pos_raw/dt={run_date}/{feed['filename']}"
        if not bucket.blob(blob_path).exists():
            csv_text, _ = _generate_feed_csv(run_date, feed, store_col_name="store_id")
            uploaded.append(_upload_feed(run_date, feed["filename"], csv_text))
    return uploaded


def _get_feed(filename: str) -> dict[str, Any]:
    for f in FEEDS:
        if f["filename"] == filename:
            return f
    raise ValueError(f"Unknown feed: {filename}")


# ---------------------------------------------------------------------------
# Required Importable Functions
# ---------------------------------------------------------------------------

def seed_clean_history(end_date: str, days: int = 7) -> dict[str, Any]:
    """Generates `days` clean daily CSV sets up to `end_date`, uploads to GCS,
    and runs `run_pipeline` for each day so BigQuery has `days` clean days of history.
    """
    end_dt = date.fromisoformat(end_date)
    dates = [(end_dt - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]

    daily_results: list[dict[str, Any]] = []
    for dt in dates:
        logger.info("Seeding clean POS feeds for %s ...", dt)
        for feed in FEEDS:
            csv_text, _ = _generate_feed_csv(dt, feed, store_col_name="store_id")
            _upload_feed(dt, feed["filename"], csv_text)
        res = run_pipeline(run_date=dt, mode="daily")
        daily_results.append(
            {
                "run_date": dt,
                "status": res["status"],
                "trust_verdict": res["trust_verdict"],
                "rows_loaded": res.get("rows_loaded"),
                "kolkata": res.get("mart_summary", {}).get("Kolkata"),
                "duration_seconds": res.get("duration_seconds"),
            }
        )

    return {
        "action": "seed_clean_history",
        "end_date": end_date,
        "days_seeded": len(dates),
        "dates": dates,
        "results": daily_results,
    }


def inject_scenario1_failure(run_date: str) -> dict[str, Any]:
    """Uploads a drifted `kolkata_east_orders.csv` (renaming `store_id` -> `outlet_id`)
    for `run_date` to GCS, then runs `run_pipeline(run_date, mode='daily')` and returns the result.
    """
    # Ensure the other 4 clean feeds exist for run_date so only Kolkata East fails
    _ensure_clean_feeds_exist(run_date, skip_filename="kolkata_east_orders.csv")

    east_feed = _get_feed("kolkata_east_orders.csv")
    drifted_csv, row_count = _generate_feed_csv(run_date, east_feed, store_col_name="outlet_id")
    uri = _upload_feed(run_date, "kolkata_east_orders.csv", drifted_csv)
    logger.warning(
        "Injected Scenario #1 schema drift (store_id -> outlet_id) into %s (%d rows)",
        uri,
        row_count,
    )

    return run_pipeline(run_date=run_date, mode="daily")


def reset_to_clean(run_date: str) -> dict[str, Any]:
    """Re-uploads a clean `kolkata_east_orders.csv` (with `store_id`) for `run_date`,
    runs `run_pipeline(run_date, mode='daily')`, and restores TRUSTED state.
    """
    _ensure_clean_feeds_exist(run_date, skip_filename="kolkata_east_orders.csv")

    east_feed = _get_feed("kolkata_east_orders.csv")
    clean_csv, row_count = _generate_feed_csv(run_date, east_feed, store_col_name="store_id")
    uri = _upload_feed(run_date, "kolkata_east_orders.csv", clean_csv)
    logger.info("Restored clean schema (store_id) to %s (%d rows)", uri, row_count)

    return run_pipeline(run_date=run_date, mode="daily")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="DataSathi POS Synthetic Seeder & Scenario #1 Injector")
    parser.add_argument(
        "--date",
        default=os.getenv("DEFAULT_RUN_DATE", "2026-12-05"),
        help="Target run date (YYYY-MM-DD), default 2026-12-05",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--seed-days", type=int, help="Seed N clean days ending on --date")
    group.add_argument(
        "--inject-scenario1",
        action="store_true",
        help="Inject Scenario #1 schema drift (store_id -> outlet_id) in kolkata_east_orders.csv",
    )
    group.add_argument(
        "--reset",
        action="store_true",
        help="Reset kolkata_east_orders.csv to clean schema and restore TRUSTED state",
    )
    args = parser.parse_args()

    if args.seed_days:
        result = seed_clean_history(end_date=args.date, days=args.seed_days)
    elif args.inject_scenario1:
        result = inject_scenario1_failure(run_date=args.date)
    else:
        result = reset_to_clean(run_date=args.date)

    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
