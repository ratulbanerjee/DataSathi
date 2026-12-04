"""Phase 1 Pipeline & BigQuery Adapter (Stub-to-Live seamlessly controlled by USE_REAL_PIPELINE).

Matches the exact function signatures and JSON/table contracts in pipeline_handoff_scenario1.md:
- scripts.seed_and_inject: inject_scenario1_failure(run_date), reset_to_clean(run_date), seed_clean_history(...)
- pipeline.pipeline_runner: run_pipeline(run_date, mode, column_aliases, incident_id), estimate_backfill_dry_run(run_date)
"""

from __future__ import annotations

import importlib
import logging
import threading
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)

EXPECTED_STORES = {
    "Mumbai": 80,
    "Delhi": 90,
    "Bengaluru": 85,
    "Kolkata": 100,
}

# Clean baseline daily mart figures (INR) — realistic Indian retail POS numbers
# Kolkata total across 100 stores ≈ ₹26.40 Lakhs; dropping 38 East stores drops it to ≈ ₹16.37 Lakhs (~38% drop!)
_CLEAN_MART_TEMPLATE = [
    # Mumbai (80 stores)
    {"city": "Mumbai", "category": "Electronics", "active_stores": 80, "expected_stores": 80, "order_count": 412, "total_revenue_inr": 1345000.0},
    {"city": "Mumbai", "category": "Apparel", "active_stores": 80, "expected_stores": 80, "order_count": 620, "total_revenue_inr": 842000.0},
    {"city": "Mumbai", "category": "Groceries", "active_stores": 80, "expected_stores": 80, "order_count": 980, "total_revenue_inr": 618000.0},
    {"city": "Mumbai", "category": "Home", "active_stores": 80, "expected_stores": 80, "order_count": 295, "total_revenue_inr": 512000.0},
    # Delhi (90 stores)
    {"city": "Delhi", "category": "Electronics", "active_stores": 90, "expected_stores": 90, "order_count": 455, "total_revenue_inr": 1480000.0},
    {"city": "Delhi", "category": "Apparel", "active_stores": 90, "expected_stores": 90, "order_count": 690, "total_revenue_inr": 935000.0},
    {"city": "Delhi", "category": "Groceries", "active_stores": 90, "expected_stores": 90, "order_count": 1040, "total_revenue_inr": 672000.0},
    {"city": "Delhi", "category": "Home", "active_stores": 90, "expected_stores": 90, "order_count": 325, "total_revenue_inr": 564000.0},
    # Bengaluru (85 stores)
    {"city": "Bengaluru", "category": "Electronics", "active_stores": 85, "expected_stores": 85, "order_count": 448, "total_revenue_inr": 1425000.0},
    {"city": "Bengaluru", "category": "Apparel", "active_stores": 85, "expected_stores": 85, "order_count": 605, "total_revenue_inr": 815000.0},
    {"city": "Bengaluru", "category": "Groceries", "active_stores": 85, "expected_stores": 85, "order_count": 920, "total_revenue_inr": 594000.0},
    {"city": "Bengaluru", "category": "Home", "active_stores": 85, "expected_stores": 85, "order_count": 310, "total_revenue_inr": 538000.0},
    # Kolkata (100 stores total: 62 West + 38 East -> ₹26,40,000 total)
    {"city": "Kolkata", "category": "Electronics", "active_stores": 100, "expected_stores": 100, "order_count": 390, "total_revenue_inr": 1040000.0},
    {"city": "Kolkata", "category": "Apparel", "active_stores": 100, "expected_stores": 100, "order_count": 560, "total_revenue_inr": 690000.0},
    {"city": "Kolkata", "category": "Groceries", "active_stores": 100, "expected_stores": 100, "order_count": 880, "total_revenue_inr": 520000.0},
    {"city": "Kolkata", "category": "Home", "active_stores": 100, "expected_stores": 100, "order_count": 260, "total_revenue_inr": 390000.0},
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PipelineAdapter:
    """Calls Phase 1 real pipeline when USE_REAL_PIPELINE=true, else high-fidelity stub."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bq_client: Any = None
        self._stub_broken_kolkata: bool = False
        self._stub_run_date: str = get_settings().default_run_date
        self._stub_last_run_id: str = f"daily__{self._stub_run_date}T13:30:00Z"

    def _get_bq(self):
        if self._bq_client is None:
            from google.cloud import bigquery

            s = get_settings()
            self._bq_client = bigquery.Client(project=s.gcp_project_id, location=s.gcp_region)
        return self._bq_client

    def _real_enabled(self) -> bool:
        return get_settings().use_real_pipeline

    def _import_optional(self, module_name: str):
        try:
            return importlib.import_module(module_name)
        except Exception as exc:
            logger.warning("Could not import %s (falling back to stub): %s", module_name, exc)
            return None

    def inject_scenario1_failure(self, run_date: str) -> dict[str, Any]:
        settings = get_settings()
        if self._real_enabled():
            mod = self._import_optional("scripts.seed_and_inject")
            if mod and hasattr(mod, "inject_scenario1_failure"):
                return mod.inject_scenario1_failure(run_date)

        now = _utc_now()
        run_id = f"daily__{now}"
        with self._lock:
            self._stub_broken_kolkata = True
            self._stub_run_date = run_date
            self._stub_last_run_id = run_id

        incident_id = f"INC-{run_date.replace('-', '')}-001"
        return {
            "event_type": "PIPELINE_FAILURE",
            "status": "FAILED",
            "incident_id": incident_id,
            "pipeline_id": settings.pipeline_id,
            "run_id": run_id,
            "run_date": run_date,
            "severity": "P2",
            "trust_verdict": "PARTIAL",
            "affected_cities": ["Kolkata"],
            "failed_checks": [
                {
                    "check_name": "schema_validation",
                    "source_file": f"gs://{settings.gcs_bucket}/pos_raw/dt={run_date}/kolkata_east_orders.csv",
                    "details": "Missing expected column 'store_id'; found unexpected column 'outlet_id'",
                },
                {
                    "check_name": "store_coverage",
                    "city": "Kolkata",
                    "details": "62 of 100 stores loaded (38% missing)",
                },
            ],
            "affected_tables": [
                f"{settings.bq_dataset}.raw_pos_orders",
                f"{settings.bq_dataset}.mart_city_revenue",
            ],
            "affected_dashboards": [
                "Executive Revenue",
                "East Zone Sales",
                "City Margin",
                "Store Ops",
            ],
            "timestamp": now,
            "adapter_mode": "stub",
        }

    def reset_to_clean(self, run_date: str) -> dict[str, Any]:
        settings = get_settings()
        if self._real_enabled():
            mod = self._import_optional("scripts.seed_and_inject")
            if mod and hasattr(mod, "reset_to_clean"):
                return mod.reset_to_clean(run_date)

        now = _utc_now()
        run_id = f"daily__{now}"
        with self._lock:
            self._stub_broken_kolkata = False
            self._stub_run_date = run_date
            self._stub_last_run_id = run_id

        return {
            "event_type": "PIPELINE_RECOVERED",
            "status": "SUCCESS",
            "incident_id": None,
            "pipeline_id": settings.pipeline_id,
            "run_id": run_id,
            "run_date": run_date,
            "severity": "NONE",
            "trust_verdict": "TRUSTED",
            "affected_cities": [],
            "failed_checks": [],
            "affected_tables": [
                f"{settings.bq_dataset}.raw_pos_orders",
                f"{settings.bq_dataset}.mart_city_revenue",
            ],
            "affected_dashboards": [],
            "timestamp": now,
            "adapter_mode": "stub",
        }

    def run_pipeline(
        self,
        run_date: str,
        mode: str = "daily",
        column_aliases: dict[str, str] | None = None,
        incident_id: str | None = None,
    ) -> dict[str, Any]:
        settings = get_settings()
        if self._real_enabled():
            mod = self._import_optional("pipeline.pipeline_runner")
            if mod and hasattr(mod, "run_pipeline"):
                return mod.run_pipeline(
                    run_date=run_date,
                    mode=mode,
                    column_aliases=column_aliases,
                    incident_id=incident_id,
                )

        now = _utc_now()
        run_id = f"{mode}__{now}"
        aliases = column_aliases or {}
        if mode == "backfill" and aliases.get("outlet_id") == "store_id":
            with self._lock:
                self._stub_broken_kolkata = False
                self._stub_run_date = run_date
                self._stub_last_run_id = run_id
            return {
                "event_type": "PIPELINE_RECOVERED",
                "status": "SUCCESS",
                "incident_id": incident_id or f"INC-{run_date.replace('-', '')}-001",
                "pipeline_id": settings.pipeline_id,
                "run_id": run_id,
                "run_date": run_date,
                "severity": "RESOLVED",
                "trust_verdict": "TRUSTED",
                "affected_cities": [],
                "failed_checks": [],
                "affected_tables": [
                    f"{settings.bq_dataset}.raw_pos_orders",
                    f"{settings.bq_dataset}.mart_city_revenue",
                ],
                "affected_dashboards": [
                    "Executive Revenue",
                    "East Zone Sales",
                    "City Margin",
                    "Store Ops",
                ],
                "column_aliases_applied": aliases,
                "timestamp": now,
                "adapter_mode": "stub",
            }

        # If backfill called without alias while broken, still fails cleanly
        if self._stub_broken_kolkata:
            return self.inject_scenario1_failure(run_date)
        return self.reset_to_clean(run_date)

    def estimate_backfill_dry_run(self, run_date: str) -> dict[str, Any]:
        """Runs real BigQuery Dry-Run when enabled/available, else calibrated single-partition estimate."""
        settings = get_settings()
        if self._real_enabled():
            mod = self._import_optional("pipeline.pipeline_runner")
            if mod and hasattr(mod, "estimate_backfill_dry_run"):
                return mod.estimate_backfill_dry_run(run_date)

        # Try a lightweight real BigQuery Dry-Run if datasathi.raw_pos_orders already exists
        try:
            from google.cloud import bigquery

            client = bigquery.Client(project=settings.gcp_project_id)
            sql = f"""
                SELECT order_date, city, category,
                       COUNT(DISTINCT store_id) AS active_stores,
                       COUNT(order_id) AS order_count,
                       SUM(amount_inr) AS total_revenue_inr
                FROM `{settings.gcp_project_id}.{settings.bq_dataset}.raw_pos_orders`
                WHERE order_date = @run_date
                GROUP BY 1, 2, 3
            """
            job_config = bigquery.QueryJobConfig(
                dry_run=True,
                use_query_cache=False,
                query_parameters=[
                    bigquery.ScalarQueryParameter("run_date", "DATE", run_date)
                ],
            )
            job = client.query(sql, job_config=job_config)
            bytes_processed = int(job.total_bytes_processed or 0)
            gb_processed = round(bytes_processed / (1024**3), 4)
            # BigQuery on-demand ~$6.25/TiB ≈ ₹525/TiB
            cost_inr = round((bytes_processed / (1024**4)) * 525.0, 2)
            return {
                "run_date": run_date,
                "partition_scope": f"order_date = '{run_date}' (single partition)",
                "bytes_processed": bytes_processed,
                "mb_processed": round(bytes_processed / (1024**2), 2),
                "gb_processed": gb_processed,
                "estimated_cost_inr": max(cost_inr, 0.05),
                "source": "bigquery_real_dry_run",
            }
        except Exception as exc:
            logger.info("Real BQ dry-run unavailable (%s); returning calibrated stub dry-run.", exc)

        # Realistic calibrated estimate for single-day partition (~48.4 MB raw POS orders)
        bytes_processed = 50_751_078
        return {
            "run_date": run_date,
            "partition_scope": f"order_date = '{run_date}' (single partition, 100 Kolkata stores + 3 cities)",
            "bytes_processed": bytes_processed,
            "mb_processed": round(bytes_processed / (1024**2), 2),
            "gb_processed": round(bytes_processed / (1024**3), 4),
            "estimated_cost_inr": 0.03,
            "source": "stub_calibrated_dry_run",
        }

    def get_city_revenue(self, run_date: str, city: str | None = None) -> list[dict[str, Any]]:
        settings = get_settings()
        if self._real_enabled():
            try:
                from google.cloud import bigquery

                client = self._get_bq()
                where = "WHERE order_date = @run_date"
                params = [bigquery.ScalarQueryParameter("run_date", "DATE", run_date)]
                if city:
                    where += " AND LOWER(city) = LOWER(@city)"
                    params.append(bigquery.ScalarQueryParameter("city", "STRING", city))
                sql = f"""
                    SELECT CAST(order_date AS STRING) AS order_date,
                           city, category, active_stores, expected_stores,
                           order_count, CAST(total_revenue_inr AS FLOAT64) AS total_revenue_inr
                    FROM `{settings.gcp_project_id}.{settings.bq_dataset}.mart_city_revenue`
                    {where}
                    ORDER BY city, total_revenue_inr DESC
                """
                rows = client.query(
                    sql, job_config=bigquery.QueryJobConfig(query_parameters=params)
                ).result()
                return [dict(r) for r in rows]
            except Exception as exc:
                logger.warning("Real BQ mart_city_revenue query failed (using stub): %s", exc)

        with self._lock:
            broken = self._stub_broken_kolkata

        out: list[dict[str, Any]] = []
        for row in _CLEAN_MART_TEMPLATE:
            if city and row["city"].lower() != city.lower():
                continue
            item = dict(row)
            item["order_date"] = run_date
            if broken and item["city"] == "Kolkata":
                item["active_stores"] = 62
                item["order_count"] = int(round(item["order_count"] * 0.62))
                item["total_revenue_inr"] = round(item["total_revenue_inr"] * 0.62, 2)
            out.append(item)
        return out

    def get_city_summary(self, run_date: str) -> list[dict[str, Any]]:
        rows = self.get_city_revenue(run_date)
        by_city: dict[str, dict[str, Any]] = {}
        for r in rows:
            c = r["city"]
            if c not in by_city:
                by_city[c] = {
                    "city": c,
                    "order_date": run_date,
                    "active_stores": r["active_stores"],
                    "expected_stores": r["expected_stores"],
                    "order_count": 0,
                    "total_revenue_inr": 0.0,
                    "coverage_pct": round((r["active_stores"] / max(r["expected_stores"], 1)) * 100, 1),
                    "categories": [],
                }
            by_city[c]["order_count"] += int(r["order_count"])
            by_city[c]["total_revenue_inr"] = round(
                by_city[c]["total_revenue_inr"] + float(r["total_revenue_inr"]), 2
            )
            by_city[c]["categories"].append(
                {
                    "category": r["category"],
                    "order_count": int(r["order_count"]),
                    "total_revenue_inr": float(r["total_revenue_inr"]),
                }
            )
        return list(by_city.values())

    def get_dq_results(self, run_date: str) -> list[dict[str, Any]]:
        settings = get_settings()
        if self._real_enabled():
            try:
                from google.cloud import bigquery

                client = self._get_bq()
                sql = f"""
                    SELECT CAST(check_ts AS STRING) AS check_ts,
                           CAST(run_date AS STRING) AS run_date,
                           pipeline_id, run_id, city, check_name, status,
                           trust_verdict, observed_value, expected_value, source_file
                    FROM `{settings.gcp_project_id}.{settings.bq_dataset}.dq_results`
                    WHERE run_date = @run_date
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY city, check_name ORDER BY check_ts DESC) = 1
                    ORDER BY status ASC, city, check_name
                """
                rows = client.query(
                    sql,
                    job_config=bigquery.QueryJobConfig(
                        query_parameters=[bigquery.ScalarQueryParameter("run_date", "DATE", run_date)]
                    ),
                ).result()
                return [dict(r) for r in rows]
            except Exception as exc:
                logger.warning("Real BQ dq_results query failed (using stub): %s", exc)

        now = _utc_now()
        with self._lock:
            broken = self._stub_broken_kolkata
            run_id = self._stub_last_run_id

        results = [
            {
                "check_ts": now,
                "run_date": run_date,
                "pipeline_id": settings.pipeline_id,
                "run_id": run_id,
                "city": "Kolkata",
                "check_name": "schema_validation",
                "status": "FAIL" if broken else "PASS",
                "trust_verdict": "PARTIAL" if broken else "TRUSTED",
                "observed_value": "missing: store_id; unexpected: outlet_id" if broken else "6/6 expected columns matched",
                "expected_value": "order_id,store_id,city,category,order_ts,amount_inr",
                "source_file": f"gs://{settings.gcs_bucket}/pos_raw/dt={run_date}/kolkata_east_orders.csv",
            },
            {
                "check_ts": now,
                "run_date": run_date,
                "pipeline_id": settings.pipeline_id,
                "run_id": run_id,
                "city": "Kolkata",
                "check_name": "store_coverage",
                "status": "FAIL" if broken else "PASS",
                "trust_verdict": "PARTIAL" if broken else "TRUSTED",
                "observed_value": "62/100 stores (62%)" if broken else "100/100 stores (100%)",
                "expected_value": ">= 95/100 stores (95%)",
                "source_file": f"gs://{settings.gcs_bucket}/pos_raw/dt={run_date}/kolkata_east_orders.csv",
            },
        ]
        for city, exp in [("Mumbai", 80), ("Delhi", 90), ("Bengaluru", 85)]:
            results.append(
                {
                    "check_ts": now,
                    "run_date": run_date,
                    "pipeline_id": settings.pipeline_id,
                    "run_id": run_id,
                    "city": city,
                    "check_name": "store_coverage",
                    "status": "PASS",
                    "trust_verdict": "TRUSTED",
                    "observed_value": f"{exp}/{exp} stores (100%)",
                    "expected_value": f">= {int(exp * 0.95)}/{exp} stores (95%)",
                    "source_file": f"gs://{settings.gcs_bucket}/pos_raw/dt={run_date}/{city.lower()}_orders.csv",
                }
            )
        results.append(
            {
                "check_ts": now,
                "run_date": run_date,
                "pipeline_id": settings.pipeline_id,
                "run_id": run_id,
                "city": "ALL",
                "check_name": "null_check",
                "status": "PASS",
                "trust_verdict": "PARTIAL" if broken else "TRUSTED",
                "observed_value": "0 nulls",
                "expected_value": "0 nulls",
                "source_file": f"{settings.bq_dataset}.raw_pos_orders",
            }
        )
        return results


pipeline_adapter = PipelineAdapter()
