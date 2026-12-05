"""Thread-safe shared runtime state mirroring datasathi.incident_ledger, audit trail & scorecard."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)

_BQ_JOB_LABELS = {"datacloud": "antigravity", "app": "datasathi"}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _IncidentLedgerSyncer:
    """Single-worker coalescing background syncer for BigQuery `datasathi.incident_ledger`.

    Eliminates voice/API latency overhead and prevents BigQuery concurrent DML errors
    by serializing SQL MERGE upserts onto one daemon thread that always persists the
    latest snapshot of each incident.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._wakeup = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._bq_client: Any = None
        self._thread: threading.Thread | None = None

    def _ensure_started(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._run_loop,
                name="incident-ledger-syncer",
                daemon=True,
            )
            self._thread.start()

    def _get_bq(self):
        if self._bq_client is None:
            from google.cloud import bigquery

            s = get_settings()
            self._bq_client = bigquery.Client(project=s.gcp_project_id, location=s.gcp_region)
        return self._bq_client

    def enqueue(self, incident: dict[str, Any] | None) -> None:
        if not incident or not incident.get("incident_id"):
            return
        if not get_settings().use_real_pipeline:
            return
        snap = dict(incident)
        with self._lock:
            self._pending[snap["incident_id"]] = snap
            self._idle.clear()
            self._ensure_started()
        self._wakeup.set()

    def flush(self, timeout: float = 15.0) -> bool:
        return self._idle.wait(timeout=timeout)

    def _run_loop(self) -> None:
        while True:
            self._wakeup.wait()
            while True:
                with self._lock:
                    if not self._pending:
                        self._wakeup.clear()
                        self._idle.set()
                        break
                    inc_id, snap = next(iter(self._pending.items()))
                    del self._pending[inc_id]
                try:
                    self._merge_to_bigquery(snap)
                except Exception as exc:
                    logger.warning("BigQuery incident_ledger sync failed for %s: %s", inc_id, exc)

    def _merge_to_bigquery(self, inc: dict[str, Any]) -> None:
        from google.cloud import bigquery

        s = get_settings()
        bq = self._get_bq()
        table_id = f"{s.gcp_project_id}.{s.bq_dataset}.incident_ledger"

        sql = f"""
            MERGE `{table_id}` AS T
            USING (
              SELECT
                @incident_id AS incident_id,
                TIMESTAMP(@created_at) AS created_at,
                TIMESTAMP(@updated_at) AS updated_at,
                DATE(@run_date) AS run_date,
                @pipeline_id AS pipeline_id,
                @status AS status,
                @severity AS severity,
                @trust_verdict AS trust_verdict,
                @affected_cities AS affected_cities,
                @root_cause_summary AS root_cause_summary,
                @stakeholder_queries AS stakeholder_queries,
                @diagnosis_seconds AS diagnosis_seconds,
                @dry_run_bytes AS dry_run_bytes,
                @dry_run_cost_inr AS dry_run_cost_inr,
                @github_issue_url AS github_issue_url,
                @slack_thread_ts AS slack_thread_ts,
                @backfill_run_id AS backfill_run_id,
                IF(@resolved_at IS NULL, CAST(NULL AS TIMESTAMP), TIMESTAMP(@resolved_at)) AS resolved_at
            ) AS S
            ON T.incident_id = S.incident_id
            WHEN MATCHED THEN UPDATE SET
              updated_at = S.updated_at,
              run_date = S.run_date,
              pipeline_id = S.pipeline_id,
              status = S.status,
              severity = S.severity,
              trust_verdict = S.trust_verdict,
              affected_cities = S.affected_cities,
              root_cause_summary = S.root_cause_summary,
              stakeholder_queries = S.stakeholder_queries,
              diagnosis_seconds = S.diagnosis_seconds,
              dry_run_bytes = S.dry_run_bytes,
              dry_run_cost_inr = S.dry_run_cost_inr,
              github_issue_url = S.github_issue_url,
              slack_thread_ts = S.slack_thread_ts,
              backfill_run_id = S.backfill_run_id,
              resolved_at = S.resolved_at
            WHEN NOT MATCHED THEN INSERT (
              incident_id, created_at, updated_at, run_date, pipeline_id,
              status, severity, trust_verdict, affected_cities, root_cause_summary,
              stakeholder_queries, diagnosis_seconds, dry_run_bytes, dry_run_cost_inr,
              github_issue_url, slack_thread_ts, backfill_run_id, resolved_at
            ) VALUES (
              S.incident_id, S.created_at, S.updated_at, S.run_date, S.pipeline_id,
              S.status, S.severity, S.trust_verdict, S.affected_cities, S.root_cause_summary,
              S.stakeholder_queries, S.diagnosis_seconds, S.dry_run_bytes, S.dry_run_cost_inr,
              S.github_issue_url, S.slack_thread_ts, S.backfill_run_id, S.resolved_at
            )
        """

        affected = [str(c) for c in (inc.get("affected_cities") or [])]
        params = [
            bigquery.ScalarQueryParameter("incident_id", "STRING", str(inc["incident_id"])),
            bigquery.ScalarQueryParameter("created_at", "STRING", str(inc.get("created_at") or utc_now_iso())),
            bigquery.ScalarQueryParameter("updated_at", "STRING", str(inc.get("updated_at") or utc_now_iso())),
            bigquery.ScalarQueryParameter("run_date", "STRING", str(inc.get("run_date") or s.default_run_date)),
            bigquery.ScalarQueryParameter("pipeline_id", "STRING", str(inc.get("pipeline_id") or s.pipeline_id)),
            bigquery.ScalarQueryParameter("status", "STRING", str(inc.get("status") or "OPEN")),
            bigquery.ScalarQueryParameter("severity", "STRING", str(inc.get("severity") or "P2")),
            bigquery.ScalarQueryParameter("trust_verdict", "STRING", str(inc.get("trust_verdict") or "PARTIAL")),
            bigquery.ArrayQueryParameter("affected_cities", "STRING", affected),
            bigquery.ScalarQueryParameter(
                "root_cause_summary",
                "STRING",
                str(inc["root_cause_summary"]) if inc.get("root_cause_summary") is not None else None,
            ),
            bigquery.ScalarQueryParameter(
                "stakeholder_queries",
                "INT64",
                int(inc.get("stakeholder_queries") or 0),
            ),
            bigquery.ScalarQueryParameter(
                "diagnosis_seconds",
                "FLOAT64",
                float(inc["diagnosis_seconds"]) if inc.get("diagnosis_seconds") is not None else None,
            ),
            bigquery.ScalarQueryParameter(
                "dry_run_bytes",
                "INT64",
                int(inc["dry_run_bytes"]) if inc.get("dry_run_bytes") is not None else None,
            ),
            bigquery.ScalarQueryParameter(
                "dry_run_cost_inr",
                "FLOAT64",
                float(inc["dry_run_cost_inr"]) if inc.get("dry_run_cost_inr") is not None else None,
            ),
            bigquery.ScalarQueryParameter(
                "github_issue_url",
                "STRING",
                str(inc["github_issue_url"]) if inc.get("github_issue_url") else None,
            ),
            bigquery.ScalarQueryParameter(
                "slack_thread_ts",
                "STRING",
                str(inc["slack_thread_ts"]) if inc.get("slack_thread_ts") else None,
            ),
            bigquery.ScalarQueryParameter(
                "backfill_run_id",
                "STRING",
                str(inc["backfill_run_id"]) if inc.get("backfill_run_id") else None,
            ),
            bigquery.ScalarQueryParameter(
                "resolved_at",
                "STRING",
                str(inc["resolved_at"]) if inc.get("resolved_at") else None,
            ),
        ]
        job = bq.query(
            sql,
            job_config=bigquery.QueryJobConfig(query_parameters=params, labels=_BQ_JOB_LABELS),
        )
        job.result()
        logger.info(
            "Synced incident_ledger %s (status=%s, severity=%s, verdict=%s)",
            inc["incident_id"],
            inc.get("status"),
            inc.get("severity"),
            inc.get("trust_verdict"),
        )


class IncidentStore:
    """In-memory state store synchronized with BigQuery incident_ledger when live."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.settings = get_settings()
        self._ledger = _IncidentLedgerSyncer()
        self.run_date: str = self.settings.default_run_date
        self.trust_verdict: str = "TRUSTED"
        self.active_incident: dict[str, Any] | None = None
        self.findings_report: dict[str, Any] | None = None
        self.agent_trace: list[dict[str, Any]] = []
        self.audit_log: list[dict[str, Any]] = []
        self.action_feed: list[dict[str, Any]] = []

        # Impact scorecard counters
        self.broken_answers_prevented: int = 0
        self.total_interactions: int = 0
        self.languages_used: list[str] = ["English", "Hindi", "Bengali", "Tamil"]
        self.last_diagnosis_seconds: float | None = None
        self.model_armor_checks: int = 0
        self.model_armor_blocks: int = 0
        self.agent_engine_sessions: int = 0
        self.agent_engine_memory_recalls: int = 0
        self.agent_engine_memory_writes: int = 0

        # Credit & stability guards
        self._last_action_ts: dict[str, float] = {}
        self._active_voice_sessions: int = 0

    def flush_ledger_sync(self, timeout: float = 15.0) -> bool:
        """Waits for pending BigQuery incident_ledger MERGEs to complete."""
        return self._ledger.flush(timeout=timeout)

    def hydrate_from_bigquery(self) -> None:
        """Hydrates active incident and trust verdict from BigQuery on Cloud Run startup."""
        s = get_settings()
        if not s.use_real_pipeline:
            return
        try:
            from google.cloud import bigquery

            bq = bigquery.Client(project=s.gcp_project_id, location=s.gcp_region)
            params = [bigquery.ScalarQueryParameter("run_date", "DATE", self.run_date)]

            # 1. Check latest DQ verdict for default run_date
            dq_rows = list(
                bq.query(
                    f"""
                    SELECT status, trust_verdict
                    FROM `{s.gcp_project_id}.{s.bq_dataset}.dq_results`
                    WHERE run_date = @run_date
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY city, check_name ORDER BY check_ts DESC) = 1
                    """,
                    job_config=bigquery.QueryJobConfig(query_parameters=params, labels=_BQ_JOB_LABELS),
                ).result()
            )
            live_verdict = "TRUSTED"
            if any(r["trust_verdict"] == "BROKEN" for r in dq_rows):
                live_verdict = "BROKEN"
            elif any(r["status"] == "FAIL" or r["trust_verdict"] == "PARTIAL" for r in dq_rows):
                live_verdict = "PARTIAL"

            # 2. Check latest open incident in datasathi.incident_ledger for run_date
            inc_rows = list(
                bq.query(
                    f"""
                    SELECT
                      incident_id,
                      CAST(created_at AS STRING) AS created_at,
                      CAST(updated_at AS STRING) AS updated_at,
                      CAST(run_date AS STRING) AS run_date,
                      pipeline_id, status, severity, trust_verdict,
                      affected_cities, root_cause_summary, stakeholder_queries,
                      diagnosis_seconds, dry_run_bytes, dry_run_cost_inr,
                      github_issue_url, slack_thread_ts, backfill_run_id,
                      CAST(resolved_at AS STRING) AS resolved_at
                    FROM `{s.gcp_project_id}.{s.bq_dataset}.incident_ledger`
                    WHERE run_date = @run_date
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    job_config=bigquery.QueryJobConfig(query_parameters=params, labels=_BQ_JOB_LABELS),
                ).result()
            )
            with self._lock:
                self.trust_verdict = live_verdict
                if inc_rows and inc_rows[0]["status"] != "RESOLVED" and live_verdict != "TRUSTED":
                    row = dict(inc_rows[0])
                    row["affected_cities"] = list(row.get("affected_cities") or ["Kolkata"])
                    row["affected_tables"] = [
                        f"{s.bq_dataset}.raw_pos_orders",
                        f"{s.bq_dataset}.mart_city_revenue",
                    ]
                    row["affected_dashboards"] = [
                        "Executive Revenue",
                        "East Zone Sales",
                        "City Margin",
                        "Store Ops",
                    ]
                    row["dry_run_completed"] = row.get("dry_run_bytes") is not None
                    row["dry_run_gb"] = (
                        round(int(row["dry_run_bytes"]) / (1024**3), 4)
                        if row.get("dry_run_bytes") is not None
                        else None
                    )
                    self.active_incident = row
                    if row.get("diagnosis_seconds") is not None:
                        self.last_diagnosis_seconds = float(row["diagnosis_seconds"])
                    if row.get("stakeholder_queries"):
                        self.broken_answers_prevented = int(row["stakeholder_queries"])
            logger.info(
                "Hydrated IncidentStore from BigQuery (run_date=%s, verdict=%s, active_incident=%s)",
                self.run_date,
                self.trust_verdict,
                self.active_incident["incident_id"] if self.active_incident else None,
            )
        except Exception as exc:
            logger.warning("Startup BigQuery hydration skipped: %s", exc)

    # --- Rate limiting & voice session caps ---

    def check_cooldown(self, action_key: str) -> tuple[bool, float]:
        with self._lock:
            now = time.monotonic()
            last = self._last_action_ts.get(action_key, 0.0)
            elapsed = now - last
            cooldown = self.settings.demo_action_cooldown_seconds
            if elapsed < cooldown:
                return False, round(cooldown - elapsed, 1)
            self._last_action_ts[action_key] = now
            return True, 0.0

    def acquire_voice_slot(self) -> tuple[bool, int]:
        with self._lock:
            if self._active_voice_sessions >= self.settings.max_concurrent_voice_sessions:
                return False, self._active_voice_sessions
            self._active_voice_sessions += 1
            self.total_interactions += 1
            return True, self._active_voice_sessions

    def release_voice_slot(self) -> int:
        with self._lock:
            self._active_voice_sessions = max(0, self._active_voice_sessions - 1)
            return self._active_voice_sessions

    # --- Audit & Trace Logging ---

    def log_audit(
        self,
        tier: str,
        action: str,
        actor: str,
        status: str,
        details: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": utc_now_iso(),
            "tier": tier,  # Tier 1 Read | Tier 2 Notify | Tier 3 Change | Tier 4 Destructive
            "action": action,
            "actor": actor,
            "status": status,  # ALLOWED | EXECUTED | BLOCKED | HANDOFF
            "details": details,
            "metadata": metadata or {},
        }
        with self._lock:
            self.audit_log.insert(0, entry)
            self.audit_log = self.audit_log[:60]
        return entry

    def log_agent_step(
        self,
        agent: str,
        stage: str,
        summary: str,
        latency_ms: int | None = None,
        citations: list[str] | None = None,
    ) -> dict[str, Any]:
        step = {
            "ts": utc_now_iso(),
            "agent": agent,
            "stage": stage,
            "summary": summary,
            "latency_ms": latency_ms,
            "citations": citations or [],
        }
        with self._lock:
            self.agent_trace.insert(0, step)
            self.agent_trace = self.agent_trace[:40]
        return step

    def add_action_event(
        self,
        title: str,
        detail: str,
        kind: str = "info",
        url: str | None = None,
        url_label: str | None = None,
    ) -> dict[str, Any]:
        ev = {
            "ts": utc_now_iso(),
            "title": title,
            "detail": detail,
            "kind": kind,
            "url": url,
            "url_label": url_label,
        }
        with self._lock:
            self.action_feed.insert(0, ev)
            self.action_feed = self.action_feed[:30]
        return ev

    # --- Incident Lifecycle ---

    def record_failure_incident(self, event_payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        incident_id = event_payload.get("incident_id") or f"INC-{event_payload['run_date'].replace('-', '')}-001"
        failed_checks = event_payload.get("failed_checks", [])
        schema_detail = next(
            (c.get("details", "") for c in failed_checks if c.get("check_name") == "schema_validation"),
            "Schema mismatch detected in kolkata_east_orders.csv (missing 'store_id', found 'outlet_id').",
        )
        incident = {
            "incident_id": incident_id,
            "created_at": now,
            "updated_at": now,
            "run_date": event_payload.get("run_date", self.run_date),
            "pipeline_id": event_payload.get("pipeline_id", self.settings.pipeline_id),
            "run_id": event_payload.get("run_id", ""),
            "status": "OPEN",
            "severity": event_payload.get("severity", "P2"),
            "trust_verdict": event_payload.get("trust_verdict", "PARTIAL"),
            "affected_cities": event_payload.get("affected_cities", ["Kolkata"]),
            "affected_tables": event_payload.get(
                "affected_tables", ["datasathi.raw_pos_orders", "datasathi.mart_city_revenue"]
            ),
            "affected_dashboards": event_payload.get(
                "affected_dashboards",
                ["Executive Revenue", "East Zone Sales", "City Margin", "Store Ops"],
            ),
            "failed_checks": failed_checks,
            "root_cause_summary": schema_detail,
            "stakeholder_queries": 0,
            "diagnosis_seconds": None,
            "dry_run_completed": False,
            "dry_run_bytes": None,
            "dry_run_gb": None,
            "dry_run_cost_inr": None,
            "github_issue_url": None,
            "github_issue_number": None,
            "slack_thread_ts": None,
            "backfill_run_id": None,
            "resolved_at": None,
        }
        with self._lock:
            self.run_date = incident["run_date"]
            self.trust_verdict = incident["trust_verdict"]
            self.active_incident = incident
            self.findings_report = None
        self._ledger.enqueue(incident)
        return incident

    def update_incident(self, **kwargs: Any) -> dict[str, Any] | None:
        with self._lock:
            if not self.active_incident:
                return None
            self.active_incident.update(kwargs)
            self.active_incident["updated_at"] = utc_now_iso()
            if "trust_verdict" in kwargs:
                self.trust_verdict = kwargs["trust_verdict"]
            if "diagnosis_seconds" in kwargs and kwargs["diagnosis_seconds"] is not None:
                self.last_diagnosis_seconds = kwargs["diagnosis_seconds"]
            snap = dict(self.active_incident)
        self._ledger.enqueue(snap)
        return snap

    def set_findings_report(self, report: dict[str, Any], diagnosis_seconds: float) -> None:
        snap: dict[str, Any] | None = None
        with self._lock:
            self.findings_report = report
            self.last_diagnosis_seconds = round(diagnosis_seconds, 2)
            if self.active_incident:
                self.active_incident["diagnosis_seconds"] = self.last_diagnosis_seconds
                self.active_incident["root_cause_summary"] = report.get(
                    "root_cause_summary", self.active_incident.get("root_cause_summary", "")
                )
                self.active_incident["updated_at"] = utc_now_iso()
                snap = dict(self.active_incident)
        if snap:
            self._ledger.enqueue(snap)

    def mark_recovered(self, recovery_payload: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now_iso()
        snap: dict[str, Any] | None = None
        with self._lock:
            self.trust_verdict = "TRUSTED"
            if self.active_incident:
                self.active_incident.update(
                    {
                        "status": "RESOLVED",
                        "trust_verdict": "TRUSTED",
                        "backfill_run_id": recovery_payload.get("run_id"),
                        "resolved_at": now,
                        "updated_at": now,
                    }
                )
                snap = dict(self.active_incident)
        if snap:
            self._ledger.enqueue(snap)
        return snap

    def reset_clean(self, run_date: str | None = None) -> None:
        snap_resolved: dict[str, Any] | None = None
        with self._lock:
            if run_date:
                self.run_date = run_date
            if self.active_incident and self.active_incident.get("status") != "RESOLVED":
                now = utc_now_iso()
                snap_resolved = dict(self.active_incident)
                snap_resolved.update(
                    {
                        "status": "RESOLVED",
                        "trust_verdict": "TRUSTED",
                        "resolved_at": now,
                        "updated_at": now,
                    }
                )
            self.trust_verdict = "TRUSTED"
            self.active_incident = None
            self.findings_report = None
            self.agent_trace = []
            self.action_feed = []
        if snap_resolved:
            self._ledger.enqueue(snap_resolved)

    def increment_broken_answer_prevented(self) -> int:
        snap: dict[str, Any] | None = None
        with self._lock:
            self.broken_answers_prevented += 1
            if self.active_incident:
                self.active_incident["stakeholder_queries"] = (
                    int(self.active_incident.get("stakeholder_queries") or 0) + 1
                )
                self.active_incident["updated_at"] = utc_now_iso()
                snap = dict(self.active_incident)
            count = self.broken_answers_prevented
        if snap:
            self._ledger.enqueue(snap)
        return count

    def record_model_armor_check(self, blocked: bool = False) -> tuple[int, int]:
        with self._lock:
            self.model_armor_checks += 1
            if blocked:
                self.model_armor_blocks += 1
            return self.model_armor_checks, self.model_armor_blocks

    def record_agent_engine_event(self, kind: str) -> None:
        with self._lock:
            if kind == "session":
                self.agent_engine_sessions += 1
            elif kind == "recall":
                self.agent_engine_memory_recalls += 1
            elif kind == "write":
                self.agent_engine_memory_writes += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            inc = dict(self.active_incident) if self.active_incident else None
            return {
                "run_date": self.run_date,
                "trust_verdict": self.trust_verdict,
                "active_incident": inc,
                "findings_report": self.findings_report,
                "agent_trace": list(self.agent_trace),
                "audit_log": list(self.audit_log),
                "action_feed": list(self.action_feed),
                "scorecard": {
                    "diagnosis_seconds": self.last_diagnosis_seconds,
                    "broken_answers_prevented": self.broken_answers_prevented,
                    "languages_active": list(self.languages_used),
                    "active_voice_sessions": self._active_voice_sessions,
                    "max_voice_sessions": self.settings.max_concurrent_voice_sessions,
                    "est_cost_inr_per_interaction": "₹14–₹24",
                    "use_real_pipeline": self.settings.use_real_pipeline,
                    "model_armor_checks": self.model_armor_checks,
                    "model_armor_blocks": self.model_armor_blocks,
                    "agent_engine_sessions": self.agent_engine_sessions,
                    "agent_engine_memory_recalls": self.agent_engine_memory_recalls,
                    "agent_engine_memory_writes": self.agent_engine_memory_writes,
                },
            }


store = IncidentStore()
