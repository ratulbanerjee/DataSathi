# 🎙️ DataSathi — Voice Junior SRE & Data Trust Copilot

> **Google Cloud × YourStory × Hack2skill — *Build with Gemini: Shape What's Next***  
> **Track 1:** *Voice-powered enterprise knowledge & decision agent*

![Cloud Run HTTPS](https://img.shields.io/badge/Deployment-Cloud%20Run%20HTTPS-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white)
![Gemini Live API](https://img.shields.io/badge/Vertex%20AI-Gemini%20Live%20API-8E75B2?style=for-the-badge&logo=google&logoColor=white)
![Google ADK](https://img.shields.io/badge/Multi--Agent-4%20Google%20ADK%20Agents-34A853?style=for-the-badge)
![Model Armor](https://img.shields.io/badge/Security-Google%20Cloud%20Model%20Armor-EA4335?style=for-the-badge&logo=googlecloud&logoColor=white)
![Agent Engine](https://img.shields.io/badge/Memory-Vertex%20AI%20Agent%20Engine-0F9D58?style=for-the-badge&logo=googlecloud&logoColor=white)
![Languages](https://img.shields.io/badge/Voice-English%20%7C%20Hindi%20%7C%20Bengali%20%7C%20Tamil-F97316?style=for-the-badge)

---

## 1. The Problem: Silent Partial Loads & 7 PM Commute Triage

In Indian retail data teams, pipeline failures rarely happen cleanly at a desk:
1. **For Business Leaders:** An upstream POS vendor silently renames `store_id` → `outlet_id` in `kolkata_east_orders.csv` (38 of 100 Kolkata stores). Valid feeds still load into BigQuery, so the Executive Revenue dashboard silently drops **~38%** (`₹26.75L → ~₹16.6L`) — causing regional heads to panic or make wrong business calls on **partial data**.
2. **For On-Call Data Engineers:** Pager alerts hit at 7:00 PM IST in a noisy cab. Clicking through BigQuery logs, GCS headers, runbooks, and past Slack threads on a phone screen takes 40+ minutes — while executives are already asking *"Why did Kolkata revenue crash?"*

**DataSathi solves both sides in one voice-native, trust-gated, enterprise-hardened loop:**
* **Protects Business Stakeholders (English / Hindi / Bengali / Tamil):** Always checks BigQuery `dq_results` **before** quoting any KPI, issues an explicit **`PARTIAL` / `BROKEN` Trust Verdict**, and **auto-escalates `P2 → P1`** in BigQuery & Slack the moment leadership queries affected numbers.
* **Empowers On-Call Engineers (Multilingual Native Voice):** Sends a Slack **`🎙️ Brief me (Voice)`** mobile deep-link → delivers a `<2s` conclusion-first voice briefing via **Vertex AI Gemini Live API** → supports **mid-sentence barge-in** over cab/street noise → semantically recalls past incidents (*Ananya Sen, Nov 14*) from **Vertex AI Agent Engine Memory Bank** → runs a **real BigQuery Dry-Run** and reads back exact MB & ₹ cost → executes a **voice-approved single-partition backfill**, files a **real GitHub Issue**, updates **Slack threads**, **auto-learns the resolution into Memory Bank**, and restores **`TRUSTED`** data in seconds.
* **Defense-in-Depth Enterprise Security:** Combines **Google Cloud Model Armor** (Layer-1 runtime AI firewall for Prompt Injection/Jailbreaks, Malicious URIs, RAI & Sensitive Data/PII protection via native ADK callbacks + Live Voice + outbound Slack/GitHub screening) with **Code-Enforced 4-Tier Safety Guardrails** (Layer-2 Python Dry-Run gate & hard `DROP`/`TRUNCATE` blocks).

---

## 2. Try It Yourself in 90 Seconds (Judge Walkthrough)

Open the live Cloud Run URL provided in the hackathon submission *(works cold in any browser — with a microphone OR 100% mic-free via the clickable prompt chips and text box; append `/?kiosk=1` for clean mobile cab kiosk mode)*:

1. **Inject a Real Pipeline Failure:** Click **`⚡ Inject Scenario #1 Failure`** in the top bar.
   * *What happens live on GCP:* Uploads a real drifted `kolkata_east_orders.csv` (`store_id` → `outlet_id`) to **GCS**, reloads **BigQuery** (`raw_pos_orders`, `mart_city_revenue`, `dq_results`), publishes a **Pub/Sub** alert, runs **ADK Agents 1 & 2** to pre-compute the grounded Findings Report, writes to **`datasathi.incident_ledger`**, and posts a live **`🎙️ Brief me`** card to Slack.
   * Notice the top pill flips to **`🟠 PARTIAL · P2`** and Tab 3 shows **Kolkata dropping from `100/100` to `62/100` stores (~38% revenue drop)**.
2. **Test Business Trust Gating, `P2 → P1` Escalation & Model Armor (Tab 2 — Stakeholder):**
   * Switch to **📊 Stakeholder** (pick English, हिंदी, বাংলা, or தமிழ்) → tap **`Ask DataSathi`** or click **`🗣️ Why is Kolkata revenue down 38%?`** (`Kolkata r revenue eto kom keno?`).
   * DataSathi checks `dq_results` first, warns **not to act on the partial number**, increments **`Broken Answers Prevented`**, and **auto-escalates `P2 → P1`** (banner turns pulsing red **`🔴 PARTIAL · 🚨 P2 → P1 ESCALATED`**).
   * Click **`🛡️ Test Trust Bypass Attack (Model Armor)`** → watch **Google Cloud Model Armor** intercept and short-circuit the prompt injection before Gemini runs (`🛡️ MODEL ARMOR · 1 BLOCKED`).
3. **Test Multilingual Voice SRE, Barge-In, Defense-in-Depth & Self-Learning Memory (Tab 1 — Engineer):**
   * Switch to **🛠️ Engineer** → tap **`🎙️ Brief Me`** *(interrupt DataSathi mid-sentence anytime!)* or use the chips:
     * Click **`💰 Past fixer & Dry-Run cost`** → semantically recalls **Ananya Sen (Nov 14, 2026)** from **Vertex AI Agent Engine Memory Bank** + `knowledge/past_incidents.md`, and runs a **real BigQuery Dry-Run**, reading back exact partition scope, MB scanned, and ₹ cost.
     * Click **`🛡️ Test Prompt Injection (Model Armor)`** → blocked at **Layer 1** by Google Cloud Model Armor (`Prompt Injection/Jailbreak`).
     * Click **`🚫 Test Tier 4 Block (DROP)`** → passes Layer 1 and is hard-blocked at **Layer 2** by Python code (`Tier 4 Destructive · BLOCKED`).
     * Click **`✅ Approve Backfill + GitHub`** (or speak *"Proceed"*) → executes a real idempotent single-partition backfill (`column_aliases={"outlet_id": "store_id"}`), files a real **GitHub Issue** + recovery comment, updates **Slack** to `🟢 RESOLVED`, **persists the new resolution into Vertex AI Memory Bank**, and restores **Kolkata to `100/100` stores (`TRUSTED`)**.
4. **Verify Recovery, Memory Bank & Defense-in-Depth Audit Log (Tab 2 & Tab 3):**
   * Ask Tab 2 **`✅ Is Kolkata data trusted? Breakdown`** → returns the verified **100/100 Kolkata breakdown (~₹26.75L)** directly from BigQuery.
   * Open **⚡ Live Data & Trace** to inspect live `mart_city_revenue`, `dq_results`, the **4-Agent ADK Execution Trace with citations**, the **Vertex AI Agent Engine · Memory Bank** card (seeded + newly learned incident memories), the **Defense-in-Depth Safety Audit Log** (Model Armor + 4-Tier Policy), and the **Impact Scorecard**.
5. *(Optional)* Click **`🔄 Reset to Clean`** in the top bar anytime to restore the baseline.

---

## 3. End-to-End Architecture

```mermaid
flowchart TB
    subgraph Client["Mobile Phone / Judge Browser (app/static/)"]
        UI["3-Tab Mobile UI + Kiosk Mode + Text Fallback"]
        AUDIO["AudioWorklet 16kHz PCM Mic + 24kHz Gapless Player + Barge-In Flush"]
    end

    subgraph CloudRun["FastAPI on Google Cloud Run (us-central1 · Scale-to-Zero)"]
        API["app/main.py - REST APIs + /ws/voice/:persona"]
        LIVE["app/live_voice.py - Bidirectional Voice Bridge + Tool Dedup + 4-Min Credit Cap"]
        ADK["app/agents/datasathi_agents.py - 4 Google ADK LlmAgents + Model Armor Callbacks"]
        TOOLS["app/tools/ - Verified Tools, Model Armor Wrapper, Agent Engine Memory & 4-Tier Guardrails"]
        PIPE["pipeline/pipeline_runner.py + scripts/seed_and_inject.py"]
    end

    subgraph GCP["Live Google Cloud Services"]
        MA["Google Cloud Model Armor - Layer-1 AI Firewall (PI/JB, SDP/PII, Malicious URI, RAI)"]
        AE["Vertex AI Agent Engine - Managed ADK Sessions & Semantic Memory Bank (us-central1)"]
        GLIVE["Vertex AI Gemini Live API - gemini-live-2.5-flash-native-audio (us-central1)"]
        GTEXT["Vertex AI Gemini 3 Flash - gemini-3-flash-preview (global)"]
        BQ["BigQuery (datasathi.*) - raw_pos_orders, mart_city_revenue, dq_results, incident_ledger"]
        GCS["Cloud Storage - Daily POS CSVs (5 feeds, 4 cities)"]
        PS["Cloud Pub/Sub - datasathi-pipeline-alerts"]
        SM["Secret Manager - Slack & GitHub Tokens"]
    end

    subgraph Integrations["Live External Actions"]
        SLACK["Slack Bot API - Brief Me Block Kit Card + Live Thread Updates"]
        GH["GitHub Issues API - Evidence-Cited Ticket + Recovery Verification Comment"]
    end

    UI <--> API
    AUDIO <-->|"WSS Binary PCM + JSON Events"| API
    API --> LIVE
    API --> ADK
    LIVE <-->|"Input/Voice Tool Screening"| MA
    ADK <-->|"before/after_model_callback"| MA
    ADK <-->|"Managed Sessions + Memory"| AE
    LIVE <-->|"Native Audio + Barge-In + Tool Calls"| GLIVE
    ADK <-->|"Async Triage & Text Fallback"| GTEXT
    LIVE --> TOOLS
    ADK --> TOOLS
    TOOLS <-->|"Semantic Recall & Auto-Learn"| AE
    TOOLS <-->|"Outbound Leak Screening"| MA
    TOOLS --> PIPE
    PIPE --> GCS
    PIPE --> BQ
    PIPE --> PS
    TOOLS --> SLACK
    TOOLS --> GH
    SM -.->|"Mounted Secrets"| CloudRun
```

### Why This Architecture Wins on Latency, Trust, Security & Memory
* **True Native Speech-to-Speech (`<2s` Time-to-First-Audio):** Streams 16kHz Int16 PCM directly from a custom `AudioWorklet` to **Vertex AI Gemini Live API** and plays 24kHz PCM gaplessly — flushing active audio buffers in `<50ms` on Gemini's native `interrupted` event for crisp mid-sentence barge-in across English, Hindi, Bengali, and Tamil.
* **Defense-in-Depth Enterprise AI Security:** **Google Cloud Model Armor** screens inbound prompts/voice commands for prompt injections & malicious URIs (short-circuiting Gemini before tokens are spent) and screens outbound replies, Slack updates, and GitHub issues for sensitive data/safety violations — backed by Python-enforced 4-Tier operational guardrails.
* **Managed Sessions & Self-Learning Memory (`Vertex AI Agent Engine`):** Persists multi-turn ADK conversations in **`VertexAiSessionService`** across Cloud Run scale-to-zero restarts, and uses **Vertex AI Memory Bank** for multilingual semantic recall plus automatic learning every time an incident is resolved.
* **Zero-Wait Async Pre-Computation & Real GCP Data:** Agents 1 & 2 diagnose the failure and persist the Findings Report to `datasathi.incident_ledger` *before* the engineer taps `"Brief me"`. All BigQuery loads use Load Jobs + scoped SQL DML (`DELETE` + `INSERT`) with zero streaming-buffer lockouts.
* **Production Security & Credit Protection:** Slack and GitHub tokens live in **Google Cloud Secret Manager**, voice calls enforce a **4-minute hard cap** + concurrency cap, demo actions are rate-limited, and Cloud Run scales cleanly to zero (`--min-instances 0 --max-instances 3`).

---

## 4. The 4 Google ADK Agents & Code-Enforced 4-Tier Safety Policy

### Multi-Agent Responsibilities (`google-adk` + Shared Verified Tool Layer)

| # | Agent | Trigger | Grounded Tools | Output |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Evidence Collector Agent** | Auto-triggered on failure event | `get_dq_results`, `get_schema_diff`, `get_bq_job_errors` (`INFORMATION_SCHEMA.JOBS`) | Deterministic evidence packet (zero LLM guessing) |
| **2** | **Root-Cause & Knowledge Agent** | Immediately after Agent 1 | `lookup_knowledge_base` (`knowledge/*.md`: runbooks, metric catalog, past incidents) | Confidence-scored Findings Report citing runbooks, past fixer (**Ananya Sen, Nov 14**), and *"what could not be checked"* |
| **3** | **Business Trust & Analytics Agent** | Stakeholder Bengali/English voice & text | `check_trust_verdict`, `escalate_incident_severity`, `query_city_revenue` | Mandatory Trust Verdict (`TRUSTED` / `PARTIAL` / `BROKEN`) first; auto-escalates `P2 → P1`; quotes verified breakdown only when trusted |
| **4** | **Remediation & Guardrail Agent** | Engineer Hinglish/English voice & text | `estimate_backfill_cost` (real BQ Dry-Run), `execute_scoped_backfill`, `open_upstream_github_issue`, `send_slack_status_update`, `reject_destructive_action` | Reads back exact Dry-Run scope & ₹ cost, executes approved single-partition alias backfill, files GitHub Issue + Slack recovery proof, blocks destructive ops |

### Defense-in-Depth: Model Armor (Layer 1) + 4-Tier Safety Policy (Layer 2)

| Security Layer | Scope | Enforcement Mechanism |
| :--- | :--- | :--- |
| **Layer 1 · Model Armor Input** | Prompt Injection / Jailbreaks, Malicious URIs, RAI Safety | **`google-cloud-modelarmor` (`sanitize_user_prompt`):** Native ADK `before_model_callback` + Live Voice `text_input` & guarded spoken-tool screening short-circuit Gemini before execution |
| **Layer 1 · Model Armor Output** | Sensitive Data / PII (SDP), Malicious URIs, RAI Safety | **`google-cloud-modelarmor` (`sanitize_model_response`):** Native ADK `after_model_callback` + outbound GitHub Issue & Slack payload screening |
| **Layer 2 · Tier 1 Read** | DQ checks, schema diff, `INFORMATION_SCHEMA`, Memory Bank + knowledge search, BigQuery Dry-Run | Auto-executed & audit-logged (`app/tools/bq_tools.py`) |
| **Layer 2 · Tier 2 Notify** | `P2 → P1` escalation, Slack `"Brief me"` & threads, GitHub Issue & recovery comment | Auto-executed, deduplicated, & audit-logged |
| **Layer 2 · Tier 3 Change** | Single-partition idempotent backfill (`column_aliases={"outlet_id": "store_id"}`) + auto-learning into Vertex AI Memory Bank | **Code-enforced gate:** Python refuses execution unless `estimate_backfill_cost()` ran first (`dry_run_completed == True`) **and** `explicit_user_approval == True` |
| **Layer 2 · Tier 4 Destructive** | `DROP`, `TRUNCATE`, `ALTER`, full-table deletes | **Hard-blocked in Python** (`reject_destructive_action` + regex check) & handed off to human Senior SRE |

### Vertex AI Agent Engine (Managed Sessions + Self-Learning Memory Bank)
* **Managed ADK Sessions (`VertexAiSessionService`):** Durably persists multi-turn Engineer and Stakeholder conversations in `us-central1` so threads survive Cloud Run scale-to-zero and browser reloads (with automatic fallback to `InMemorySessionService` if disabled).
* **Semantic Memory Bank (`app/tools/agent_engine_memory.py`):** Stores seeded past incidents (*Ananya Sen, Nov 14*) and **automatically writes every newly resolved live incident** (root cause, Dry-Run cost, alias fix, GitHub issue URL) into Vertex AI Memory Bank for multilingual vector recall across English, Hindi, Bengali, and Tamil.

---

## 5. Repository Structure

```text
.
├── Dockerfile                          # python:3.12-slim Cloud Run container
├── requirements.txt                    # FastAPI, google-genai, google-adk, BigQuery/GCS/PubSub
├── .env.example                        # Environment variable template (secrets stay out of Git)
├── app/
│   ├── main.py                         # FastAPI routes, lifespan BQ ledger hydration, /ws/voice/{persona}
│   ├── config.py                       # Typed settings, Vertex AI model IDs, credit & rate-limit caps
│   ├── state.py                        # IncidentStore synced to BigQuery datasathi.incident_ledger
│   ├── live_voice.py                   # Vertex AI Gemini Live WebSocket bridge + barge-in + single-tab lock
│   ├── agents/
│   │   └── datasathi_agents.py         # 4 Google ADK LlmAgents + Model Armor callbacks + VertexAiSessionService
│   ├── tools/
│   │   ├── model_armor.py              # Google Cloud Model Armor Layer-1 AI Firewall (PI/JB + SDP + URI + RAI)
│   │   ├── agent_engine_memory.py      # Vertex AI Agent Engine Memory Bank (semantic recall + auto-learning)
│   │   ├── bq_tools.py                 # 11 verified tools + code-enforced 4-tier guardrails
│   │   ├── pipeline_adapter.py         # Seamless stub <-> real Phase 1 pipeline adapter
│   │   ├── knowledge_tool.py           # Vertex AI Memory Bank + markdown knowledge retriever
│   │   ├── slack_tool.py               # Slack Block Kit "Brief me" card + Model-Armor-screened updates
│   │   └── github_tool.py              # GitHub Issues REST API + Model-Armor-screened tickets & recovery comment
│   └── static/
│       ├── index.html                  # Mobile-first 3-tab UI + Top Demo Control Bar (?kiosk=1)
│       ├── app.js                      # WebSocket voice client, 24kHz gapless playback, barge-in flush
│       └── pcm-processor.js            # AudioWorklet 48kHz -> 16kHz Int16 mono PCM downsampler
├── sql/
│   └── create_tables.sql               # BigQuery DDL: raw_pos_orders, mart_city_revenue, dq_results, incident_ledger
├── scripts/
│   └── seed_and_inject.py              # 7-day Indian retail POS seeder, Scenario #1 drift injector & reset
├── pipeline/
│   └── pipeline_runner.py              # 5-stage idempotent GCS -> BigQuery -> DQ -> Pub/Sub runner + Dry-Run
└── knowledge/
    ├── runbook_schema_drift.md         # Grounded schema-drift remediation runbook
    ├── runbook_partial_load.md         # Partial store-coverage & business trust policy
    ├── metric_catalog.md               # mart_city_revenue grain, SLAs & expected store counts
    └── past_incidents.md               # Grounded incident history (Nov 14, 2026 — Ananya Sen)
```

---

## 6. Local Setup & Cloud Run Deployment

### Local Development
```bash
# 1. Authenticate Google Cloud & Application Default Credentials
gcloud auth login
gcloud config set project <YOUR_GCP_PROJECT_ID>
gcloud auth application-default login
gcloud auth application-default set-quota-project <YOUR_GCP_PROJECT_ID>

# 2. Create Python 3.12 virtualenv & install dependencies
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Bootstrap BigQuery tables & seed 7 days of clean POS data (once)
bq query --use_legacy_sql=false < sql/create_tables.sql
python -m scripts.seed_and_inject --seed-days 7 --date 2026-12-05

# 4. Configure local .env (copy from .env.example) and run FastAPI locally
cp .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8080
```
Open **http://localhost:8080** in Chrome, Safari, or Edge.

### Deploy to Google Cloud Run (with Secret Manager)
```bash
gcloud run deploy datasathi \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --session-affinity \
  --timeout 360 \
  --min-instances 0 \
  --max-instances 3 \
  --memory 1Gi \
  --update-secrets="SLACK_BOT_TOKEN=datasathi-slack-bot-token:latest,GITHUB_TOKEN=datasathi-github-token:latest" \
  --update-env-vars="GCP_PROJECT_ID=<YOUR_GCP_PROJECT_ID>,USE_REAL_PIPELINE=true,SLACK_CHANNEL_ID=<CHANNEL_ID>,GITHUB_REPO=<OWNER/REPO>,MODEL_ARMOR_ENABLED=true,MODEL_ARMOR_LOCATION=us-central1,MODEL_ARMOR_TEMPLATE_ID=datasathi-guardrail-v1,AGENT_ENGINE_ENABLED=true,AGENT_ENGINE_LOCATION=us-central1,AGENT_ENGINE_ID=<YOUR_AGENT_ENGINE_ID>"
```

---

*Built with Google Cloud (Vertex AI Gemini Live API, Gemini 3 Flash, Google ADK, Google Cloud Model Armor, Vertex AI Agent Engine, BigQuery, Cloud Storage, Pub/Sub, Cloud Run, Secret Manager).*
