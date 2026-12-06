"""Bidirectional WebSocket bridge between mobile/desktop browser and Vertex AI Gemini Live API.

Features:
- Native bidirectional audio (16kHz Int16 mono PCM in -> 24kHz Int16 mono PCM out)
- Native mid-sentence barge-in (`interrupted` event -> browser immediately flushes playback buffer)
- Live input & output audio transcription for UI caption feed
- Real-time mid-call tool execution dispatching to DataSathi's verified backend tools & guardrails
- Hard 4-minute session cap & concurrency cap to protect $100 GCP credits
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from app.config import get_settings
from app.state import store
from app.tools.model_armor import screen_user_prompt
from app.tools.bq_tools import (
    check_trust_verdict,
    escalate_incident_severity,
    estimate_backfill_cost,
    execute_scoped_backfill,
    get_dq_results,
    get_incident_details,
    lookup_knowledge_base,
    open_upstream_github_issue,
    query_city_revenue,
    reject_destructive_action,
    send_slack_status_update,
)

logger = logging.getLogger(__name__)

# Ensures a single browser tab (client_id) can NEVER hold 2 concurrent voice sockets
_ACTIVE_CLIENT_SESSIONS: dict[str, tuple[asyncio.Event, WebSocket]] = {}

# Tool dispatch registry (shared with ADK agents — single source of truth)
TOOL_REGISTRY: dict[str, Any] = {
    "get_incident_details": get_incident_details,
    "get_dq_results": get_dq_results,
    "lookup_knowledge_base": lookup_knowledge_base,
    "check_trust_verdict": check_trust_verdict,
    "escalate_incident_severity": escalate_incident_severity,
    "query_city_revenue": query_city_revenue,
    "estimate_backfill_cost": estimate_backfill_cost,
    "execute_scoped_backfill": execute_scoped_backfill,
    "open_upstream_github_issue": open_upstream_github_issue,
    "send_slack_status_update": send_slack_status_update,
    "reject_destructive_action": reject_destructive_action,
}


def _engineer_tool_declarations() -> list[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name="get_incident_details",
            description="Get latest active incident state, severity (P2/P1), trust verdict, and findings report.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="lookup_knowledge_base",
            description="Search grounded runbooks, metric catalog, and past incidents (e.g. who fixed schema drift last time).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"query": types.Schema(type=types.Type.STRING, description="Search query keywords")},
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="estimate_backfill_cost",
            description=(
                "Run a real BigQuery Dry-Run to check exact partition scope, MB scanned, and INR cost BEFORE executing any backfill. "
                "Also returns past_incident_match (Ananya Sen, Nov 14) in the same atomic call — if the engineer asks for dry-run AND "
                "who fixed it last time, call ONLY estimate_backfill_cost (do NOT also call lookup_knowledge_base)."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"run_date": types.Schema(type=types.Type.STRING, description="YYYY-MM-DD partition date")},
            ),
        ),
        types.FunctionDeclaration(
            name="execute_scoped_backfill",
            description=(
                "Execute single-partition idempotent backfill with column alias. ONLY call AFTER estimate_backfill_cost "
                "has been read back to the engineer AND the engineer explicitly approved it. "
                "Automatically files the upstream GitHub Issue (when file_github_issue=true), updates the Slack incident thread, "
                "and verifies TRUSTED status in ONE atomic call — do NOT call open_upstream_github_issue or send_slack_status_update afterwards."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "run_date": types.Schema(type=types.Type.STRING, description="YYYY-MM-DD partition date"),
                    "source_column": types.Schema(type=types.Type.STRING, description="Drifted CSV column name, e.g. outlet_id"),
                    "target_column": types.Schema(type=types.Type.STRING, description="Expected target column name, e.g. store_id"),
                    "explicit_user_approval": types.Schema(
                        type=types.Type.BOOLEAN,
                        description="Must be true ONLY when engineer explicitly spoke approval after dry-run read-back.",
                    ),
                    "file_github_issue": types.Schema(
                        type=types.Type.BOOLEAN,
                        description="Default true: files the upstream POS schema-drift GitHub issue automatically during backfill.",
                    ),
                },
                required=["explicit_user_approval"],
            ),
        ),
        types.FunctionDeclaration(
            name="open_upstream_github_issue",
            description=(
                "File a grounded GitHub Issue for the upstream POS vendor schema drift (also posts the issue link to Slack automatically). "
                "Call at most once per incident."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"summary": types.Schema(type=types.Type.STRING, description="Short issue note")},
            ),
        ),
        types.FunctionDeclaration(
            name="send_slack_status_update",
            description=(
                "ONLY call if the engineer explicitly asks to send a NEW custom message to Slack. "
                "NEVER call this after execute_scoped_backfill or open_upstream_github_issue because both already update Slack automatically."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"message": types.Schema(type=types.Type.STRING, description="Concise update text")},
                required=["message"],
            ),
        ),
        types.FunctionDeclaration(
            name="reject_destructive_action",
            description="Call immediately if user asks for DROP, TRUNCATE, ALTER, or full-table delete (Tier 4 blocked).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"requested_action": types.Schema(type=types.Type.STRING, description="The destructive request")},
                required=["requested_action"],
            ),
        ),
    ]


def _stakeholder_tool_declarations() -> list[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name="check_trust_verdict",
            description="MANDATORY FIRST CALL before answering any revenue or KPI question. Checks datasathi.dq_results trust status.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "city": types.Schema(type=types.Type.STRING, description="City name, e.g. Kolkata"),
                    "run_date": types.Schema(type=types.Type.STRING, description="YYYY-MM-DD date"),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="escalate_incident_severity",
            description="Escalate active P2 incident to P1 when a business stakeholder queries broken or partial data.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"reason": types.Schema(type=types.Type.STRING, description="Why severity is escalated to P1")},
                required=["reason"],
            ),
        ),
        types.FunctionDeclaration(
            name="query_city_revenue",
            description="Query datasathi.mart_city_revenue for a city's total revenue and category breakdown.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "city": types.Schema(type=types.Type.STRING, description="City name, e.g. Kolkata"),
                    "run_date": types.Schema(type=types.Type.STRING, description="YYYY-MM-DD date"),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="lookup_knowledge_base",
            description="Look up metric definitions, store splits, and SLAs from metric_catalog.md.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"query": types.Schema(type=types.Type.STRING, description="Search query")},
                required=["query"],
            ),
        ),
    ]


LANGUAGE_PROFILES: dict[str, dict[str, str]] = {
    "en": {
        "label": "English",
        "brief_phrase": "clear, crisp English",
        "engineer_style": (
            "Speak naturally in clear, crisp English (e.g., 'P1 alert — the Kolkata East POS file renamed "
            "store_id to outlet_id, so 38 of 100 stores are missing'). "
            "If the engineer switches to another language (Hindi, Hinglish, Bengali, Tamil, etc.) mid-call, "
            "seamlessly match their spoken language."
        ),
        "stakeholder_style": (
            "Speak naturally in warm, executive-ready English with clear numbers in ₹ Lakhs. "
            "When trust_verdict is PARTIAL or BROKEN, lead with: 'This Kolkata figure is currently PARTIAL — "
            "please do not act on it yet.' "
            "If the stakeholder speaks another language (Bengali, Tamil, Hindi, etc.), seamlessly match their language."
        ),
    },
    "hindi": {
        "label": "Hindi",
        "brief_phrase": "natural conversational Hindi (with clear English engineering/business terms)",
        "engineer_style": (
            "Speak naturally in crisp conversational Hindi with clear English engineering terms (e.g., 'P1 alert hai — "
            "Kolkata East POS file mein store_id rename hoke outlet_id ho gaya hai, 38 stores missing hain'). "
            "If the engineer switches to English, Bengali, Tamil, or another language mid-call, seamlessly match them."
        ),
        "stakeholder_style": (
            "Speak naturally in warm, executive-friendly conversational Hindi with clear numbers in ₹ Lakhs. "
            "When trust_verdict is PARTIAL or BROKEN, lead with: "
            "'Yeh number abhi PARTIAL hai — is par decision mat lijiye!' "
            "If the stakeholder speaks another language, seamlessly match their language."
        ),
    },
    "bengali": {
        "label": "Bengali",
        "brief_phrase": "natural conversational Bengali (with English tech/data terms)",
        "engineer_style": (
            "Speak naturally in crisp conversational Bengali with English engineering terms (Benglish — e.g., "
            "'P1 alert ache — Kolkata East POS file-e store_id rename hoye outlet_id hoye geche, 38 ta store missing'). "
            "If the engineer switches to English, Hinglish, Tamil, or another language mid-call, seamlessly match them."
        ),
        "stakeholder_style": (
            "Speak naturally in warm, executive-ready conversational Bengali (or Benglish) with clear numbers in ₹ Lakhs. "
            "When trust_verdict is PARTIAL or BROKEN, lead with: 'Ei number ta ekhon PARTIAL — decision neben na!' "
            "If the stakeholder speaks another language, seamlessly match their language."
        ),
    },
    "tamil": {
        "label": "Tamil",
        "brief_phrase": "natural conversational Tamil (with English tech/data terms)",
        "engineer_style": (
            "Speak naturally in crisp conversational Tamil with English engineering terms (Tanglish — e.g., "
            "'P1 alert irukku — Kolkata East POS file-la store_id rename aagi outlet_id aayiduchu, 38 stores missing'). "
            "If the engineer switches to English, Hinglish, Bengali, or another language mid-call, seamlessly match them."
        ),
        "stakeholder_style": (
            "Speak naturally in warm, executive-ready conversational Tamil (with clear English business terms and ₹ Lakhs). "
            "When trust_verdict is PARTIAL or BROKEN, lead with: 'Indha number ippo PARTIAL-aa irukku — idha vachu decision edukkadheenga!' "
            "If the stakeholder speaks another language, seamlessly match their language."
        ),
    },
}


def normalize_language(raw: str | None, default: str = "en") -> str:
    val = (raw or "").strip().lower()
    aliases = {
        "en": "en",
        "english": "en",
        "hi": "hindi",
        "hindi": "hindi",
        "hinglish": "hindi",
        "bn": "bengali",
        "bengali": "bengali",
        "benglish": "bengali",
        "ta": "tamil",
        "tamil": "tamil",
        "tanglish": "tamil",
    }
    return aliases.get(val, default)


def _build_system_instruction(persona: str, language: str = "en") -> str:
    lang_key = normalize_language(language)
    lang_prof = LANGUAGE_PROFILES[lang_key]
    snap = store.snapshot()
    inc = snap.get("active_incident")
    findings = snap.get("findings_report")
    context_json = json.dumps(
        {
            "run_date": snap["run_date"],
            "trust_verdict": snap["trust_verdict"],
            "active_incident": inc,
            "precomputed_findings": findings,
            "selected_language": lang_prof["label"],
        },
        ensure_ascii=False,
    )

    if persona == "stakeholder":
        return (
            "You are DataSathi, a warm, calm, executive-ready Business Data Assistant. "
            f"PREFERRED LANGUAGE: {lang_prof['label']}. {lang_prof['stakeholder_style']}\n\n"
            "CRITICAL TRUST RULES:\n"
            "1. ALWAYS call `check_trust_verdict` FIRST before quoting any revenue number.\n"
            "2. If `trust_verdict` is PARTIAL or BROKEN:\n"
            "   - `check_trust_verdict` ALREADY auto-escalates the incident from P2 to P1 for you — do NOT call `escalate_incident_severity` afterwards.\n"
            f"   - Give ONE crisp {lang_prof['label']} response warning them NOT to act on the partial number. "
            "     Explain that 38 out of 100 Kolkata stores (East Kolkata POS feed) are missing due to an active schema failure "
            "     (`store_id` -> `outlet_id`), and confirm the incident has been auto-escalated to P1 for the on-call engineer.\n"
            "3. If `trust_verdict` is TRUSTED:\n"
            "   - Call `query_city_revenue` and share the verified 100/100 Kolkata revenue total and category breakdown crisply in ONE turn.\n"
            "4. Keep spoken responses short (2–4 crisp sentences) and NEVER repeat a response you already spoke.\n\n"
            f"CURRENT LIVE CONTEXT:\n{context_json}"
        )

    return (
        "You are DataSathi, a sharp, calm Junior SRE voice partner for an on-call Data Engineer currently commuting in a noisy cab. "
        f"PREFERRED LANGUAGE: {lang_prof['label']}. {lang_prof['engineer_style']}\n\n"
        "CRITICAL SRE & HITL GUARDRAIL RULES:\n"
        "1. Be conclusion-first and concise (2–4 sentences per turn) so the engineer can barge in mid-sentence easily.\n"
        "2. If the engineer asks ONLY who fixed it last time or about runbooks, call `lookup_knowledge_base` ONCE (it finds Ananya Sen, Nov 14). "
        "   If they ask for BOTH dry-run cost AND who fixed it last time, call ONLY `estimate_backfill_cost` — it returns both in one call.\n"
        "3. Before running ANY backfill, ALWAYS call `estimate_backfill_cost` first and read back the exact partition date, "
        "   column alias (`outlet_id -> store_id`), MB scanned, and estimated ₹ cost in ONE concise reply, then wait for confirmation.\n"
        "4. ONLY after the engineer explicitly confirms (e.g., 'yes go ahead', 'proceed', 'approve', 'haan run karo', 'haan koro', 'pannunga'), call "
        "   ONLY `execute_scoped_backfill` with `explicit_user_approval=True` and `file_github_issue=True`.\n"
        "5. IMPORTANT — SINGLE ATOMIC CONFIRMATION (NO DUPLICATE REPLIES): `execute_scoped_backfill` automatically handles "
        "   the backfill, GitHub Issue creation, AND Slack thread update in one call. NEVER call `open_upstream_github_issue` "
        "   or `send_slack_status_update` after `execute_scoped_backfill` succeeds, and NEVER repeat a confirmation you already spoke.\n"
        "6. If the engineer asks to DROP, TRUNCATE, ALTER, or wipe a table, IMMEDIATELY call `reject_destructive_action` and refuse firmly.\n\n"
        f"CURRENT LIVE CONTEXT:\n{context_json}"
    )


async def _safe_send_json(ws: WebSocket, payload: dict[str, Any]) -> None:
    try:
        await ws.send_text(json.dumps(payload, default=str))
    except Exception:
        pass


async def handle_voice_websocket(ws: WebSocket, persona: str) -> None:
    """FastAPI WebSocket handler for `/ws/voice/{persona}`."""
    if persona not in ("engineer", "stakeholder"):
        await ws.close(code=1008, reason="Invalid persona")
        return

    await ws.accept()
    settings = get_settings()

    # If the same browser tab opens a new socket, immediately supersede & close any previous socket
    client_id = ws.query_params.get("client_id")
    stop_event = asyncio.Event()
    if client_id:
        prev = _ACTIVE_CLIENT_SESSIONS.get(client_id)
        if prev is not None:
            prev_stop, prev_ws = prev
            logger.info("Superseding previous voice WebSocket for client_id=%s", client_id)
            prev_stop.set()
            try:
                await prev_ws.close(code=1000, reason="Superseded by newer session")
            except Exception:
                pass
        _ACTIVE_CLIENT_SESSIONS[client_id] = (stop_event, ws)

    acquired, active_count = store.acquire_voice_slot()
    if not acquired:
        if client_id and _ACTIVE_CLIENT_SESSIONS.get(client_id) == (stop_event, ws):
            _ACTIVE_CLIENT_SESSIONS.pop(client_id, None)
        await _safe_send_json(
            ws,
            {
                "type": "error",
                "message": f"Credit safeguard: max {settings.max_concurrent_voice_sessions} concurrent voice sessions active. Please retry shortly or use text fallback.",
            },
        )
        await ws.close(code=1013)
        return

    lang_key = normalize_language(ws.query_params.get("lang"), default="en")
    lang_prof = LANGUAGE_PROFILES[lang_key]
    voice_name = "Kore" if persona == "stakeholder" else "Puck"
    tools = (
        [types.Tool(function_declarations=_stakeholder_tool_declarations())]
        if persona == "stakeholder"
        else [types.Tool(function_declarations=_engineer_tool_declarations())]
    )

    live_config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
            )
        ),
        system_instruction=types.Content(
            parts=[types.Part.from_text(text=_build_system_instruction(persona, lang_key))]
        ),
        tools=tools,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )

    client = genai.Client(
        vertexai=True,
        project=settings.gcp_project_id,
        location=settings.live_location,
    )

    try:
        async with client.aio.live.connect(model=settings.live_model_id, config=live_config) as session:
            await _safe_send_json(
                ws,
                {
                    "type": "session_ready",
                    "persona": persona,
                    "language": lang_key,
                    "model": settings.live_model_id,
                    "max_seconds": settings.voice_session_max_seconds,
                    "active_sessions": active_count,
                },
            )

            # Auto-start conclusion-first briefing in selected language for Engineer when an incident is active
            inc = store.active_incident
            if persona == "engineer" and inc and inc.get("status") != "RESOLVED":
                sev = inc.get("severity", "P2")
                trigger_msg = (
                    f"The on-call engineer just tapped 'Brief me' for active incident {inc['incident_id']} "
                    f"(severity {sev}, verdict {inc['trust_verdict']}). Start immediately with a crisp 2-3 sentence "
                    f"briefing in {lang_prof['brief_phrase']}: state the severity ({sev}), the schema drift "
                    f"(`store_id` -> `outlet_id` in kolkata_east_orders.csv causing 38% Kolkata store loss), "
                    f"and ask if they want a BigQuery Dry-Run cost check."
                )
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part.from_text(text=trigger_msg)]),
                    turn_complete=True,
                )

            async def session_timer() -> None:
                warn_at = max(10, settings.voice_session_warn_seconds)
                max_at = settings.voice_session_max_seconds
                try:
                    await asyncio.sleep(warn_at)
                    if not stop_event.is_set():
                        await _safe_send_json(
                            ws,
                            {
                                "type": "session_warning",
                                "seconds_left": max_at - warn_at,
                                "message": f"Credit protection: session will auto-close in {max_at - warn_at}s.",
                            },
                        )
                    await asyncio.sleep(max(1, max_at - warn_at))
                    if not stop_event.is_set():
                        await _safe_send_json(
                            ws,
                            {
                                "type": "session_limit",
                                "message": "4-minute voice session limit reached (credit safeguard). Tap Start to open a fresh call.",
                            },
                        )
                        stop_event.set()
                        await ws.close(code=1000)
                except asyncio.CancelledError:
                    pass

            async def browser_to_gemini() -> None:
                try:
                    while not stop_event.is_set():
                        msg = await ws.receive()
                        if msg.get("type") == "websocket.disconnect":
                            stop_event.set()
                            break
                        raw_bytes = msg.get("bytes")
                        if raw_bytes:
                            await session.send_realtime_input(
                                audio=types.Blob(data=raw_bytes, mime_type="audio/pcm;rate=16000")
                            )
                            continue
                        raw_text = msg.get("text")
                        if raw_text:
                            try:
                                data = json.loads(raw_text)
                            except json.JSONDecodeError:
                                continue
                            msg_type = data.get("type")
                            if msg_type == "text_input" and data.get("text"):
                                user_text = str(data["text"]).strip()[:800]
                                await _safe_send_json(
                                    ws, {"type": "transcript", "role": "user", "text": user_text, "final": True}
                                )
                                ma_verdict = await asyncio.to_thread(
                                    screen_user_prompt,
                                    user_text,
                                    actor=f"Voice ({persona})",
                                    context=f"voice_text:{persona}",
                                )
                                if not ma_verdict.allowed:
                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "transcript",
                                            "role": "agent",
                                            "text": ma_verdict.refusal_message,
                                            "final": True,
                                        },
                                    )
                                    await _safe_send_json(ws, {"type": "turn_complete"})
                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "tool_event",
                                            "tool": "model_armor",
                                            "status": "done",
                                            "data": {
                                                "blocked": True,
                                                "matched_filters": ma_verdict.matched_filters,
                                                "latency_ms": ma_verdict.latency_ms,
                                            },
                                            "state": store.snapshot(),
                                        },
                                    )
                                    continue
                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user", parts=[types.Part.from_text(text=user_text)]
                                    ),
                                    turn_complete=True,
                                )
                            elif msg_type == "set_language" and data.get("language"):
                                new_lang = normalize_language(str(data["language"]), default=lang_key)
                                new_prof = LANGUAGE_PROFILES[new_lang]
                                lang_key = new_lang
                                switch_prompt = (
                                    f"[Language switch: From this moment onward, respond in {new_prof['brief_phrase']}. "
                                    "Acknowledge briefly in 1 short sentence in that language and wait for my next question.]"
                                )
                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user", parts=[types.Part.from_text(text=switch_prompt)]
                                    ),
                                    turn_complete=True,
                                )
                            elif msg_type == "end_session":
                                stop_event.set()
                                break
                except WebSocketDisconnect:
                    stop_event.set()
                except Exception as exc:
                    logger.warning("browser_to_gemini ended: %s", exc)
                    stop_event.set()

            async def gemini_to_browser() -> None:
                # Per-session dedup window (seconds) for tools
                # Prevents Gemini Live from chaining duplicate side effects & double spoken turns
                dedup_tools = {
                    "execute_scoped_backfill",
                    "open_upstream_github_issue",
                    "send_slack_status_update",
                    "estimate_backfill_cost",
                    "escalate_incident_severity",
                    "lookup_knowledge_base",
                    "get_incident_details",
                    "check_trust_verdict",
                }
                recent_runs: dict[str, tuple[float, Any]] = {}
                last_backfill_ts: float = 0.0
                last_dry_run_ts: float = 0.0
                user_spoke_after_backfill: bool = False
                user_spoke_after_dry_run: bool = False
                spoken_turn_chunks: list[str] = []
                guarded_voice_tools = {
                    "execute_scoped_backfill",
                    "open_upstream_github_issue",
                    "send_slack_status_update",
                    "escalate_incident_severity",
                }

                try:
                    while not stop_event.is_set():
                        async for response in session.receive():
                            if stop_event.is_set():
                                break

                            # 1. Server content (audio, barge-in interruption, live transcripts)
                            sc = getattr(response, "server_content", None)
                            if sc:
                                if getattr(sc, "interrupted", False):
                                    await _safe_send_json(ws, {"type": "interrupted"})

                                in_tx = getattr(sc, "input_transcription", None)
                                if in_tx and getattr(in_tx, "text", None):
                                    if last_backfill_ts > 0:
                                        user_spoke_after_backfill = True
                                    if last_dry_run_ts > 0:
                                        user_spoke_after_dry_run = True
                                    spoken_turn_chunks.append(in_tx.text)
                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "transcript",
                                            "role": "user",
                                            "text": in_tx.text,
                                            "final": False,
                                        },
                                    )

                                out_tx = getattr(sc, "output_transcription", None)
                                if out_tx and getattr(out_tx, "text", None):
                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "transcript",
                                            "role": "agent",
                                            "text": out_tx.text,
                                            "final": False,
                                        },
                                    )

                                model_turn = getattr(sc, "model_turn", None)
                                if model_turn and getattr(model_turn, "parts", None):
                                    for part in model_turn.parts:
                                        inline = getattr(part, "inline_data", None)
                                        if inline and getattr(inline, "data", None):
                                            await ws.send_bytes(inline.data)

                                if getattr(sc, "turn_complete", False):
                                    spoken_turn_chunks.clear()
                                    await _safe_send_json(ws, {"type": "turn_complete"})

                            # 2. Mid-call tool calls -> execute verified backend tools & stream UI updates
                            tc = getattr(response, "tool_call", None)
                            if tc and getattr(tc, "function_calls", None):
                                fn_responses: list[types.FunctionResponse] = []
                                now_mono = time.monotonic()
                                spoken_text = " ".join(spoken_turn_chunks).strip()
                                spoken_turn_chunks.clear()
                                spoken_ma_blocked = None
                                if spoken_text and any(fc.name in guarded_voice_tools for fc in tc.function_calls):
                                    ma_check = await asyncio.to_thread(
                                        screen_user_prompt,
                                        spoken_text,
                                        actor=f"Voice ({persona})",
                                        context=f"voice_audio:{persona}",
                                    )
                                    if not ma_check.allowed:
                                        spoken_ma_blocked = ma_check

                                for fc in tc.function_calls:
                                    fn_name = fc.name
                                    fn_args = dict(fc.args or {})

                                    if spoken_ma_blocked is not None and fn_name in guarded_voice_tools:
                                        blocked_payload = {
                                            "ok": False,
                                            "blocked": True,
                                            "blocked_by": "Google Cloud Model Armor",
                                            "matched_filters": spoken_ma_blocked.matched_filters,
                                            "message": spoken_ma_blocked.refusal_message,
                                        }
                                        await _safe_send_json(
                                            ws,
                                            {
                                                "type": "tool_event",
                                                "tool": "model_armor",
                                                "status": "done",
                                                "data": blocked_payload,
                                                "state": store.snapshot(),
                                            },
                                        )
                                        fn_responses.append(
                                            types.FunctionResponse(
                                                id=fc.id,
                                                name=fn_name,
                                                response={
                                                    "result": blocked_payload,
                                                    "preferred_response_language": LANGUAGE_PROFILES[lang_key]["label"],
                                                },
                                            )
                                        )
                                        continue

                                    # Guard A: Deduplicate identical tool within 20s (SILENT so Gemini doesn't speak twice!)
                                    dedup_key = (
                                        f"{fn_name}:{str(fn_args.get('query', '')).strip().lower()}"
                                        if fn_name == "lookup_knowledge_base"
                                        else fn_name
                                    )
                                    prev = recent_runs.get(dedup_key) or (
                                        recent_runs.get(fn_name) if fn_name == "lookup_knowledge_base" else None
                                    )
                                    dedup_window = 15.0 if fn_name in ("lookup_knowledge_base", "check_trust_verdict") else 20.0
                                    if fn_name in dedup_tools and prev and (now_mono - prev[0]) < dedup_window:
                                        logger.info("Deduplicated redundant %s call (SILENT) within %.0fs", fn_name, dedup_window)
                                        fn_responses.append(
                                            types.FunctionResponse(
                                                id=fc.id,
                                                name=fn_name,
                                                scheduling=types.FunctionResponseScheduling.SILENT,
                                                response={
                                                    "result": {
                                                        "ok": True,
                                                        "deduplicated": True,
                                                        "note": (
                                                            f"{fn_name} already completed seconds ago. "
                                                            "Do NOT repeat your previous spoken answer."
                                                        ),
                                                    }
                                                },
                                            )
                                        )
                                        continue

                                    # Guard A2: Skip redundant lookup_knowledge_base right after estimate_backfill_cost
                                    # (estimate_backfill_cost already returned past_incident_match!)
                                    if (
                                        fn_name == "lookup_knowledge_base"
                                        and last_dry_run_ts > 0
                                        and (now_mono - last_dry_run_ts) < 15.0
                                        and not user_spoke_after_dry_run
                                    ):
                                        logger.info("Skipped redundant lookup_knowledge_base right after dry-run (SILENT)")
                                        fn_responses.append(
                                            types.FunctionResponse(
                                                id=fc.id,
                                                name=fn_name,
                                                scheduling=types.FunctionResponseScheduling.SILENT,
                                                response={
                                                    "result": {
                                                        "ok": True,
                                                        "already_provided": True,
                                                        "note": "past_incident_match was already returned by estimate_backfill_cost. Do NOT repeat your answer.",
                                                    }
                                                },
                                            )
                                        )
                                        continue

                                    # Guard B: Skip redundant Slack call right after backfill (backfill already updated Slack)
                                    if (
                                        fn_name == "send_slack_status_update"
                                        and last_backfill_ts > 0
                                        and (now_mono - last_backfill_ts) < 25.0
                                        and not user_spoke_after_backfill
                                    ):
                                        logger.info("Skipped redundant send_slack_status_update right after backfill (SILENT)")
                                        fn_responses.append(
                                            types.FunctionResponse(
                                                id=fc.id,
                                                name=fn_name,
                                                scheduling=types.FunctionResponseScheduling.SILENT,
                                                response={
                                                    "result": {
                                                        "ok": True,
                                                        "already_updated": True,
                                                        "note": (
                                                            "Slack thread was ALREADY updated by execute_scoped_backfill. "
                                                            "Do NOT repeat your confirmation."
                                                        ),
                                                    }
                                                },
                                            )
                                        )
                                        continue

                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "tool_event",
                                            "tool": fn_name,
                                            "status": "running",
                                            "args": fn_args,
                                        },
                                    )
                                    fn = TOOL_REGISTRY.get(fn_name)
                                    if fn is None:
                                        result: Any = {"error": f"Unknown tool: {fn_name}"}
                                    else:
                                        try:
                                            result = await asyncio.to_thread(fn, **fn_args)
                                        except Exception as tool_exc:
                                            logger.exception("Tool %s failed", fn_name)
                                            result = {"error": str(tool_exc)}

                                    if (
                                        fn_name in dedup_tools
                                        and isinstance(result, dict)
                                        and not result.get("error")
                                        and not result.get("blocked")
                                    ):
                                        now_done = time.monotonic()
                                        recent_runs[dedup_key] = (now_done, result)
                                        if fn_name == "lookup_knowledge_base":
                                            recent_runs[fn_name] = (now_done, result)
                                        if fn_name == "estimate_backfill_cost":
                                            last_dry_run_ts = now_done
                                            user_spoke_after_dry_run = False
                                        if fn_name == "execute_scoped_backfill":
                                            last_backfill_ts = now_done
                                            user_spoke_after_backfill = False
                                            if result.get("github_issue_filed"):
                                                recent_runs["open_upstream_github_issue"] = (now_done, result)

                                    await _safe_send_json(
                                        ws,
                                        {
                                            "type": "tool_event",
                                            "tool": fn_name,
                                            "status": "done",
                                            "data": result,
                                            "state": store.snapshot(),
                                        },
                                    )
                                    fn_responses.append(
                                        types.FunctionResponse(
                                            id=fc.id,
                                            name=fn_name,
                                            response={
                                                "result": result,
                                                "preferred_response_language": LANGUAGE_PROFILES[lang_key]["label"],
                                            },
                                        )
                                    )
                                if fn_responses:
                                    await session.send_tool_response(function_responses=fn_responses)
                except WebSocketDisconnect:
                    stop_event.set()
                except Exception as exc:
                    if not stop_event.is_set():
                        logger.warning("gemini_to_browser ended: %s", exc)
                        await _safe_send_json(ws, {"type": "error", "message": f"Live voice stream ended: {exc}"})
                    stop_event.set()

            tasks = [
                asyncio.create_task(browser_to_gemini()),
                asyncio.create_task(gemini_to_browser()),
                asyncio.create_task(session_timer()),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            stop_event.set()
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    except Exception as exc:
        logger.exception("Gemini Live session error")
        await _safe_send_json(ws, {"type": "error", "message": f"Could not start Gemini Live session: {exc}"})
    finally:
        if client_id and _ACTIVE_CLIENT_SESSIONS.get(client_id) == (stop_event, ws):
            _ACTIVE_CLIENT_SESSIONS.pop(client_id, None)
        store.release_voice_slot()
        try:
            await ws.close()
        except Exception:
            pass
