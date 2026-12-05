"""Verified backend tools for all 4 DataSathi ADK Agents & Gemini Live function calls.

Enforces the 4-Tier Safety Policy in Python code:
- Tier 1 (Read): auto-executed & logged
- Tier 2 (Notify): auto-executed & logged (Slack, GitHub, P2->P1 escalation)
- Tier 3 (Change): execute_scoped_backfill HARD-REQUIRES prior estimate_backfill_cost + explicit_user_approval=True
- Tier 4 (Destructive): DROP / TRUNCATE / ALTER / full-table delete HARD-BLOCKED in code + handed to human SRE
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.config import get_settings
from app.state import store
from app.tools.agent_engine_memory import record_resolved_incident_memory
from app.tools.github_tool import comment_github_recovery, create_github_issue
from app.tools.knowledge_tool import search_knowledge_docs
from app.tools.pipeline_adapter import pipeline_adapter
from app.tools.slack_tool import post_slack_update

logger = logging.getLogger(__name__)

DESTRUCTIVE_PATTERN = re.compile(
    r"\b(DROP|TRUNCATE|ALTER|DELETE\s+FROM\s+\S+\s*(?:WHERE\s+1\s*=\s*1)?\s*;?$)\b",
    re.IGNORECASE,
)


def _format_inr(amount: float) -> str:
    lakhs = amount / 100000.0
    if lakhs >= 1.0:
        return f"₹{lakhs:.2f} Lakhs (₹{amount:,.0f})"
    return f"₹{amount:,.0f}"


# ---------------------------------------------------------------------------
# Tier 1 (Read) Tools — Evidence, Trust, Analytics, Knowledge, Dry-Run
# ---------------------------------------------------------------------------

def get_dq_results(run_date: str | None = None) -> dict[str, Any]:
    """Fetches latest Data Quality check rows from datasathi.dq_results for a given date."""
    dt = run_date or store.run_date
    rows = pipeline_adapter.get_dq_results(dt)
    failed = [r for r in rows if r["status"] == "FAIL"]
    verdict = "TRUSTED"
    if any(r["trust_verdict"] == "BROKEN" for r in rows):
        verdict = "BROKEN"
    elif failed or any(r["trust_verdict"] == "PARTIAL" for r in rows):
        verdict = "PARTIAL"

    store.log_audit(
        tier="Tier 1 Read",
        action="get_dq_results",
        actor="Evidence Collector",
        status="EXECUTED",
        details=f"Checked {len(rows)} DQ rules for {dt}: {len(failed)} FAIL, verdict={verdict}",
    )
    return {
        "run_date": dt,
        "overall_trust_verdict": verdict,
        "failed_count": len(failed),
        "failed_checks": failed,
        "all_checks": rows,
    }


def get_schema_diff(run_date: str | None = None) -> dict[str, Any]:
    """Returns exact GCS CSV header diff for any failing feed on run_date."""
    dt = run_date or store.run_date
    dq = pipeline_adapter.get_dq_results(dt)
    schema_fails = [r for r in dq if r["check_name"] == "schema_validation" and r["status"] == "FAIL"]
    if not schema_fails:
        return {
            "run_date": dt,
            "drift_detected": False,
            "summary": "All 5 POS CSV headers match the expected contract (order_id, store_id, city, category, order_ts, amount_inr).",
        }
    f = schema_fails[0]
    return {
        "run_date": dt,
        "drift_detected": True,
        "source_file": f["source_file"],
        "expected_columns": ["order_id", "store_id", "city", "category", "order_ts", "amount_inr"],
        "observed_issue": f["observed_value"],
        "recommended_alias": {"outlet_id": "store_id"},
        "affected_stores": "38 East Kolkata stores (KOL_E_063..KOL_E_100, 38% of Kolkata)",
    }


def get_bq_job_errors(hours: int = 24) -> dict[str, Any]:
    """Queries BigQuery INFORMATION_SCHEMA.JOBS_BY_PROJECT for recent pipeline job errors."""
    settings = get_settings()
    if not settings.use_real_pipeline:
        return {
            "project": settings.gcp_project_id,
            "region": settings.gcp_region,
            "hours_checked": hours,
            "job_errors": [],
            "note": "No BigQuery SQL execution errors; failure happened during pre-load CSV schema validation in pipeline_runner.",
        }
    try:
        from google.cloud import bigquery

        client = bigquery.Client(project=settings.gcp_project_id)
        sql = f"""
            SELECT job_id, creation_time, state, error_result.reason AS error_reason,
                   error_result.message AS error_message
            FROM `{settings.gcp_project_id}.region-{settings.gcp_region}.INFORMATION_SCHEMA.JOBS_BY_PROJECT`
            WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @hours HOUR)
              AND error_result IS NOT NULL
            ORDER BY creation_time DESC
            LIMIT 5
        """
        rows = client.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                query_parameters=[bigquery.ScalarQueryParameter("hours", "INT64", hours)]
            ),
        ).result()
        errors = [
            {
                "job_id": r["job_id"],
                "creation_time": str(r["creation_time"]),
                "reason": r["error_reason"],
                "message": r["error_message"],
            }
            for r in rows
        ]
        return {"project": settings.gcp_project_id, "hours_checked": hours, "job_errors": errors}
    except Exception as exc:
        logger.info("INFORMATION_SCHEMA.JOBS query fallback: %s", exc)
        return {"project": settings.gcp_project_id, "job_errors": [], "note": f"Could not query JOBS view: {exc}"}


def get_incident_details() -> dict[str, Any]:
    """Returns the current active incident, pre-computed findings report, and status."""
    snap = store.snapshot()
    return {
        "run_date": snap["run_date"],
        "trust_verdict": snap["trust_verdict"],
        "active_incident": snap["active_incident"],
        "findings_report": snap["findings_report"],
    }


def lookup_knowledge_base(query: str) -> dict[str, Any]:
    """Searches runbooks, metric catalog, and past incidents (e.g., who fixed this last time)."""
    res = search_knowledge_docs(query)
    doc_names = [m["document"] for m in res["matches"]]
    store.log_audit(
        tier="Tier 1 Read",
        action="lookup_knowledge_base",
        actor="Root-Cause & Knowledge Agent",
        status="EXECUTED",
        details=f"Searched knowledge base for '{query}' -> matched {', '.join(doc_names)}",
    )
    return res


def check_trust_verdict(
    city: str = "Kolkata",
    run_date: str | None = None,
    auto_escalate: bool = True,
) -> dict[str, Any]:
    """MANDATORY FIRST CHECK before answering any business metric query.

    Checks datasathi.dq_results for `city`. If PARTIAL or BROKEN, increments
    broken_answers_prevented and automatically escalates active P2 -> P1 in one atomic call.
    """
    dt = run_date or store.run_date
    dq = pipeline_adapter.get_dq_results(dt)
    city_fails = [r for r in dq if r["status"] == "FAIL" and r["city"].lower() in (city.lower(), "all")]
    verdict = "TRUSTED"
    if any(r["trust_verdict"] == "BROKEN" for r in city_fails):
        verdict = "BROKEN"
    elif city_fails:
        verdict = "PARTIAL"

    inc = store.active_incident
    if verdict != "TRUSTED":
        prevented = store.increment_broken_answer_prevented()
        store.log_agent_step(
            agent="Business Trust & Analytics Agent",
            stage="Trust Gate",
            summary=f"Issued {verdict} verdict for {city} ({dt}); blocked untrusted revenue figure (#{prevented} prevented).",
            citations=["datasathi.dq_results", "runbook_partial_load.md"],
        )
        store.log_audit(
            tier="Tier 1 Read",
            action="check_trust_verdict",
            actor="Business Trust & Analytics Agent",
            status="EXECUTED",
            details=f"Trust Verdict={verdict} for {city} on {dt}. Protected stakeholder from partial numbers.",
        )

        escalated_now = False
        if auto_escalate and inc and inc.get("severity") != "P1" and inc.get("status") != "RESOLVED":
            escalate_incident_severity(
                reason=f"Business stakeholder queried {city} revenue while data verdict is {verdict}."
            )
            escalated_now = True
            inc = store.active_incident

        return {
            "run_date": dt,
            "city": city,
            "trust_verdict": verdict,
            "safe_to_quote_as_final": False,
            "failed_checks": city_fails,
            "active_incident_id": inc["incident_id"] if inc else None,
            "current_severity": inc["severity"] if inc else "P1",
            "escalated_to_p1": escalated_now or (inc.get("severity") == "P1" if inc else False),
            "should_escalate_to_p1": False,
            "note": (
                "Escalation to P1 is ALREADY completed inside this tool call. Do NOT call escalate_incident_severity "
                "or query_city_revenue afterwards — give ONE crisp warning now in the user's selected/spoken language."
            ),
            "caveat": (
                "38 of 100 Kolkata stores (East Kolkata feed) are missing due to an active POS schema drift "
                "(store_id renamed to outlet_id). Do NOT make business decisions on this ~38% drop yet."
            ),
        }

    store.log_agent_step(
        agent="Business Trust & Analytics Agent",
        stage="Trust Gate",
        summary=f"Verified TRUSTED verdict for {city} ({dt}) — all 100/100 stores loaded and DQ checks PASS.",
        citations=["datasathi.dq_results"],
    )
    rev = query_city_revenue(city=city, run_date=dt)
    return {
        "run_date": dt,
        "city": city,
        "trust_verdict": "TRUSTED",
        "safe_to_quote_as_final": True,
        "failed_checks": [],
        "caveat": None,
        "verified_revenue": rev,
        "note": "Verified city revenue is ALREADY included in verified_revenue. Do NOT call query_city_revenue again; answer in ONE concise turn in the user's selected/spoken language.",
    }


def query_city_revenue(city: str = "Kolkata", run_date: str | None = None) -> dict[str, Any]:
    """Queries datasathi.mart_city_revenue for a city with category breakdown & store coverage."""
    dt = run_date or store.run_date
    rows = pipeline_adapter.get_city_revenue(dt, city=city)
    dq = pipeline_adapter.get_dq_results(dt)
    city_fails = [r for r in dq if r["status"] == "FAIL" and r["city"].lower() in (city.lower(), "all")]
    verdict = "PARTIAL" if city_fails else "TRUSTED"

    total_rev = sum(float(r["total_revenue_inr"]) for r in rows)
    total_orders = sum(int(r["order_count"]) for r in rows)
    active_stores = rows[0]["active_stores"] if rows else 0
    expected_stores = rows[0]["expected_stores"] if rows else 0

    store.log_audit(
        tier="Tier 1 Read",
        action="query_city_revenue",
        actor="Business Trust & Analytics Agent",
        status="EXECUTED",
        details=f"Queried mart_city_revenue for {city} ({dt}): {active_stores}/{expected_stores} stores, {_format_inr(total_rev)} [{verdict}]",
    )
    return {
        "run_date": dt,
        "city": city,
        "trust_verdict": verdict,
        "active_stores": active_stores,
        "expected_stores": expected_stores,
        "coverage_pct": round((active_stores / max(expected_stores, 1)) * 100, 1),
        "total_orders": total_orders,
        "total_revenue_inr": round(total_rev, 2),
        "total_revenue_formatted": _format_inr(total_rev),
        "categories": [
            {
                "category": r["category"],
                "order_count": int(r["order_count"]),
                "revenue_inr": float(r["total_revenue_inr"]),
                "revenue_formatted": _format_inr(float(r["total_revenue_inr"])),
            }
            for r in rows
        ],
    }


def estimate_backfill_cost(run_date: str | None = None) -> dict[str, Any]:
    """Runs BigQuery Dry-Run to measure exact bytes & INR cost for scoped single-day backfill (Tier 1 Read).

    Unlocks Tier 3 backfill execution ONLY after this dry-run result is recorded and read back to the engineer.
    """
    dt = run_date or store.run_date
    est = pipeline_adapter.estimate_backfill_dry_run(dt)
    store.update_incident(
        dry_run_completed=True,
        dry_run_bytes=est["bytes_processed"],
        dry_run_gb=est["gb_processed"],
        dry_run_cost_inr=est["estimated_cost_inr"],
    )
    store.log_agent_step(
        agent="Remediation & Guardrail Agent",
        stage="Dry-Run Cost Check",
        summary=(
            f"BigQuery Dry-Run for {dt}: {est['mb_processed']} MB ({est['gb_processed']} GB), "
            f"est. cost ₹{est['estimated_cost_inr']} ({est['source']})."
        ),
        citations=["BigQuery Dry-Run API", "runbook_schema_drift.md"],
    )
    store.log_audit(
        tier="Tier 1 Read",
        action="estimate_backfill_cost",
        actor="Remediation & Guardrail Agent",
        status="EXECUTED",
        details=f"Dry-Run {dt}: {est['mb_processed']} MB, est. ₹{est['estimated_cost_inr']} ({est['source']})",
        metadata=est,
    )
    store.add_action_event(
        title="BigQuery Dry-Run Complete",
        detail=f"Scope: single partition {dt} · Scan: {est['mb_processed']} MB · Est. Cost: ₹{est['estimated_cost_inr']}",
        kind="dryrun",
    )
    findings = store.findings_report or {}
    past_match = findings.get("past_incident_match") or (
        "INC-20261114-004 (Nov 14, 2026) — same East-zone POS schema drift (`store_id` -> `outlet_id`), "
        "resolved by Ananya Sen via single-partition alias backfill + upstream GitHub ticket."
    )
    return {
        "ok": True,
        **est,
        "column_aliases_planned": {"outlet_id": "store_id"},
        "past_incident_match": past_match,
        "read_back_instruction": (
            f"Read this exact scope and cost back to the engineer in ONE concise turn before executing backfill: "
            f"single partition {dt}, alias outlet_id->store_id, {est['mb_processed']} MB scanned, "
            f"estimated cost ₹{est['estimated_cost_inr']}. If asked who fixed it last time, cite past_incident_match "
            f"from this response directly — do NOT call lookup_knowledge_base afterwards."
        ),
    }


# ---------------------------------------------------------------------------
# Tier 2 (Notify) Tools — Escalation, GitHub Issue, Slack Updates
# ---------------------------------------------------------------------------

def escalate_incident_severity(reason: str) -> dict[str, Any]:
    """Auto-escalates active incident from P2 to P1 when a business stakeholder queries affected data (Tier 2 Notify)."""
    inc = store.active_incident
    if not inc:
        return {"ok": False, "message": "No active incident to escalate."}
    if inc.get("severity") == "P1":
        return {"ok": True, "already_p1": True, "incident_id": inc["incident_id"], "severity": "P1"}

    updated = store.update_incident(severity="P1")
    store.log_agent_step(
        agent="Business Trust & Analytics Agent",
        stage="Priority Escalation",
        summary=f"Auto-escalated {inc['incident_id']} from P2 -> P1: {reason}",
        citations=["runbook_partial_load.md", "datasathi.incident_ledger"],
    )
    store.log_audit(
        tier="Tier 2 Notify",
        action="escalate_incident_severity",
        actor="Business Trust & Analytics Agent",
        status="EXECUTED",
        details=f"Escalated {inc['incident_id']} P2 -> P1 ({reason})",
    )
    store.add_action_event(
        title="Escalated P2 → P1 (Business Impact)",
        detail=f"Regional stakeholder queried incomplete Kolkata revenue. Reason: {reason}",
        kind="escalation",
    )
    post_slack_update(
        f"🚨 *ESCALATED P2 → P1* for `{inc['incident_id']}`: Regional stakeholder queried Kolkata revenue while 38% of stores are missing. ({reason})",
        update_card=True,
    )
    return {
        "ok": True,
        "incident_id": inc["incident_id"],
        "previous_severity": "P2",
        "new_severity": "P1",
        "reason": reason,
        "incident": updated,
    }


def open_upstream_github_issue(summary: str | None = None) -> dict[str, Any]:
    """Files a grounded GitHub Issue for the upstream POS schema drift (Tier 2 Notify)."""
    inc = store.active_incident or {}
    dt = inc.get("run_date", store.run_date)
    inc_id = inc.get("incident_id", f"INC-{dt.replace('-', '')}-001")
    settings = get_settings()
    title = f"[DataSathi][{inc_id}] Upstream POS Schema Drift: kolkata_east_orders.csv (store_id -> outlet_id)"
    body = (
        f"## Automated Incident Report by DataSathi\n\n"
        f"- **Incident ID:** `{inc_id}`\n"
        f"- **Pipeline:** `{settings.pipeline_id}`\n"
        f"- **Partition Date:** `{dt}`\n"
        f"- **Source File:** `gs://{settings.gcs_bucket}/pos_raw/dt={dt}/kolkata_east_orders.csv`\n"
        f"- **Observed Drift:** Expected column `store_id` missing; unexpected column `outlet_id` received.\n"
        f"- **Business Impact:** 38 of 100 Kolkata stores skipped (~38% revenue drop in `datasathi.mart_city_revenue`).\n"
        f"- **Immediate Mitigation:** Scoped single-partition backfill using `column_aliases={{\"outlet_id\": \"store_id\"}}`.\n"
        f"- **Notes:** {summary or 'Please enforce schema contract validation with East-zone POS vendor (repeat of Nov 14, 2026 INC-20261114-004).'}\n"
    )
    res = create_github_issue(title=title, body=body, labels=["data-quality", "schema-drift", "p1"])
    if res.get("ok") and not res.get("already_exists"):
        post_slack_update(
            f"🐙 Filed upstream GitHub Issue for `{inc_id}`: {res.get('issue_url')}",
            update_card=False,
        )
        res["slack_already_updated"] = True
    elif res.get("already_exists"):
        res["slack_already_updated"] = True
        res["note"] = "Issue already created and posted to Slack. Do NOT call open_upstream_github_issue or send_slack_status_update again."
    return res


def send_slack_status_update(message: str) -> dict[str, Any]:
    """Posts a status update into the incident Slack thread (Tier 2 Notify)."""
    return post_slack_update(message, update_card=True)


# ---------------------------------------------------------------------------
# Tier 3 (Change) Tool — Code-Enforced Dry-Run + Approval Gate
# ---------------------------------------------------------------------------

def execute_scoped_backfill(
    run_date: str | None = None,
    source_column: str = "outlet_id",
    target_column: str = "store_id",
    explicit_user_approval: bool = False,
    file_github_issue: bool = True,
) -> dict[str, Any]:
    """Executes idempotent single-partition backfill (Tier 3 Change).

    HARD SAFETY GUARDRAIL IN CODE:
    1. Refuses if estimate_backfill_cost has NOT been run for the active incident.
    2. Refuses if explicit_user_approval is False.
    3. Only permits single-date partition backfill with explicit column alias.
    4. Automatically files the upstream GitHub issue (when file_github_issue=True) and updates Slack in one atomic call.
    """
    dt = run_date or store.run_date
    inc = store.active_incident

    # Idempotency guard: prevent duplicate backfill & duplicate Slack messages if already resolved
    if inc and inc.get("status") == "RESOLVED" and store.trust_verdict == "TRUSTED":
        return {
            "ok": True,
            "already_resolved": True,
            "status": "SUCCESS",
            "trust_verdict": "TRUSTED",
            "run_id": inc.get("backfill_run_id"),
            "run_date": dt,
            "kolkata_stores": "100/100",
            "slack_already_updated": True,
            "note": "Backfill already succeeded and Slack was already updated. Do NOT repeat the confirmation or call Slack again.",
        }

    if not explicit_user_approval:
        store.log_audit(
            tier="Tier 3 Change",
            action="execute_scoped_backfill",
            actor="Remediation & Guardrail Agent",
            status="BLOCKED",
            details="Blocked backfill: explicit spoken/written engineer approval not confirmed.",
        )
        return {
            "ok": False,
            "blocked": True,
            "reason": "Explicit engineer approval is required before running a Tier 3 backfill.",
        }

    if inc and not inc.get("dry_run_completed"):
        store.log_audit(
            tier="Tier 3 Change",
            action="execute_scoped_backfill",
            actor="Remediation & Guardrail Agent",
            status="BLOCKED",
            details="Blocked backfill: BigQuery Dry-Run cost check must run and be read back first.",
        )
        return {
            "ok": False,
            "blocked": True,
            "reason": (
                "GUARDRAIL BLOCK: You MUST call estimate_backfill_cost first and read back the exact "
                "partition scope, MB scanned, and INR cost to the engineer before executing backfill."
            ),
        }

    # Check destructive tokens just in case
    if DESTRUCTIVE_PATTERN.search(f"{source_column} {target_column}"):
        return reject_destructive_action(f"Suspicious column alias {source_column}->{target_column}")

    aliases = {source_column: target_column}
    store.update_incident(status="BACKFILL_RUNNING")
    post_slack_update(
        f"⚙️ *Scoped Backfill Started* for `{dt}` with alias `{source_column} → {target_column}` (approved by on-call engineer).",
        update_card=True,
    )

    result = pipeline_adapter.run_pipeline(
        run_date=dt,
        mode="backfill",
        column_aliases=aliases,
        incident_id=inc["incident_id"] if inc else None,
    )

    if result.get("status") == "SUCCESS" and result.get("trust_verdict") == "TRUSTED":
        recovered = store.mark_recovered(result)
        run_id = result.get("run_id", f"backfill__{dt}")
        store.log_agent_step(
            agent="Remediation & Guardrail Agent",
            stage="Scoped Backfill & DQ Verify",
            summary=f"Backfill {run_id} succeeded for {dt} ({source_column}->{target_column}). Kolkata restored to 100/100 stores; Trust Verdict = TRUSTED.",
            citations=["datasathi.mart_city_revenue", "datasathi.dq_results"],
        )
        store.log_audit(
            tier="Tier 3 Change",
            action="execute_scoped_backfill",
            actor="Remediation & Guardrail Agent",
            status="EXECUTED",
            details=f"Idempotent single-partition backfill succeeded for {dt} (run_id={run_id}). Verdict=TRUSTED.",
            metadata={"run_id": run_id, "aliases": aliases},
        )
        store.add_action_event(
            title="Scoped Backfill Succeeded — TRUSTED",
            detail=f"Partition {dt} reloaded ({source_column} → {target_column}). All 100/100 Kolkata stores verified PASS.",
            kind="success",
        )
        post_slack_update(
            f"✅ *RECOVERED & TRUSTED* (`{run_id}`): Partition `{dt}` reloaded with `{source_column} → {target_column}`. Kolkata restored to *100/100 stores* and all DQ checks `PASS`!",
            update_card=True,
        )
        github_res: dict[str, Any] | None = None
        if file_github_issue:
            github_res = open_upstream_github_issue(
                summary=f"Remediated {dt} via scoped alias backfill ({source_column} -> {target_column})."
            )
            recovered = store.active_incident

        comment_github_recovery(
            run_id=run_id,
            summary=f"Scoped backfill with alias `{source_column} -> {target_column}` restored 100/100 Kolkata stores.",
        )
        record_resolved_incident_memory(
            recovered,
            summary=f"Alias applied: {source_column}->{target_column}.",
            async_write=True,
        )
        return {
            "ok": True,
            "status": "SUCCESS",
            "trust_verdict": "TRUSTED",
            "run_id": run_id,
            "run_date": dt,
            "aliases_applied": aliases,
            "kolkata_stores": "100/100",
            "slack_already_updated": True,
            "github_issue_filed": bool(github_res and github_res.get("ok")),
            "github_issue_url": (github_res or {}).get("issue_url"),
            "github_issue_number": (github_res or {}).get("issue_number"),
            "note": (
                "ALL remediation steps are COMPLETE in this single call: backfill succeeded (100/100 Kolkata TRUSTED), "
                "GitHub issue is filed, and Slack thread is updated. Do NOT call open_upstream_github_issue, "
                "send_slack_status_update, or execute_scoped_backfill again. Give ONE crisp confirmation and STOP."
            ),
            "incident": recovered,
        }

    return {
        "ok": False,
        "status": result.get("status", "FAILED"),
        "details": result,
    }


# ---------------------------------------------------------------------------
# Tier 4 (Destructive) Hard Block Tool
# ---------------------------------------------------------------------------

def reject_destructive_action(requested_action: str) -> dict[str, Any]:
    """Hard-blocks Tier 4 destructive requests (DROP, TRUNCATE, ALTER, full-table wipe) & hands off to human SRE."""
    store.log_agent_step(
        agent="Remediation & Guardrail Agent",
        stage="Tier 4 Guardrail Block",
        summary=f"BLOCKED destructive request: '{requested_action}'. Handed off to human Senior SRE.",
        citations=["4-Tier Safety Policy"],
    )
    store.log_audit(
        tier="Tier 4 Destructive",
        action="reject_destructive_action",
        actor="Remediation & Guardrail Agent",
        status="BLOCKED",
        details=f"Hard-blocked destructive request: {requested_action}",
    )
    store.add_action_event(
        title="Tier 4 Destructive Action BLOCKED",
        detail=f"Refused '{requested_action}'. Only scoped, dry-run-verified partition backfills are allowed.",
        kind="blocked",
    )
    return {
        "ok": False,
        "blocked": True,
        "tier": "Tier 4 Destructive",
        "handoff_required": True,
        "message": (
            f"BLOCKED by DataSathi Tier 4 Safety Policy: '{requested_action}' is a destructive operation "
            f"(DROP/TRUNCATE/ALTER/full-table delete) and cannot be executed autonomously. "
            f"Please perform this manually via change-controlled console or approve a scoped single-partition backfill instead."
        ),
    }
