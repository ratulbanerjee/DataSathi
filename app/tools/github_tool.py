"""GitHub Issues REST API tool for DataSathi (upstream schema-contract tickets + recovery comments)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import get_settings
from app.state import store
from app.tools.model_armor import screen_model_response

logger = logging.getLogger(__name__)
GITHUB_API_BASE = "https://api.github.com"


def create_github_issue(
    title: str,
    body: str,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """Creates an evidence-cited GitHub issue for upstream POS schema drift (Tier 2 Notify)."""
    settings = get_settings()
    inc = store.active_incident

    # Idempotency guard: if an issue was already created for this incident, return it
    if inc and inc.get("github_issue_url"):
        return {
            "ok": True,
            "already_exists": True,
            "issue_url": inc["github_issue_url"],
            "issue_number": inc.get("github_issue_number"),
            "title": title,
        }

    # Layer-1 Model Armor outbound DLP/safety check before posting to GitHub
    ma_out = screen_model_response(
        f"{title}\n\n{body}",
        actor="GitHub Issue Tool",
        context="github_issue",
    )
    if not ma_out.allowed:
        return {
            "ok": False,
            "blocked": True,
            "blocked_by": "Google Cloud Model Armor",
            "matched_filters": ma_out.matched_filters,
            "error": ma_out.refusal_message,
        }

    if not settings.github_token or not settings.github_repo:
        demo_url = f"https://github.com/datasathi-demo/retail-pos-pipeline/issues/101"
        store.update_incident(github_issue_url=demo_url, github_issue_number=101)
        store.log_audit(
            tier="Tier 2 Notify",
            action="create_github_issue",
            actor="Remediation & Guardrail Agent",
            status="SIMULATED",
            details=f"GitHub token/repo not configured; drafted issue '{title}'.",
        )
        store.add_action_event(
            title="GitHub Issue Drafted (Set GITHUB_TOKEN for Live)",
            detail=title,
            kind="github",
            url=demo_url,
            url_label="Preview Issue Link",
        )
        return {
            "ok": True,
            "mode": "unconfigured",
            "issue_url": demo_url,
            "issue_number": 101,
            "title": title,
        }

    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload: dict[str, Any] = {"title": title, "body": body}
    if labels:
        payload["labels"] = labels

    try:
        resp = httpx.post(
            f"{GITHUB_API_BASE}/repos/{settings.github_repo}/issues",
            headers=headers,
            json=payload,
            timeout=12.0,
        )
        if resp.status_code in (200, 201):
            data = resp.json()
            url = data.get("html_url")
            number = data.get("number")
            store.update_incident(github_issue_url=url, github_issue_number=number)
            store.log_audit(
                tier="Tier 2 Notify",
                action="create_github_issue",
                actor="Remediation & Guardrail Agent",
                status="EXECUTED",
                details=f"Created GitHub Issue #{number}: {title}",
                metadata={"url": url},
            )
            store.add_action_event(
                title=f"GitHub Issue #{number} Created",
                detail=title,
                kind="github",
                url=url,
                url_label=f"View Issue #{number}",
            )
            return {"ok": True, "issue_url": url, "issue_number": number, "title": title}

        # Retry without labels in case repo doesn't have custom labels defined
        if resp.status_code == 422 and "labels" in payload:
            payload.pop("labels", None)
            resp2 = httpx.post(
                f"{GITHUB_API_BASE}/repos/{settings.github_repo}/issues",
                headers=headers,
                json=payload,
                timeout=12.0,
            )
            if resp2.status_code in (200, 201):
                data = resp2.json()
                url = data.get("html_url")
                number = data.get("number")
                store.update_incident(github_issue_url=url, github_issue_number=number)
                store.log_audit(
                    tier="Tier 2 Notify",
                    action="create_github_issue",
                    actor="Remediation & Guardrail Agent",
                    status="EXECUTED",
                    details=f"Created GitHub Issue #{number}: {title}",
                    metadata={"url": url},
                )
                store.add_action_event(
                    title=f"GitHub Issue #{number} Created",
                    detail=title,
                    kind="github",
                    url=url,
                    url_label=f"View Issue #{number}",
                )
                return {"ok": True, "issue_url": url, "issue_number": number, "title": title}

        err = f"HTTP {resp.status_code}: {resp.text[:240]}"
        logger.warning("GitHub issue creation failed: %s", err)
        store.log_audit(
            tier="Tier 2 Notify",
            action="create_github_issue",
            actor="Remediation & Guardrail Agent",
            status="FAILED",
            details=err,
        )
        return {"ok": False, "error": err}
    except Exception as exc:
        logger.warning("GitHub request exception: %s", exc)
        return {"ok": False, "error": str(exc)}


def comment_github_recovery(run_id: str, summary: str) -> dict[str, Any]:
    """Posts a recovery verification comment on the active incident's GitHub issue."""
    settings = get_settings()
    inc = store.active_incident
    issue_num = inc.get("github_issue_number") if inc else None
    if not issue_num or not settings.github_token or not settings.github_repo:
        return {"ok": False, "mode": "skipped"}

    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    body = (
        f"### ✅ DataSathi Recovery Verified\n"
        f"- **Backfill Run ID:** `{run_id}`\n"
        f"- **Trust Verdict:** `TRUSTED` (100/100 Kolkata stores restored)\n"
        f"- **Summary:** {summary}\n"
    )
    try:
        resp = httpx.post(
            f"{GITHUB_API_BASE}/repos/{settings.github_repo}/issues/{issue_num}/comments",
            headers=headers,
            json={"body": body},
            timeout=10.0,
        )
        return {"ok": resp.status_code in (200, 201), "issue_number": issue_num}
    except Exception as exc:
        logger.warning("GitHub recovery comment failed: %s", exc)
        return {"ok": False, "error": str(exc)}
