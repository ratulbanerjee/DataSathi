"""Vertex AI Agent Engine Memory Bank wrapper for DataSathi.

Provides managed semantic long-term institutional memory across sessions,
Cloud Run cold starts, and languages (English, Hindi, Bengali, Tamil):
- `retrieve_team_memories(query)`: vector similarity recall for ADK agents & Live Voice
- `record_resolved_incident_memory(incident, summary)`: auto-learns resolved incidents
- `list_team_memories(limit)`: cached list for Tab 3 live observability
"""

from __future__ import annotations

import logging
import threading
import time
import warnings
from typing import Any

from app.config import get_settings
from app.state import store

logger = logging.getLogger(__name__)

TEAM_MEMORY_SCOPE: dict[str, str] = {
    "app_name": "datasathi",
    "user_id": "retail_data_team",
}

_client_lock = threading.Lock()
_cached_client: Any = None
_cached_key: tuple[str, str] | None = None

_list_lock = threading.Lock()
_cached_memories: list[dict[str, Any]] = []
_cached_memories_ts: float = 0.0
_LIST_CACHE_TTL_SEC = 25.0


def is_agent_engine_configured() -> bool:
    s = get_settings()
    return bool(s.agent_engine_enabled and s.gcp_project_id and s.agent_engine_id)


def engine_resource_name() -> str:
    s = get_settings()
    return f"projects/{s.gcp_project_id}/locations/{s.agent_engine_location}/reasoningEngines/{s.agent_engine_id}"


def _get_client():
    global _cached_client, _cached_key
    s = get_settings()
    key = (s.gcp_project_id, s.agent_engine_location)
    with _client_lock:
        if _cached_client is not None and _cached_key == key:
            return _cached_client
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import vertexai

            _cached_client = vertexai.Client(project=s.gcp_project_id, location=s.agent_engine_location)
        _cached_key = key
        return _cached_client


def invalidate_memory_cache() -> None:
    global _cached_memories_ts
    with _list_lock:
        _cached_memories_ts = 0.0


def retrieve_team_memories(query: str, top_k: int = 4) -> dict[str, Any]:
    """Semantically retrieves institutional incident memories from Vertex AI Memory Bank."""
    if not query or not is_agent_engine_configured():
        return {"enabled": False, "memories": [], "latency_ms": 0}

    t0 = time.monotonic()
    try:
        client = _get_client()
        raw_hits = list(
            client.agent_engines.memories.retrieve(
                name=engine_resource_name(),
                scope=TEAM_MEMORY_SCOPE,
                similarity_search_params={"search_query": query, "top_k": top_k},
            )
        )
        latency_ms = int((time.monotonic() - t0) * 1000)
        memories: list[dict[str, Any]] = []
        for hit in raw_hits:
            mem = getattr(hit, "memory", hit)
            fact = getattr(mem, "fact", "") or ""
            if not fact:
                continue
            mem_name = getattr(mem, "name", "") or ""
            mem_id = mem_name.rstrip("/").split("/")[-1] if mem_name else ""
            dist = getattr(hit, "distance", None)
            memories.append(
                {
                    "id": mem_id,
                    "fact": fact,
                    "distance": round(float(dist), 4) if dist is not None else None,
                }
            )

        store.record_agent_engine_event("recall")
        store.log_agent_step(
            agent="Vertex AI Agent Engine",
            stage="Memory Bank Semantic Recall",
            summary=f"Retrieved {len(memories)} semantic incident memories in {latency_ms}ms for '{query[:80]}'.",
            latency_ms=latency_ms,
            citations=["vertex_ai_memory_bank"],
        )
        return {"enabled": True, "memories": memories, "latency_ms": latency_ms}
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Vertex AI Memory Bank retrieve fallback (%dms): %s", latency_ms, exc)
        return {"enabled": True, "memories": [], "latency_ms": latency_ms, "error": str(exc)}


def list_team_memories(limit: int = 10, force_refresh: bool = False) -> list[dict[str, Any]]:
    """Lists stored memories in Vertex AI Memory Bank (briefly cached for UI polling)."""
    global _cached_memories, _cached_memories_ts
    if not is_agent_engine_configured():
        return []

    now = time.monotonic()
    with _list_lock:
        if not force_refresh and _cached_memories and (now - _cached_memories_ts) < _LIST_CACHE_TTL_SEC:
            return list(_cached_memories[:limit])

    try:
        client = _get_client()
        raw = list(client.agent_engines.memories.list(name=engine_resource_name()))
        items: list[dict[str, Any]] = []
        for m in raw:
            fact = getattr(m, "fact", "") or ""
            if not fact:
                continue
            mem_name = getattr(m, "name", "") or ""
            mem_id = mem_name.rstrip("/").split("/")[-1] if mem_name else ""
            created = getattr(m, "create_time", None)
            created_iso = created.strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(created, "strftime") else ""
            items.append({"id": mem_id, "fact": fact, "created_at": created_iso})

        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        with _list_lock:
            _cached_memories = items
            _cached_memories_ts = time.monotonic()
        return items[:limit]
    except Exception as exc:
        logger.warning("Vertex AI Memory Bank list failed: %s", exc)
        with _list_lock:
            return list(_cached_memories[:limit])


def _write_memory_sync(fact: str, incident_id: str) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        client = _get_client()
        op = client.agent_engines.memories.create(
            name=engine_resource_name(),
            fact=fact,
            scope=TEAM_MEMORY_SCOPE,
        )
        latency_ms = int((time.monotonic() - t0) * 1000)
        invalidate_memory_cache()
        store.record_agent_engine_event("write")
        store.log_audit(
            tier="Agent Engine · Memory Bank",
            action="memories.create",
            actor="Remediation & Guardrail Agent",
            status="EXECUTED",
            details=f"Persisted resolved incident {incident_id} into Vertex AI Memory Bank ({latency_ms}ms).",
            metadata={"incident_id": incident_id, "latency_ms": latency_ms},
        )
        store.add_action_event(
            title="🧠 Learned in Vertex AI Memory Bank",
            detail=f"Stored resolution for {incident_id} so future incidents & languages recall it semantically.",
            kind="success",
        )
        store.log_agent_step(
            agent="Vertex AI Agent Engine",
            stage="Memory Bank Consolidation",
            summary=f"Saved live resolution for {incident_id} into long-term team memory ({latency_ms}ms).",
            latency_ms=latency_ms,
            citations=["vertex_ai_memory_bank"],
        )
        return {"ok": True, "done": bool(getattr(op, "done", True)), "latency_ms": latency_ms}
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Vertex AI Memory Bank write failed for %s (%dms): %s", incident_id, latency_ms, exc)
        return {"ok": False, "error": str(exc), "latency_ms": latency_ms}


def record_resolved_incident_memory(
    incident: dict[str, Any] | None,
    summary: str = "",
    async_write: bool = True,
) -> dict[str, Any]:
    """Stores a newly resolved incident into Vertex AI Memory Bank so DataSathi learns live."""
    if not incident or not is_agent_engine_configured():
        return {"ok": False, "skipped": True}

    inc_id = incident.get("incident_id", "INC-UNKNOWN")
    run_date = incident.get("run_date", "")
    root_cause = incident.get("root_cause_summary", "POS schema drift (store_id renamed to outlet_id)")
    cost_inr = incident.get("dry_run_cost_inr")
    dry_bytes = incident.get("dry_run_bytes")
    gh_url = incident.get("github_issue_url") or "pending"
    backfill_id = incident.get("backfill_run_id") or "backfill"
    resolved_at = incident.get("resolved_at") or ""

    mb_str = f"{(int(dry_bytes) / (1024 * 1024)):.2f} MB" if dry_bytes is not None else "scoped partition"
    cost_str = f"₹{cost_inr}" if cost_inr is not None else "low-cost"

    fact = (
        f"Resolved incident {inc_id} (run_date={run_date}, resolved_at={resolved_at}): {root_cause} "
        f"Fixed via DataSathi single-partition backfill (run_id={backfill_id}, {mb_str}, est. {cost_str}) "
        f"mapping outlet_id->store_id, restoring 100/100 Kolkata stores to TRUSTED. "
        f"Upstream GitHub issue: {gh_url}. {summary}".strip()
    )

    if async_write:
        t = threading.Thread(
            target=_write_memory_sync,
            args=(fact, inc_id),
            name=f"memory-bank-write-{inc_id}",
            daemon=True,
        )
        t.start()
        return {"ok": True, "queued": True, "incident_id": inc_id}

    return _write_memory_sync(fact, inc_id)
