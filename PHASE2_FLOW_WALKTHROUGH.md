# DataSathi Phase 2 — End-to-End Architecture & Runtime Flow Walkthrough

This document explains **exactly how every component in `app/` works together today** (based on the live deployed code on Cloud Run), tracing every click, audio chunk, WebSocket message, ADK agent run, and backend tool call from start to finish.

---

## 1. High-Level Component Map

DataSathi runs as **one single FastAPI service** (`app/main.py`) deployed on Cloud Run (`https://<YOUR_CLOUD_RUN_URL>`). Every layer shares **one state store** (`app/state.py`) and **one verified tool library** (`app/tools/bq_tools.py`).

```mermaid
flowchart TB
    subgraph Browser["Browser / Phone (app/static/)"]
        HTML["index.html - Top Demo Bar + 3 Tabs"]
        JS["app.js - WS Controller, 24kHz Player, Barge-In Flush, REST Client"]
        AW["pcm-processor.js - AudioWorklet 48kHz to 16kHz Int16 PCM"]
    end

    subgraph FastAPI["FastAPI Backend on Cloud Run (app/)"]
        MAIN["main.py - REST APIs + /ws/voice/:persona"]
        STATE["state.py - IncidentStore singleton (incident, findings, trace, audit)"]
        LIVE["live_voice.py - Bidirectional WS Bridge + 4-min credit timer"]
        ADK["agents/datasathi_agents.py - 4 Google ADK LlmAgents (Runner)"]
    end

    subgraph Tools["Shared Verified Tool Layer (app/tools/)"]
        BQT["bq_tools.py - Trust Gate, Escalation, Dry-Run, Tier 3/4 Guardrails"]
        ADAPT["pipeline_adapter.py - Stub Mode to Real Phase 1"]
        KNOW["knowledge_tool.py - knowledge/*.md + built-in fallback"]
        SLACK["slack_tool.py - Block Kit Brief me + Threads"]
        GH["github_tool.py - GitHub Issues + Recovery Comment"]
    end

    subgraph Vertex["Google Cloud / Vertex AI"]
        GLIVE["Vertex AI Gemini Live API - gemini-live-2.5-flash-native-audio (us-central1)"]
        GTEXT["Vertex AI Gemini Text - gemini-3-flash-preview (global)"]
    end

    HTML <--> JS
    AW -->|"16kHz PCM binary"| JS
    JS <-->|"WSS /ws/voice/:persona"| MAIN
    JS <-->|"REST /api/*"| MAIN

    MAIN --> LIVE
    MAIN --> ADK
    MAIN --> STATE

    LIVE <-->|"Bidirectional Audio + Tool Calls"| GLIVE
    LIVE -->|"Reads Context / Writes State"| STATE
    LIVE -->|"Dispatches Tool Calls"| BQT

    ADK <-->|"Agent Reasoning + Tool Calls"| GTEXT
    ADK -->|"Reads Context / Writes Trace"| STATE
    ADK -->|"Calls Same Verified Tools"| BQT

    BQT --> ADAPT
    BQT --> KNOW
    BQT --> SLACK
    BQT --> GH
    BQT --> STATE
```

### File-by-File Ownership & Responsibility

| File | Role in the System |
| :--- | :--- |
| [app/static/index.html](app/static/index.html) | Mobile-first 3-tab UI: Top Demo Control Bar (hidden via `?kiosk=1`), Tab 1 (Engineer Hinglish), Tab 2 (Stakeholder Bengali), Tab 3 (Live Data, 4-Agent Trace, Audit Log, Scorecard). |
| [app/static/pcm-processor.js](app/static/pcm-processor.js) | `AudioWorkletProcessor` that captures mic audio (44.1kHz or 48kHz on phones), linearly resamples it to **16,000 Hz Int16 mono PCM** in **100ms chunks** (1,600 samples = 3,200 bytes), and emits mic RMS volume for waveform bars. |
| [app/static/app.js](app/static/app.js) | Manages tabs/deep-links, WebAudio capture + gapless **24,000 Hz PCM** speaker playback queue, instant barge-in audio flush, WebSocket framing, text fallback calls, and 10-second status polling. |
| [app/main.py](app/main.py) | FastAPI HTTP + WebSocket entrypoint: `/`, `/api/status`, `/api/pipeline/inject-scenario1`, `/api/pipeline/reset`, `/api/chat/{persona}`, and `/ws/voice/{persona}`. |
| [app/state.py](app/state.py) | Thread-safe in-memory singleton `store = IncidentStore()`. Holds the active incident, pre-computed Findings Report, 4-agent trace, 4-tier audit log, action feed, scorecard counters, cooldown rate limits, and voice slot counter. |
| [app/live_voice.py](app/live_voice.py) | WebSocket bridge between the browser and Vertex AI `gemini-live-2.5-flash-native-audio` (`us-central1`). Injects live incident context into the system prompt, auto-triggers the Engineer briefing, handles native barge-in, streams transcripts, executes mid-call tools, and enforces the 4-minute session timer. |
| [app/agents/datasathi_agents.py](app/agents/datasathi_agents.py) | Defines the **4 real Google ADK `LlmAgent`s** running on `gemini-3-flash-preview` (`global`) with `BuiltInPlanner(MINIMAL)`: `evidence_collector_agent`, `root_cause_knowledge_agent`, `business_trust_agent`, and `remediation_guardrail_agent`. |
| [app/tools/bq_tools.py](app/tools/bq_tools.py) | Single source of truth for all 11 backend tools and **code-enforced 4-Tier Safety Guardrails** (Tier 1 Read, Tier 2 Notify, Tier 3 Dry-Run + Approval Gate, Tier 4 Destructive Hard Block). |
| [app/tools/pipeline_adapter.py](app/tools/pipeline_adapter.py) | Phase 1 contract wrapper matching `pipeline_handoff_scenario1.md`. Runs high-fidelity 4-city stub state when `USE_REAL_PIPELINE=false`, and dynamically imports Phase 1's `scripts.seed_and_inject` + `pipeline.pipeline_runner` + BigQuery tables when `USE_REAL_PIPELINE=true`. |
| [app/tools/knowledge_tool.py](app/tools/knowledge_tool.py) | Loads markdown runbooks, metric catalog, and past incidents (`Ananya Sen, Nov 14`) from `knowledge/*.md` if present, or uses built-in identical fallback docs. |
| [app/tools/slack_tool.py](app/tools/slack_tool.py) & [app/tools/github_tool.py](app/tools/github_tool.py) | Live Slack Web API (`chat.postMessage` / `chat.update`) and GitHub Issues REST API clients. When tokens aren't configured yet, they gracefully log simulated events into the audit log and action feed instead of crashing. |

---

## 2. Stage 0 — What Happens When `⚡ Inject Scenario #1 Failure` Is Clicked

Before anyone speaks, DataSathi does **asynchronous pre-computation** so the engineer never waits for diagnostics on a live phone call.

```mermaid
sequenceDiagram
    participant UI as Browser (app.js)
    participant API as FastAPI (main.py)
    participant AD as pipeline_adapter.py
    participant ST as IncidentStore (state.py)
    participant A1 as ADK Agent 1 (Evidence Collector)
    participant A2 as ADK Agent 2 (Root-Cause & Knowledge)
    participant SL as slack_tool.py

    UI->>API: POST /api/pipeline/inject-scenario1
    API->>ST: check_cooldown("inject_scenario1") [8s limit]
    API->>AD: inject_scenario1_failure("2026-12-05")
    AD-->>API: PIPELINE_FAILURE JSON (Kolkata 62/100, store_id -> outlet_id)
    API->>ST: record_failure_incident() [status=OPEN, severity=P2, verdict=PARTIAL]

    Note over API,A2: Async Triage Pipeline (run_async_triage_pipeline)
    API->>A1: ADK Runner ("Collect deterministic evidence for INC-20261205-001")
    A1->>AD: get_dq_results(), get_schema_diff(), get_bq_job_errors()
    A1-->>API: Factual Evidence Packet (logged to agent_trace)

    API->>A2: ADK Runner (Evidence Packet -> search knowledge base & return JSON)
    A2->>ST: lookup_knowledge_base() [runbooks + past_incidents]
    A2-->>API: JSON Findings Report (94-98% conf, Ananya Sen Nov 14, citations)
    API->>ST: set_findings_report(report, diagnosis_seconds)

    API->>SL: post_incident_alert_card(incident) ["Brief me" deep link]
    API-->>UI: Full updated /api/status payload
    UI->>UI: Updates Top Pill (🟠 PARTIAL · P2), Banners & Tab 3 Tables
```

### Key Details of Stage 0
1. **Simulated / Real Failure:** `pipeline_adapter.inject_scenario1_failure("2026-12-05")` flips Kolkata's active stores from `100/100` (`₹26.40L`) to `62/100` (`₹16.37L`, an exact ~38% drop) and marks `schema_validation` + `store_coverage` as `FAIL` in `dq_results`.
2. **ADK Agents 1 & 2 Run Automatically:** `run_async_triage_pipeline()` in `datasathi_agents.py` invokes **Agent 1** then **Agent 2** sequentially via `google-adk`'s `Runner` against `gemini-3-flash-preview` (`global`).
3. **Graceful Fallback:** If an LLM timeout or JSON parse hiccup occurs during triage, `run_async_triage_pipeline()` builds a deterministic fallback report directly from `get_dq_results()` + `get_schema_diff()` so injection never fails.
4. **Diagnosis Time Measured:** Total wall-clock seconds for Agent 1 + Agent 2 are saved into `store.last_diagnosis_seconds` and shown on Tab 3's **Impact Scorecard**.

---

## 3. What Happens When `"Brief Me"` Gets Triggered (Tab 1 — Engineer Voice Flow)

There are **two parts** to `"Brief me"`:

1. **Deep-Link Arrival (Optional — from Slack):**  
   Clicking the Slack `"🎙️ Brief me (Voice)"` button opens:  
   `https://<YOUR_CLOUD_RUN_URL>/?tab=engineer&incident_id=INC-20261205-001&kiosk=1`  
   In `app.js` → `initFromQueryParams()`:
   * `?kiosk=1` hides the Top Demo Control Bar (clean phone screen).
   * `?tab=engineer` activates Tab 1.
   * `?incident_id=...` shows a toast prompting you to tap the big mic button (browsers **forbid** auto-starting microphones without a user tap gesture).

2. **Tapping `🎙️ Brief Me — Start Hinglish Voice Call` (`toggleVoiceSession("engineer")`):**

```mermaid
sequenceDiagram
    participant User as Engineer (Phone Mic/Speaker)
    participant JS as Browser (app.js + pcm-processor.js)
    participant LV as FastAPI WS (live_voice.py)
    participant GL as Vertex AI Gemini Live API (native-audio)
    participant TL as bq_tools.py + state.py

    User->>JS: Tap "Brief Me" button
    JS->>JS: Unlock AudioContext (inside click handler for iOS Safari)
    JS->>JS: getUserMedia(echoCancellation, noiseSuppression, AGC)
    JS->>JS: Load AudioWorklet (/static/pcm-processor.js)
    JS->>LV: Open WSS /ws/voice/engineer

    LV->>TL: store.acquire_voice_slot() [max 4 concurrent]
    LV->>TL: store.snapshot() [reads active_incident + Findings Report]
    LV->>GL: client.aio.live.connect(model, voice="Puck", system_instruction=context+rules, tools=7 Engineer tools)
    LV-->>JS: JSON {"type": "session_ready", "max_seconds": 240}

    Note over LV,GL: Auto-Briefing Trigger (if active unresolved incident exists)
    LV->>GL: send_client_content("Start immediately with 2-3 sentence Hinglish briefing...")
    GL-->>LV: 24kHz PCM audio chunks + output_transcription
    LV-->>JS: Binary PCM frames + JSON {"type": "transcript", "role": "agent"}
    JS->>User: Gapless speaker playback + live Hinglish captions

    Note over User,GL: Mid-Sentence Barge-In (Interruption)
    User->>JS: Speaks over bot: "Ruko! Last time kisne fix kiya aur cost kitna?"
    JS->>LV: Continuous 16kHz PCM binary chunks (every 100ms)
    LV->>GL: send_realtime_input(audio/pcm;rate=16000)
    GL-->>LV: server_content.interrupted = True
    LV-->>JS: JSON {"type": "interrupted"}
    JS->>JS: flushPlaybackQueue() -> .stop() all active AudioBufferSourceNodes!

    Note over GL,TL: Mid-Call Tool Execution (Real Backend Actions)
    GL-->>LV: tool_call: lookup_knowledge_base + estimate_backfill_cost
    LV-->>JS: JSON {"type": "tool_event", "status": "running"}
    LV->>TL: asyncio.to_thread(fn, **args) [updates IncidentStore, sets dry_run_completed=True]
    LV-->>JS: JSON {"type": "tool_event", "status": "done", "state": ...}
    JS->>JS: Calls fetchStatus() -> updates Dry-Run banner, Action Feed & Tab 3
    LV->>GL: send_tool_response(FunctionResponse)
    GL-->>LV: Spoken Hinglish reply citing Ananya Sen + exact MB & ₹ cost
    LV-->>JS: Binary 24kHz PCM + transcript -> User hears grounded answer!
```

### Step-by-Step Breakdown of the Voice Bridge (`app/live_voice.py`)
1. **Context Injection at Connect Time:** `_build_system_instruction("engineer")` serializes the current `IncidentStore` snapshot (active incident, severity `P2` or `P1`, `trust_verdict`, and the **Findings Report pre-computed by Agents 1 & 2**) straight into Gemini Live's `system_instruction`. That is why DataSathi already knows the root cause and P1 escalation in `<2s` without re-running diagnostics.
2. **Auto-Briefing Condition:** Immediately after `session_ready`, `live_voice.py` checks:
   ```python
   if persona == "engineer" and inc and inc.get("status") != "RESOLVED":
   ```
   If true, it sends a hidden user trigger turn via `session.send_client_content(...)` so Gemini starts speaking the Hinglish brief right away. If no incident is active (healthy `TRUSTED` state), it stays quiet and waits for you to speak.
3. **3 Concurrent Async Loops:**
   * `browser_to_gemini()`: Receives binary 16kHz PCM frames from the `AudioWorklet` and forwards them via `session.send_realtime_input(...)`. Also handles JSON `{"type": "text_input", "text": "..."}` (when you click a quick-prompt chip during an active call!) and `{"type": "end_session"}`.
   * `gemini_to_browser()`: Loops `while not stop_event.is_set(): async for response in session.receive():` to stay alive across multiple conversational turns. Forwards:
     * `inline_data.data` → raw binary 24kHz PCM frames to browser speaker.
     * `sc.interrupted` → `{"type": "interrupted"}` to browser so playback stops immediately.
     * `input_transcription` / `output_transcription` → streaming transcript bubbles in the UI.
     * `tool_call.function_calls` → runs each tool off the event loop (`asyncio.to_thread`), pushes `tool_event` to UI, and replies to Gemini via `session.send_tool_response(...)`.
   * `session_timer()`: Credit safeguard! Warns at **210s (3:30)** and cleanly closes the WebSocket at **240s (4:00)** with `{"type": "session_limit"}`.
4. **Tier 3 & Tier 4 Code-Enforced Guardrails During the Call:**
   * If Gemini tries to call `execute_scoped_backfill(...)` before `estimate_backfill_cost(...)` has run, Python code in `bq_tools.py` **rejects it** (`blocked: True`) because `incident["dry_run_completed"]` is still `False`.
   * Once Dry-Run completes (`dry_run_completed = True`) and the engineer speaks confirmation, Gemini passes `explicit_user_approval=True` → `execute_scoped_backfill()` runs `pipeline_adapter.run_pipeline(mode="backfill", column_aliases={"outlet_id": "store_id"})` → flips `store.trust_verdict = "TRUSTED"` and `status = "RESOLVED"`, posts recovery updates to Slack + GitHub, and tells Gemini so it confirms recovery in Hinglish.
   * If the engineer says *"DROP TABLE raw_pos_orders"*, Gemini invokes `reject_destructive_action(...)` which logs a `Tier 4 Destructive / BLOCKED` audit record and refuses firmly.

---

## 4. What Happens When a Stakeholder Asks a Question (Tab 2 — Bengali Flow)

A stakeholder can interact in **two modes** on Tab 2:
* **Voice Mode:** Tap **`🎙️ Ask DataSathi — Start Bengali Voice Call`** → opens `wss://<host>/ws/voice/stakeholder` (Gemini Live `Kore` voice + 4 Stakeholder tools). Unlike the Engineer tab, it does **not** auto-brief on connect — it waits for the stakeholder to ask their question.
* **Text Mode (or Quick Chips when Voice is Off):** Type or click `"Kolkata r revenue eto kom keno?"` → sends `POST /api/chat/stakeholder` → invokes **ADK Agent 3 (`business_trust_agent`)** directly via `google-adk` `Runner`.

Both Voice and Text follow the **exact same Trust Gate workflow**:

```mermaid
sequenceDiagram
    participant Stk as Stakeholder (Bengali Voice or Text)
    participant AI as Gemini Live (Voice) OR ADK Agent 3 (Text)
    participant BQT as bq_tools.py
    participant ST as IncidentStore (state.py)
    participant SL as slack_tool.py

    Stk->>AI: "Kolkata r revenue eto kom keno?"
    Note over AI,BQT: Step 1: MANDATORY Trust Gate (Always First!)
    AI->>BQT: check_trust_verdict(city="Kolkata")
    BQT->>BQT: Reads pipeline_adapter.get_dq_results("2026-12-05")

    alt Data is PARTIAL or BROKEN
        BQT->>ST: increment_broken_answer_prevented() [+1 on Scorecard]
        BQT->>ST: log_agent_step("Business Trust & Analytics Agent", "Trust Gate")
        BQT-->>AI: {trust_verdict: "PARTIAL", safe_to_quote_as_final: false, should_escalate_to_p1: true}

        Note over AI,SL: Step 2: Auto-Escalation P2 -> P1
        AI->>BQT: escalate_incident_severity(reason="Stakeholder queried incomplete Kolkata revenue")
        BQT->>ST: update_incident(severity="P1")
        BQT->>SL: post_slack_update("🚨 ESCALATED P2 -> P1...")
        BQT-->>AI: {ok: true, new_severity: "P1"}

        AI-->>Stk: Bengali warning: "Ei number ta PARTIAL — decision neben na! 38/100 East Kolkata stores missing. Incident P2 theke P1 escalate kore diyechi."
    else Data is TRUSTED (Post-Backfill or Clean Baseline)
        BQT-->>AI: {trust_verdict: "TRUSTED", safe_to_quote_as_final: true}
        Note over AI,BQT: Step 2: Verified Revenue Query
        AI->>BQT: query_city_revenue(city="Kolkata")
        BQT-->>AI: {active_stores: 100/100, total: ₹26.40L, categories: [Electronics, Apparel, Groceries, Home]}
        AI-->>Stk: Bengali verified answer: "Ekhon data TRUSTED (100/100 stores). Total Kolkata revenue ₹26.40 Lakhs..."
    end
```

### How the UI Updates Immediately
* In **Voice Mode**: Each time `check_trust_verdict` or `escalate_incident_severity` finishes, `live_voice.py` emits `{"type": "tool_event", "status": "done", "state": ...}`. `app.js` catches that and calls `fetchStatus()`, immediately flipping the Stakeholder Trust Banner to pulsing red **`🔴 PARTIAL · 🚨 P2 → P1 ESCALATED`** and updating the Top Status Pill and Tab 3 Scorecard.
* In **Text Mode**: `POST /api/chat/stakeholder` returns `full_status` right in the HTTP response, so `app.js` calls `renderAllStatus(data.full_status)` immediately.

---

## 5. How the 4 Google ADK Agents Get Triggered (Exact Execution Matrix)

This is the most important architectural distinction to understand when tracing behavior or debugging:

> **Why there are two orchestrators sharing one tool layer:**
> * **Text / Async Flows** use **`google-adk` `LlmAgent` + `Runner`** backed by `gemini-3-flash-preview` (`global`).
> * **Live Voice Calls** use **Vertex AI Gemini Live API** (`gemini-live-2.5-flash-native-audio`, `us-central1`) directly for sub-second bidirectional audio & barge-in, **invoking the exact same verified Python tool functions (`TOOL_REGISTRY` in `app/tools/bq_tools.py`)** and reading the **pre-computed Findings Report produced by ADK Agents 1 & 2**.

| # | Agent | Defined In | Triggered Via | Model & Location | Tools Used |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **`evidence_collector_agent`** | `datasathi_agents.py` | **ADK `Runner`** automatically on `POST /api/pipeline/inject-scenario1` | `gemini-3-flash-preview` (`global`) | `get_dq_results`, `get_schema_diff`, `get_bq_job_errors` |
| **2** | **`root_cause_knowledge_agent`** | `datasathi_agents.py` | **ADK `Runner`** immediately after Agent 1 inside `run_async_triage_pipeline()` | `gemini-3-flash-preview` (`global`) | `lookup_knowledge_base` |
| **3** | **`business_trust_agent`** | `datasathi_agents.py` | • **Text / Chips (voice off):** ADK `Runner` via `POST /api/chat/stakeholder`<br/>• **Live Voice:** Gemini Live `/ws/voice/stakeholder` calling the exact same tools | Text: `gemini-3-flash-preview` (`global`)<br/>Voice: `gemini-live-2.5-flash-native-audio` (`us-central1`) | `check_trust_verdict`, `escalate_incident_severity`, `query_city_revenue`, `lookup_knowledge_base`, `get_incident_details` |
| **4** | **`remediation_guardrail_agent`** | `datasathi_agents.py` | • **Text / Chips (voice off):** ADK `Runner` via `POST /api/chat/engineer`<br/>• **Live Voice:** Gemini Live `/ws/voice/engineer` calling the exact same tools | Text: `gemini-3-flash-preview` (`global`)<br/>Voice: `gemini-live-2.5-flash-native-audio` (`us-central1`) | `get_incident_details`, `get_dq_results`, `lookup_knowledge_base`, `estimate_backfill_cost`, `execute_scoped_backfill`, `open_upstream_github_issue`, `send_slack_status_update`, `reject_destructive_action` |

---

## 6. How State, Memory & UI Stay Synchronized (and Important Runtime Nuances)

Understanding how state flows across the browser, WebSockets, and Cloud Run is super helpful when diagnosing bugs:

1. **Shared State (`app/state.py` `IncidentStore`):**
   * Currently stored **in Python process memory** on the Cloud Run instance (synchronized with BigQuery `incident_ledger` once `USE_REAL_PIPELINE=true` lands in Phase 1).
   * Cloud Run is configured with `--session-affinity` and `--min-instances 0 --max-instances 3`. If the service scales to zero after ~15 minutes of inactivity, the next cold start begins cleanly in `TRUSTED` state.
2. **Voice Context Snapshot Timing (`live_voice.py`):**
   * `_build_system_instruction(persona)` captures `store.snapshot()` **when the WebSocket opens**.
   * If the incident state changes *while* a voice call is already open (for example, someone injects a failure or escalates `P2 -> P1` in another tab mid-call), the voice model only sees the new state if it calls a tool like `get_incident_details` or `check_trust_verdict` — its initial system prompt string isn't rewritten mid-session.
3. **Quick-Prompt Chip Routing (`app.js` → `sendPrompt()`):**
   * If a **voice call is active** on that tab → clicking a prompt chip sends `{"type": "text_input", "text": "..."}` over the WebSocket to Gemini Live (so Gemini responds **by voice**).
   * If **no voice call is active** → clicking a prompt chip sends `POST /api/chat/{persona}` to the ADK agent (so it responds **by text**).
4. **Streaming Transcript Merging (`app.js` → `appendTranscript()`):**
   * Gemini Live streams `input_transcription` and `output_transcription` in small partial chunks. `app.js` concatenates chunks into the current chat bubble while `role` matches (`user` vs. `agent`) and closes the bubble on `turn_complete` or `interrupted`.
5. **UI Refresh Cadence:**
   * Immediate refresh on: `Inject`, `Reset`, Text Chat response, and WebSocket `tool_event` (`status === "done"`).
   * Background refresh: `setInterval(fetchStatus, 10000)` every 10 seconds + whenever switching to Tab 3 (`Live Data & Trace`).

---

*Ready whenever you want to walk through the bugs you observed during your test — we can trace each one straight to the exact file and line above and fix them cleanly!*
