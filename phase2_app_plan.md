# DataSathi — Phase 2 Architecture & Build Plan (`app/`)

**Owner:** Ratul (Voice App + 4 ADK Agents + Backend Actions + Cloud Run Deployment)  
**Target Window:** Fri Dec 4 Evening → Sat Dec 5 Evening (ready for Sun Dec 6 demo recording & submission)  
**Working Directory:** `./app`

---

## 1. The Big Picture

Phase 2 builds **one single FastAPI service deployed on Cloud Run** (`https://datasathi-....run.app`) that handles three jobs:
1. Serves a **judge-proof, mobile-first 3-tab web app** (works cold for any judge AND opens cleanly on your phone from Slack `"Brief me"`).
2. Streams **low-latency, interruptible Hinglish & Bengali voice** between the browser and **Vertex AI Gemini Live API** over WebSockets.
3. Runs **4 real Google ADK agents** and executes **real backend actions** (BigQuery Dry-Run, scoped backfill via teammate's Phase 1 pipeline, Slack Bot updates, GitHub Issues).

```mermaid
flowchart LR
    subgraph Client["Phone / Judge Browser (app/static/index.html)"]
        Mic["Mic (16kHz PCM) & Speaker (24kHz PCM)"]
        UI["3 Tabs: Engineer | Stakeholder | Live Data + Text Fallback"]
    end

    subgraph CloudRun["FastAPI on Cloud Run (app/)"]
        API["main.py (REST APIs + /ws/voice WebSocket)"]
        Live["live_voice.py (Gemini Live API Bridge + Barge-In + Tool Dispatch)"]
        Agents["4 Google ADK Agents (Evidence, Root-Cause, Remediation, Business Trust)"]
        Adapter["pipeline_adapter.py (Auto-Stubs -> Real Phase 1 Pipeline)"]
    end

    subgraph External["Real Connected Systems"]
        Gemini["Vertex AI Gemini Live API & Gemini Models"]
        GCP["BigQuery + GCS + Pub/Sub (Phase 1)"]
        Slack["Slack Bot API (Brief Me Card + Threads)"]
        GitHub["GitHub Issues API (Upstream Tickets)"]
    end

    Mic <--> API
    UI <--> API
    API <--> Live
    Live <--> Gemini
    Live <--> Agents
    API <--> Agents
    Agents --> Adapter
    Adapter --> GCP
    Agents --> Slack
    Agents --> GitHub
```

---

## 2. How the Live Voice Call Works (Step-by-Step)

Unlike slow `STT -> LLM -> TTS` chatbots (5–8s lag), **Gemini Live API works like a real phone call**:

1. **Async Triage Before Anyone Speaks (0s wait):**
   When a failure fires (`⚡ Inject Scenario #1` or Pub/Sub event), FastAPI immediately invokes **Agent 1 (Evidence Collector)** and **Agent 2 (Root-Cause & Knowledge)**. They pull real facts (`dq_results`, GCS schema diff, `knowledge/*.md` runbooks & past incidents) and save the pre-computed **Findings Report** to memory + `datasathi.incident_ledger`.
2. **Instant Briefing (<2s time-to-first-audio):**
   User taps `"Start Briefing"` (or `"Brief me"` from Slack). The browser opens a WebSocket (`/ws/voice/engineer` or `/ws/voice/stakeholder`) → `live_voice.py` opens a **Gemini Live API** session pre-seeded with the Findings Report, persona instructions (Hinglish or Bengali), and tool declarations. Gemini starts speaking the conclusion-first brief immediately.
3. **Native Barge-In (Interruptions + Street Noise):**
   The browser continuously streams ~100ms 16kHz PCM mic chunks. The millisecond the user interrupts (*"Ruko—cost kitna hai?"*), Gemini Live detects speech natively and emits an `interrupted` event → the browser immediately flushes its speaker playback queue so the bot stops talking mid-word.
4. **Mid-Call Tool Execution (Real Backend Actions):**
   When the user asks a data question or speaks approval, Gemini Live emits a `tool_call` event → `live_voice.py` runs the matching Python/ADK tool (BigQuery Dry-Run, Backfill, Trust Verdict, GitHub Issue, Slack post) → returns JSON to Gemini → pushes a live UI event to the browser's action feed → Gemini speaks the grounded answer back in Hinglish or Bengali!

---

## 3. Exact Folder Structure (`app/`)

```text
build/
├── Dockerfile                      # Single lightweight container for Cloud Run
├── requirements.txt                # fastapi, uvicorn, google-genai, google-adk, google-cloud-bigquery, ...
├── app/
│   ├── __init__.py
│   ├── config.py                   # Env vars (GCP_PROJECT_ID, USE_REAL_PIPELINE, SLACK_BOT_TOKEN, GITHUB_TOKEN, session caps)
│   ├── main.py                     # FastAPI app: serves index.html, REST endpoints, and /ws/voice/{persona}
│   ├── live_voice.py               # Bidirectional WebSocket bridge <-> Vertex AI Gemini Live API + tool router
│   ├── agents/
│   │   ├── __init__.py
│   │   └── datasathi_agents.py     # 4 Google ADK agents + 4-tier safety/guardrail policy + system prompts
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── pipeline_adapter.py     # Imports teammate's pipeline/ & scripts/ when USE_REAL_PIPELINE=true; clean stub otherwise
│   │   ├── bq_tools.py             # BigQuery mart_city_revenue, dq_results, incident_ledger, INFORMATION_SCHEMA, Dry-Run
│   │   ├── knowledge_tool.py       # Reads grounded markdown runbooks, metric catalog, past incidents (knowledge/*.md)
│   │   ├── slack_tool.py           # Slack Bot chat.postMessage ("Brief me" card + threaded replies) & chat.update
│   │   └── github_tool.py          # GitHub REST API: creates grounded upstream issue + resolution comment
│   └── static/
│       └── index.html              # Self-contained mobile-first 3-tab UI + WebAudio PCM streamer + text fallback
```

---

## 4. The 4 Google ADK Agents & Safety Guardrails

| Agent | Trigger | Tools Used | Core Output |
| :--- | :--- | :--- | :--- |
| **1. Evidence Collector Agent** | Async on failure event | `get_dq_results`, `get_bq_job_errors`, `get_schema_diff` | Deterministic evidence packet (zero LLM guessing) |
| **2. Root-Cause & Knowledge Agent** | Immediately after Agent 1 | `search_knowledge_docs` (`runbook_*.md`, `past_incidents.md`, `metric_catalog.md`) | Ranked root-cause hypotheses with confidence score, citations, past fixer (*Ananya Sen, Nov 14*), and *"what could not be checked"* |
| **3. Business Trust & Analytics Agent** | Stakeholder voice/text query | `check_trust_verdict`, `escalate_incident_severity`, `query_city_revenue` | Emits `TRUSTED / PARTIAL / BROKEN` first; auto-escalates `P2 -> P1` if broken; answers Kolkata breakdown only when trusted (or with explicit 38% caveat) |
| **4. Remediation & Guardrail Agent** | Engineer voice/text command | `estimate_backfill_cost` (BQ Dry-Run), `execute_scoped_backfill`, `create_github_issue`, `post_slack_update` | Enforces 4-tier risk policy: **mandatory spoken scope + Dry-Run cost read-back** before backfill; blocks Tier 4 destructive requests (`DROP`/`TRUNCATE`/`ALTER`); explicit human hand-off on low confidence |

---

## 5. REST & WebSocket Contract (`app/main.py`)

### REST Endpoints
* `GET /` — Serves `app/static/index.html` (supports `?tab=engineer&incident_id=...&kiosk=1` for Slack `"Brief me"` mobile deep-links).
* `POST /api/pipeline/inject-scenario1` — Calls `pipeline_adapter.inject_scenario1_failure()`, runs async Agents 1 & 2, creates `incident_ledger` row (`P2 / PARTIAL`), posts Slack `"Brief me"` card, returns full incident JSON.
* `POST /api/pipeline/reset` — Calls `pipeline_adapter.reset_to_clean()`, restores `TRUSTED` baseline.
* `GET /api/status` — Returns live incident state, latest `mart_city_revenue` rows, `dq_results`, 4-agent findings, audit log, and **Impact Scorecard** metrics.
* `POST /api/chat/{persona}` — **Text fallback** endpoint (invokes the exact same ADK agents & tools for judges on mic-blocked laptops).

### Voice WebSocket (`/ws/voice/{persona}`)
* `persona` = `engineer` (Hinglish/Hindi/English) or `stakeholder` (Bengali/Benglish/Hindi).
* **Browser → Server:**
  * Binary frames: 16kHz 16-bit mono PCM audio chunks from mic
  * JSON frames: `{"type": "text_input", "text": "..."}` (optional quick-prompt chips)
* **Server → Browser:**
  * Binary frames: 24kHz 16-bit mono PCM audio chunks from Gemini Live API
  * JSON frames:
    * `{"type": "interrupted"}` → browser immediately flushes speaker buffer (barge-in!)
    * `{"type": "transcript", "role": "user"|"agent", "text": "..."}`
    * `{"type": "tool_event", "tool": "...", "status": "running"|"done", "data": {...}}` → updates live Action Feed & Trust Verdict card in real time!
    * `{"type": "session_limit"}` → cleanly closes session at 4 minutes to protect \$100 credits.

---

## 6. Stub-to-Live Integration (`pipeline_adapter.py`)

So you are **never blocked** waiting for Phase 1:
* `USE_REAL_PIPELINE=false` *(Checkpoints 1 & 2)*: `pipeline_adapter.py` returns realistic Scenario #1 data matching the exact `pipeline_handoff_scenario1.md` schema (`Kolkata 100 -> 62 stores`, `store_id -> outlet_id`, `PARTIAL -> TRUSTED` on backfill) while **Slack, GitHub, Gemini Live API, and ADK agents all run 100% live**.
* `USE_REAL_PIPELINE=true` *(Checkpoint 3 — Sat Afternoon)*: Imports your teammate's real `scripts.seed_and_inject` and `pipeline.pipeline_runner` + queries real BigQuery tables in `datasathi.*`. Zero changes needed to the voice UI or agents!

---

## 7. Judge-Proof 1-URL Frontend (`app/static/index.html`)

* **Top Demo Control Bar** *(auto-hidden with `?kiosk=1` for mobile cab recording)*:
  * Live Status Pill (`🟢 TRUSTED` / `🟠 PARTIAL · P2` / `🔴 PARTIAL · P1 ESCALATED`)
  * `⚡ Inject Scenario #1` button (rate-limited) + `🔄 Reset to Clean` button
* **Tab 1 — On-Call Engineer (Hinglish Voice):**
  * Big `"Brief Me — Start Live Call"` mic button + live waveform + session timer
  * Live Transcript & Tool Action Feed (Dry-Run cost card, clickable GitHub Issue & Slack links)
  * 3 clickable quick-prompt chips + **text fallback box**
* **Tab 2 — Business Stakeholder (Bengali Voice):**
  * Big `"Ask DataSathi"` mic button + sample prompt (*"Kolkata r revenue eto kom keno?"*)
  * Prominent **Trust Verdict Banner** (`TRUSTED / PARTIAL / BROKEN`) + live `P2 -> P1` Escalation badge
  * Text fallback box
* **Tab 3 — Live Data, 4-Agent Trace & Impact Scorecard:**
  * Live `mart_city_revenue` table (visually proves 38% Kolkata drop & 100% recovery!)
  * Pre-computed 4-Agent Findings Report + 4-Tier Audit Log
  * **Impact Scorecard:** measured diagnosis latency (sec), broken-data answers prevented (`0`), languages active, est. compute cost per interaction (`~₹15–25`)

---

## 8. 3-Checkpoint Execution Order

- [ ] **Checkpoint 1 — Live Voice Working on Your Phone (~2 hrs, Fri Night / Sat AM):**
  * Enable Vertex AI, Cloud Run, Artifact Registry, Cloud Build APIs.
  * Build `config.py`, `main.py`, `live_voice.py`, `static/index.html` (mic/speaker PCM + barge-in).
  * Deploy to Cloud Run HTTPS → test Hinglish, Bengali, and mid-sentence barge-in on your phone!
- [ ] **Checkpoint 2 — 4 ADK Agents + Real Actions + Full 3-Tab UI (~2.5 hrs, Sat Morning/Midday):**
  * Build `datasathi_agents.py`, `pipeline_adapter.py` (stub mode), `knowledge_tool.py`, `slack_tool.py`, `github_tool.py`.
  * Verify full Scenario #1 end-to-end: `Inject` → Slack `"Brief me"` card → Bengali `PARTIAL` + `P2 -> P1` → Hinglish cab briefing + barge-in + Dry-Run read-back + spoken approval → GitHub Issue + Slack thread update → `TRUSTED`!
- [ ] **Checkpoint 3 — Plug Into Real Phase 1 BigQuery Pipeline (~1 hr, Sat Afternoon):**
  * Pull teammate's `sql/`, `scripts/`, `pipeline/`, `knowledge/`.
  * Set `USE_REAL_PIPELINE=true`, redeploy Cloud Run, and run Scenario #1 end-to-end against **real GCS, BigQuery, Pub/Sub, Slack, and GitHub**!
