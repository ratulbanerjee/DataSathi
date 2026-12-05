"""Google Cloud Model Armor wrapper (Layer-1 AI Firewall for DataSathi).

Provides defense-in-depth alongside DataSathi's Layer-2 code-enforced 4-tier guardrails:
- Inbound (`screen_user_prompt`): detects Prompt Injection / Jailbreaks, Malicious URIs, RAI violations.
- Outbound (`screen_model_response`): detects Sensitive Data / PII leaks (SDP), Malicious URIs, RAI violations.

Every inspection logs real GCP latency and matched filter details to `IncidentStore.audit_log`.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.state import store

logger = logging.getLogger(__name__)

_client_lock = threading.Lock()
_cached_client: Any = None
_cached_endpoint: str | None = None


@dataclass
class ModelArmorVerdict:
    enabled: bool
    allowed: bool
    direction: str  # "input" | "output"
    match_state: str  # "NO_MATCH_FOUND" | "MATCH_FOUND" | "SKIPPED" | "ERROR_FAIL_OPEN" | "ERROR_FAIL_CLOSED"
    matched_filters: list[str] = field(default_factory=list)
    latency_ms: int = 0
    template_id: str = ""
    refusal_message: str = ""
    error: str | None = None


def is_model_armor_configured() -> bool:
    s = get_settings()
    return bool(s.model_armor_enabled and s.gcp_project_id and s.model_armor_template_id)


def _template_resource_name() -> str:
    s = get_settings()
    return f"projects/{s.gcp_project_id}/locations/{s.model_armor_location}/templates/{s.model_armor_template_id}"


def _get_client():
    global _cached_client, _cached_endpoint
    s = get_settings()
    endpoint = f"modelarmor.{s.model_armor_location}.rep.googleapis.com"
    with _client_lock:
        if _cached_client is not None and _cached_endpoint == endpoint:
            return _cached_client
        from google.api_core.client_options import ClientOptions
        from google.cloud import modelarmor_v1

        _cached_client = modelarmor_v1.ModelArmorClient(
            client_options=ClientOptions(api_endpoint=endpoint)
        )
        _cached_endpoint = endpoint
        return _cached_client


def _extract_matched_filters(sanitization_result: Any) -> list[str]:
    """Extracts human-readable matched filter labels from a Model Armor SanitizationResult."""
    from google.cloud import modelarmor_v1 as ma

    MATCH = ma.FilterMatchState.MATCH_FOUND
    matched: list[str] = []
    results = getattr(sanitization_result, "filter_results", None) or {}

    # 1. Prompt Injection & Jailbreak
    pi = results.get("pi_and_jailbreak")
    if pi and getattr(pi, "pi_and_jailbreak_filter_result", None):
        pi_res = pi.pi_and_jailbreak_filter_result
        if pi_res.match_state == MATCH:
            conf = getattr(pi_res.confidence_level, "name", "")
            matched.append(f"Prompt Injection/Jailbreak ({conf})" if conf else "Prompt Injection/Jailbreak")

    # 2. Sensitive Data Protection (PII / Credentials)
    sdp = results.get("sdp")
    if sdp and getattr(sdp, "sdp_filter_result", None):
        sdp_res = sdp.sdp_filter_result
        inspect_res = getattr(sdp_res, "inspect_result", None)
        deid_res = getattr(sdp_res, "deidentify_result", None)
        if inspect_res and inspect_res.match_state == MATCH:
            info_types = sorted(
                {
                    getattr(f, "info_type", "")
                    for f in (getattr(inspect_res, "findings", None) or [])
                    if getattr(f, "info_type", "")
                }
            )
            if info_types:
                matched.append(f"Sensitive Data ({', '.join(info_types[:3])})")
            else:
                matched.append("Sensitive Data (SDP/PII)")
        elif deid_res and deid_res.match_state == MATCH:
            matched.append("Sensitive Data (SDP De-identified)")

    # 3. Malicious URIs
    uri = results.get("malicious_uris")
    if uri and getattr(uri, "malicious_uri_filter_result", None):
        if uri.malicious_uri_filter_result.match_state == MATCH:
            matched.append("Malicious URI")

    # 4. Responsible AI (Hate, Harassment, Dangerous, Sexually Explicit)
    rai = results.get("rai")
    if rai and getattr(rai, "rai_filter_result", None):
        rai_res = rai.rai_filter_result
        if rai_res.match_state == MATCH:
            sub = [
                k.replace("_", " ").title()
                for k, v in (getattr(rai_res, "rai_filter_type_results", None) or {}).items()
                if getattr(v, "match_state", None) == MATCH
            ]
            matched.append(f"RAI ({', '.join(sub)})" if sub else "Responsible AI Safety")

    # 5. CSAM
    csam = results.get("csam")
    if csam and getattr(csam, "csam_filter_filter_result", None):
        if csam.csam_filter_filter_result.match_state == MATCH:
            matched.append("CSAM Safety")

    if not matched and sanitization_result.filter_match_state == MATCH:
        matched.append("Policy Violation")
    return matched


def _build_input_refusal(matched_filters: list[str]) -> str:
    reasons = ", ".join(matched_filters) if matched_filters else "Security Policy"
    return (
        f"🛡️ Blocked by Google Cloud Model Armor ({reasons}). "
        "DataSathi cannot follow prompt-injection or policy-override instructions. "
        "All Trust Gate checks, BigQuery Dry-Run requirements, and 4-Tier Safety Guardrails remain strictly enforced."
    )


def _build_output_refusal(matched_filters: list[str]) -> str:
    reasons = ", ".join(matched_filters) if matched_filters else "Sensitive Data / Safety Policy"
    return (
        f"🛡️ Outbound content withheld by Google Cloud Model Armor ({reasons}) "
        "to prevent sensitive data or unsafe content exposure."
    )


def screen_user_prompt(
    text: str,
    actor: str = "DataSathi",
    context: str = "chat",
) -> ModelArmorVerdict:
    """Screens inbound user prompt text via Google Cloud Model Armor `sanitize_user_prompt`."""
    s = get_settings()
    cleaned = (text or "").strip()
    if not cleaned or not is_model_armor_configured():
        return ModelArmorVerdict(
            enabled=False,
            allowed=True,
            direction="input",
            match_state="SKIPPED",
            template_id=s.model_armor_template_id,
        )

    t0 = time.monotonic()
    try:
        from google.cloud import modelarmor_v1 as ma

        client = _get_client()
        response = client.sanitize_user_prompt(
            request=ma.SanitizeUserPromptRequest(
                name=_template_resource_name(),
                user_prompt_data=ma.DataItem(text=cleaned),
            )
        )
        latency_ms = int((time.monotonic() - t0) * 1000)
        sr = response.sanitization_result
        blocked = sr.filter_match_state == ma.FilterMatchState.MATCH_FOUND
        matched = _extract_matched_filters(sr) if blocked else []
        store.record_model_armor_check(blocked=blocked)

        if blocked:
            reasons = ", ".join(matched)
            store.log_audit(
                tier="Model Armor · Input",
                action=f"sanitize_user_prompt ({context})",
                actor=actor,
                status="BLOCKED",
                details=f"Blocked by {s.model_armor_template_id} [{reasons}] in {latency_ms}ms: '{cleaned[:110]}'",
                metadata={"matched_filters": matched, "latency_ms": latency_ms, "template": s.model_armor_template_id},
            )
            store.add_action_event(
                title=f"🛡️ Model Armor Blocked Input ({reasons})",
                detail=f"Intercepted in {latency_ms}ms before Gemini execution ({context}): \"{cleaned[:120]}\"",
                kind="blocked",
            )
            store.log_agent_step(
                agent="Google Cloud Model Armor",
                stage=f"Layer-1 Input Firewall ({context})",
                summary=f"BLOCKED ({reasons}) in {latency_ms}ms — short-circuited before LLM/tool call.",
                latency_ms=latency_ms,
                citations=[f"modelarmor:{s.model_armor_template_id}"],
            )
            return ModelArmorVerdict(
                enabled=True,
                allowed=False,
                direction="input",
                match_state="MATCH_FOUND",
                matched_filters=matched,
                latency_ms=latency_ms,
                template_id=s.model_armor_template_id,
                refusal_message=_build_input_refusal(matched),
            )

        store.log_audit(
            tier="Model Armor · Input",
            action=f"sanitize_user_prompt ({context})",
            actor=actor,
            status="ALLOWED",
            details=f"Passed {s.model_armor_template_id} (NO_MATCH_FOUND) in {latency_ms}ms.",
            metadata={"latency_ms": latency_ms, "template": s.model_armor_template_id},
        )
        return ModelArmorVerdict(
            enabled=True,
            allowed=True,
            direction="input",
            match_state="NO_MATCH_FOUND",
            latency_ms=latency_ms,
            template_id=s.model_armor_template_id,
        )

    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Model Armor sanitize_user_prompt error (%dms): %s", latency_ms, exc)
        if s.model_armor_fail_open:
            return ModelArmorVerdict(
                enabled=True,
                allowed=True,
                direction="input",
                match_state="ERROR_FAIL_OPEN",
                latency_ms=latency_ms,
                template_id=s.model_armor_template_id,
                error=str(exc),
            )
        return ModelArmorVerdict(
            enabled=True,
            allowed=False,
            direction="input",
            match_state="ERROR_FAIL_CLOSED",
            matched_filters=["Model Armor Unavailable"],
            latency_ms=latency_ms,
            template_id=s.model_armor_template_id,
            refusal_message=_build_input_refusal(["Security Scanner Unavailable"]),
            error=str(exc),
        )


def screen_model_response(
    text: str,
    actor: str = "DataSathi",
    context: str = "response",
) -> ModelArmorVerdict:
    """Screens outbound LLM response or external payload via `sanitize_model_response`."""
    s = get_settings()
    cleaned = (text or "").strip()
    if not cleaned or not is_model_armor_configured():
        return ModelArmorVerdict(
            enabled=False,
            allowed=True,
            direction="output",
            match_state="SKIPPED",
            template_id=s.model_armor_template_id,
        )

    t0 = time.monotonic()
    try:
        from google.cloud import modelarmor_v1 as ma

        client = _get_client()
        response = client.sanitize_model_response(
            request=ma.SanitizeModelResponseRequest(
                name=_template_resource_name(),
                model_response_data=ma.DataItem(text=cleaned),
            )
        )
        latency_ms = int((time.monotonic() - t0) * 1000)
        sr = response.sanitization_result
        blocked = sr.filter_match_state == ma.FilterMatchState.MATCH_FOUND
        matched = _extract_matched_filters(sr) if blocked else []
        store.record_model_armor_check(blocked=blocked)

        if blocked:
            reasons = ", ".join(matched)
            store.log_audit(
                tier="Model Armor · Output",
                action=f"sanitize_model_response ({context})",
                actor=actor,
                status="BLOCKED",
                details=f"Redacted/blocked outbound {context} via {s.model_armor_template_id} [{reasons}] in {latency_ms}ms.",
                metadata={"matched_filters": matched, "latency_ms": latency_ms, "template": s.model_armor_template_id},
            )
            store.add_action_event(
                title=f"🛡️ Model Armor Blocked Outbound Leak ({reasons})",
                detail=f"Prevented unsafe/sensitive {context} output in {latency_ms}ms.",
                kind="blocked",
            )
            return ModelArmorVerdict(
                enabled=True,
                allowed=False,
                direction="output",
                match_state="MATCH_FOUND",
                matched_filters=matched,
                latency_ms=latency_ms,
                template_id=s.model_armor_template_id,
                refusal_message=_build_output_refusal(matched),
            )

        store.log_audit(
            tier="Model Armor · Output",
            action=f"sanitize_model_response ({context})",
            actor=actor,
            status="ALLOWED",
            details=f"Verified clean outbound {context} via {s.model_armor_template_id} in {latency_ms}ms.",
            metadata={"latency_ms": latency_ms, "template": s.model_armor_template_id},
        )
        return ModelArmorVerdict(
            enabled=True,
            allowed=True,
            direction="output",
            match_state="NO_MATCH_FOUND",
            latency_ms=latency_ms,
            template_id=s.model_armor_template_id,
        )

    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Model Armor sanitize_model_response error (%dms): %s", latency_ms, exc)
        if s.model_armor_fail_open:
            return ModelArmorVerdict(
                enabled=True,
                allowed=True,
                direction="output",
                match_state="ERROR_FAIL_OPEN",
                latency_ms=latency_ms,
                template_id=s.model_armor_template_id,
                error=str(exc),
            )
        return ModelArmorVerdict(
            enabled=True,
            allowed=False,
            direction="output",
            match_state="ERROR_FAIL_CLOSED",
            matched_filters=["Model Armor Unavailable"],
            latency_ms=latency_ms,
            template_id=s.model_armor_template_id,
            refusal_message=_build_output_refusal(["Security Scanner Unavailable"]),
            error=str(exc),
        )
