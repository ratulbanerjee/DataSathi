"""FastAPI entrypoint for DataSathi — serves mobile-first 3-tab UI, REST APIs, ADK Agents, and Gemini Live WebSockets."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents.datasathi_agents import run_async_triage_pipeline, run_text_chat
from app.config import get_settings
from app.live_voice import handle_voice_websocket
from app.state import store
from app.tools.agent_engine_memory import is_agent_engine_configured, list_team_memories
from app.tools.model_armor import is_model_armor_configured
from app.tools.pipeline_adapter import pipeline_adapter
from app.tools.slack_tool import post_incident_alert_card

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("datasathi")

STATIC_DIR = Path(__file__).resolve().parent / "static"

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    await asyncio.to_thread(store.hydrate_from_bigquery)
    yield
    await asyncio.to_thread(store.flush_ledger_sync, 5.0)


app = FastAPI(
    title="DataSathi — Voice Junior SRE for Data Teams",
    version="1.0.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CHAT_RATE_LOCK = threading.Lock()
_CHAT_TIMESTAMPS: deque[float] = deque()
_CHAT_MAX_PER_MINUTE = 20


def _validate_run_date(raw: str | None, fallback: str) -> str:
    val = (raw or "").strip() or fallback
    if not _DATE_RE.fullmatch(val):
        raise HTTPException(status_code=400, detail="run_date must be formatted as YYYY-MM-DD")
    try:
        datetime.strptime(val, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid calendar run_date") from exc
    return val


def _enforce_chat_rate_limit() -> None:
    now = time.monotonic()
    with _CHAT_RATE_LOCK:
        while _CHAT_TIMESTAMPS and (now - _CHAT_TIMESTAMPS[0]) > 60.0:
            _CHAT_TIMESTAMPS.popleft()
        if len(_CHAT_TIMESTAMPS) >= _CHAT_MAX_PER_MINUTE:
            raise HTTPException(
                status_code=429,
                detail="Rate limit active (credit safeguard). Please wait a moment before sending another message.",
            )
        _CHAT_TIMESTAMPS.append(now)


class DateRequest(BaseModel):
    run_date: str | None = Field(default=None, max_length=16)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=800)
    session_id: str | None = Field(default=None, max_length=80)
    language: str | None = Field(default=None, max_length=24)


@app.get("/healthz")
@app.get("/api/health")
async def healthz() -> dict[str, Any]:
    s = get_settings()
    return {
        "status": "ok",
        "live_model": s.live_model_id,
        "text_model": s.text_model_id,
        "use_real_pipeline": s.use_real_pipeline,
        "model_armor_enabled": is_model_armor_configured(),
        "model_armor_template_id": s.model_armor_template_id if is_model_armor_configured() else None,
        "agent_engine_enabled": is_agent_engine_configured(),
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def get_status(run_date: str | None = None) -> dict[str, Any]:
    dt = _validate_run_date(run_date, store.run_date)
    snap = store.snapshot()
    cities, dq, memories = await asyncio.gather(
        asyncio.to_thread(pipeline_adapter.get_city_summary, dt),
        asyncio.to_thread(pipeline_adapter.get_dq_results, dt),
        asyncio.to_thread(list_team_memories, 8),
    )
    settings = get_settings()
    if settings.use_real_pipeline and dq and not snap.get("active_incident"):
        if any(r.get("trust_verdict") == "BROKEN" for r in dq):
            snap["trust_verdict"] = "BROKEN"
        elif any(r.get("status") == "FAIL" or r.get("trust_verdict") == "PARTIAL" for r in dq):
            snap["trust_verdict"] = "PARTIAL"
        else:
            snap["trust_verdict"] = "TRUSTED"
    return {
        **snap,
        "cities": cities,
        "dq_results": dq,
        "memory_bank": memories,
        "config": {
            "live_model": settings.live_model_id,
            "text_model": settings.text_model_id,
            "voice_session_max_seconds": settings.voice_session_max_seconds,
            "slack_configured": bool(settings.slack_bot_token and settings.slack_channel_id),
            "github_configured": bool(settings.github_token and settings.github_repo),
            "use_real_pipeline": settings.use_real_pipeline,
            "model_armor_enabled": is_model_armor_configured(),
            "model_armor_template_id": settings.model_armor_template_id if is_model_armor_configured() else None,
            "agent_engine_enabled": is_agent_engine_configured(),
        },
    }


@app.post("/api/pipeline/inject-scenario1")
async def inject_scenario1(req: DateRequest | None = None) -> dict[str, Any]:
    ok, wait_s = store.check_cooldown("inject_scenario1")
    if not ok:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit active (credit safeguard). Please wait {wait_s}s before injecting again.",
        )

    dt = _validate_run_date(req.run_date if req else None, get_settings().default_run_date)
    payload = await asyncio.to_thread(pipeline_adapter.inject_scenario1_failure, dt)
    incident = store.record_failure_incident(payload)

    store.log_audit(
        tier="Tier 1 Read",
        action="inject_scenario1_failure",
        actor="Demo Controller",
        status="EXECUTED",
        details=f"Injected Scenario #1 schema drift (store_id -> outlet_id) on kolkata_east_orders.csv for {dt}.",
    )
    store.add_action_event(
        title="Scenario #1 Failure Injected",
        detail=f"kolkata_east_orders.csv drifted (store_id → outlet_id). Kolkata dropped to 62/100 stores (~38% revenue drop).",
        kind="failure",
    )

    # Run Agent 1 (Evidence Collector) + Agent 2 (Root-Cause & Knowledge) asynchronously to pre-compute Findings Report
    findings = await run_async_triage_pipeline(incident)

    # Refresh incident with findings summary and post Slack "Brief me" card
    latest_inc = store.active_incident or incident
    slack_res = await asyncio.to_thread(post_incident_alert_card, latest_inc)

    return {
        "ok": True,
        "event": payload,
        "incident": store.active_incident,
        "findings_report": findings,
        "slack": slack_res,
        "status": await get_status(dt),
    }


@app.post("/api/pipeline/reset")
async def reset_pipeline(req: DateRequest | None = None) -> dict[str, Any]:
    ok, wait_s = store.check_cooldown("reset")
    if not ok:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit active. Please wait {wait_s}s before resetting again.",
        )

    dt = _validate_run_date(req.run_date if req else None, get_settings().default_run_date)
    payload = await asyncio.to_thread(pipeline_adapter.reset_to_clean, dt)
    store.reset_clean(dt)
    store.log_audit(
        tier="Tier 1 Read",
        action="reset_to_clean",
        actor="Demo Controller",
        status="EXECUTED",
        details=f"Restored clean 100/100 Kolkata baseline for {dt} (Trust Verdict = TRUSTED).",
    )
    store.add_action_event(
        title="Reset to Clean Baseline (TRUSTED)",
        detail=f"All 4 cities (Kolkata 100/100 stores) verified PASS for {dt}.",
        kind="success",
    )
    return {
        "ok": True,
        "event": payload,
        "status": await get_status(dt),
    }


@app.post("/api/chat/{persona}")
async def chat_fallback(persona: str, req: ChatRequest) -> dict[str, Any]:
    if persona not in ("engineer", "stakeholder"):
        raise HTTPException(status_code=400, detail="persona must be 'engineer' or 'stakeholder'")
    clean_msg = req.message.strip()
    if not clean_msg:
        raise HTTPException(status_code=400, detail="message cannot be empty")
    _enforce_chat_rate_limit()
    res = await run_text_chat(
        persona=persona,
        message=clean_msg,
        session_id=req.session_id,
        language=req.language,
    )
    return {
        **res,
        "full_status": await get_status(),
    }


@app.websocket("/ws/voice/{persona}")
async def voice_ws(ws: WebSocket, persona: str) -> None:
    await handle_voice_websocket(ws, persona)
