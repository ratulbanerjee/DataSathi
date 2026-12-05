"""Slack Bot API integration for DataSathi ("Brief me" Block Kit card + threaded updates)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.state import store
from app.tools.model_armor import screen_model_response

logger = logging.getLogger(__name__)
SLACK_API_BASE = "https://slack.com/api"


def _build_brief_me_url(incident_id: str) -> str:
    settings = get_settings()
    base = settings.app_base_url.rstrip("/")
    qs = urlencode({"tab": "engineer", "incident_id": incident_id, "kiosk": "1"})
    return f"{base}/?{qs}"


def _build_alert_blocks(incident: dict[str, Any]) -> list[dict[str, Any]]:
    inc_id = incident["incident_id"]
    sev = incident.get("severity", "P2")
    verdict = incident.get("trust_verdict", "PARTIAL")
    status = incident.get("status", "OPEN")
    cities = ", ".join(incident.get("affected_cities") or ["Kolkata"])
    root_cause = incident.get("root_cause_summary", "Schema drift in kolkata_east_orders.csv")
    brief_url = _build_brief_me_url(inc_id)

    emoji = "🟢" if status == "RESOLVED" else ("🔴" if sev == "P1" else "🟠")
    header_text = (
        f"{emoji} DataSathi RESOLVED · {inc_id} ({verdict})"
        if status == "RESOLVED"
        else f"{emoji} DataSathi Alert · {sev} · {verdict} ({inc_id})"
    )

    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header_text[:150]}},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Pipeline:*\n`{incident.get('pipeline_id', 'orders_daily_pipeline')}`"},
                {"type": "mrkdwn", "text": f"*Date / Impact:*\n`{incident.get('run_date')}` · {cities}"},
                {"type": "mrkdwn", "text": f"*Severity / Verdict:*\n*{sev}* · `{verdict}`"},
                {"type": "mrkdwn", "text": f"*Status:*\n`{status}`"},
            ],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Pre-Computed Findings:*\n{root_cause}"},
        },
    ]

    if status != "RESOLVED":
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "🎙️ Brief me (Voice)"},
                        "style": "primary",
                        "url": brief_url,
                    }
                ],
            }
        )
    return blocks


def post_incident_alert_card(incident: dict[str, Any]) -> dict[str, Any]:
    """Posts the Slack Block Kit 'Brief me' alert card (Tier 2 Notify)."""
    settings = get_settings()
    brief_url = _build_brief_me_url(incident["incident_id"])
    blocks = _build_alert_blocks(incident)

    if not settings.slack_bot_token or not settings.slack_channel_id:
        store.log_audit(
            tier="Tier 2 Notify",
            action="slack_post_alert_card",
            actor="DataSathi",
            status="SIMULATED",
            details=f"Slack token not configured; prepared 'Brief me' card linking to {brief_url}",
        )
        store.add_action_event(
            title="Slack Alert Card Prepared",
            detail=f"'Brief me' deep-link ready ({incident['severity']} · {incident['trust_verdict']}). Configure SLACK_BOT_TOKEN to post live.",
            kind="slack",
            url=brief_url,
            url_label="Open Brief Me Link",
        )
        return {"ok": False, "mode": "unconfigured", "brief_url": brief_url}

    try:
        resp = httpx.post(
            f"{SLACK_API_BASE}/chat.postMessage",
            headers={"Authorization": f"Bearer {settings.slack_bot_token}"},
            json={
                "channel": settings.slack_channel_id,
                "text": f"DataSathi Alert ({incident['severity']}): {incident['root_cause_summary']}",
                "blocks": blocks,
            },
            timeout=10.0,
        )
        data = resp.json()
        if data.get("ok"):
            ts = data.get("ts")
            store.update_incident(slack_thread_ts=ts)
            store.log_audit(
                tier="Tier 2 Notify",
                action="slack_post_alert_card",
                actor="DataSathi",
                status="EXECUTED",
                details=f"Posted Slack 'Brief me' card to {settings.slack_channel_id} (ts={ts})",
            )
            store.add_action_event(
                title="Slack 'Brief me' Card Posted",
                detail=f"Posted {incident['severity']} alert card to Slack channel {settings.slack_channel_id}.",
                kind="slack",
                url=brief_url,
                url_label="Open Brief Me",
            )
            return {"ok": True, "ts": ts, "channel": settings.slack_channel_id, "brief_url": brief_url}

        err = data.get("error", "unknown_error")
        logger.warning("Slack chat.postMessage failed: %s", err)
        store.log_audit(
            tier="Tier 2 Notify",
            action="slack_post_alert_card",
            actor="DataSathi",
            status="FAILED",
            details=f"Slack API error: {err}",
        )
        return {"ok": False, "error": err, "brief_url": brief_url}
    except Exception as exc:
        logger.warning("Slack request exception: %s", exc)
        return {"ok": False, "error": str(exc), "brief_url": brief_url}


def post_slack_update(message: str, update_card: bool = True) -> dict[str, Any]:
    """Posts a threaded status update and optionally refreshes the parent alert card (Tier 2 Notify)."""
    settings = get_settings()
    inc = store.active_incident
    thread_ts = inc.get("slack_thread_ts") if inc else None

    # Layer-1 Model Armor outbound check before sending Slack thread messages
    ma_out = screen_model_response(
        message,
        actor="Slack Tool",
        context="slack_update",
    )
    if not ma_out.allowed:
        return {
            "ok": False,
            "blocked": True,
            "blocked_by": "Google Cloud Model Armor",
            "matched_filters": ma_out.matched_filters,
            "error": ma_out.refusal_message,
        }

    if not settings.slack_bot_token or not settings.slack_channel_id:
        store.log_audit(
            tier="Tier 2 Notify",
            action="post_slack_update",
            actor="Remediation & Guardrail Agent",
            status="SIMULATED",
            details=f"Slack update logged (token unconfigured): {message}",
        )
        store.add_action_event(
            title="Slack Thread Update (Local Log)",
            detail=message,
            kind="slack",
        )
        return {"ok": True, "mode": "unconfigured", "message": message}

    headers = {"Authorization": f"Bearer {settings.slack_bot_token}"}
    result: dict[str, Any] = {"ok": False, "message": message}
    try:
        payload: dict[str, Any] = {
            "channel": settings.slack_channel_id,
            "text": message,
        }
        if thread_ts:
            payload["thread_ts"] = thread_ts
        resp = httpx.post(
            f"{SLACK_API_BASE}/chat.postMessage",
            headers=headers,
            json=payload,
            timeout=10.0,
        )
        data = resp.json()
        result["ok"] = bool(data.get("ok"))
        result["ts"] = data.get("ts")
        if not result["ok"]:
            result["error"] = data.get("error")

        if update_card and inc and thread_ts:
            httpx.post(
                f"{SLACK_API_BASE}/chat.update",
                headers=headers,
                json={
                    "channel": settings.slack_channel_id,
                    "ts": thread_ts,
                    "text": f"DataSathi Update: {inc.get('status')} ({inc.get('severity')})",
                    "blocks": _build_alert_blocks(inc),
                },
                timeout=10.0,
            )

        store.log_audit(
            tier="Tier 2 Notify",
            action="post_slack_update",
            actor="DataSathi",
            status="EXECUTED" if result["ok"] else "FAILED",
            details=message,
        )
        store.add_action_event(
            title="Slack Thread Updated",
            detail=message,
            kind="slack",
        )
        return result
    except Exception as exc:
        logger.warning("Slack update error: %s", exc)
        return {"ok": False, "error": str(exc), "message": message}
