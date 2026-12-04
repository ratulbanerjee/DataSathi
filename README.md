# 🎙️ DataSathi — Voice Junior SRE & Data Trust Copilot

> **Google Cloud × YourStory × Hack2skill — *Build with Gemini: Shape What's Next***  
> **Track 1:** *Voice-powered enterprise knowledge & decision agent*

![Cloud Run HTTPS](https://img.shields.io/badge/Deployment-Cloud%20Run%20HTTPS-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white)
![Gemini Live API](https://img.shields.io/badge/Vertex%20AI-Gemini%20Live%20API-8E75B2?style=for-the-badge&logo=google&logoColor=white)
![Google ADK](https://img.shields.io/badge/Multi--Agent-4%20Google%20ADK%20Agents-34A853?style=for-the-badge)
![Languages](https://img.shields.io/badge/Voice-Hinglish%20%7C%20Bengali%20%7C%20English-F97316?style=for-the-badge)

---

## 1. The Problem: Silent Partial Loads & 7 PM Commute Triage

In Indian retail data teams, pipeline failures rarely happen cleanly at a desk:
1. **For Business Leaders:** An upstream POS vendor silently renames `store_id` → `outlet_id` in `kolkata_east_orders.csv` (38 of 100 Kolkata stores). Valid feeds still load into BigQuery, so the Executive Revenue dashboard silently drops **~38%** (`₹26.75L → ~₹16.6L`) — causing regional heads to panic or make wrong business calls on **partial data**.
2. **For On-Call Data Engineers:** Pager alerts hit at 7:00 PM IST in a noisy cab. Clicking through BigQuery logs, GCS headers, runbooks, and past Slack threads on a phone screen takes 40+ minutes — while executives are already asking *"Why did Kolkata revenue crash?"*

**DataSathi solves both sides in one voice-native, trust-gated loop:**
* **Protects Business Stakeholders (Bengali / English):** Always checks BigQuery `dq_results` **before** quoting any KPI, issues an explicit **`PARTIAL` / `BROKEN` Trust Verdict**, and **auto-escalates `P2 → P1`** in BigQuery & Slack the moment leadership queries affected numbers.
* **Empowers On-Call Engineers (Hinglish / English):** Sends a Slack **`🎙️ Brief me (Voice)`** mobile deep-link → delivers a `<2s` conclusion-first Hinglish voice briefing via **Vertex AI Gemini Live API** → supports **mid-sentence barge-in** over cab/street noise → cites past incidents (*Ananya Sen, Nov 14*) → runs a **real BigQuery Dry-Run** and reads back exact MB & ₹ cost → executes a **voice-approved single-partition backfill**, files a **real GitHub Issue**, updates **Slack threads**, and restores **`TRUSTED`** data in seconds.

---

## 2. Try It Yourself in 90 Seconds (Judge Walkthrough)

Open the live Cloud Run URL provided in the hackathon submission *(works cold in any browser — with a microphone OR 100% mic-free via the clickable prompt chips and text box; append `/?kiosk=1` for clean mobile cab kiosk mode)*:

1. **Inject a Real Pipeline Failure:** Click **`⚡ Inject Scenario #1 Failure`** in the top bar.
   * *What happens live on GCP:* Uploads a real drifted `kolkata_east_orders.csv` (`store_id` → `outlet_id`) to **GCS**, reloads **BigQuery** (`raw_pos_orders`, `mart_city_revenue`, `dq_results`), publishes a **Pub/Sub** alert, runs **ADK Agents 1 & 2** to pre-compute the grounded Findings Report, writes to **`datasathi.incident_ledger`**, and posts a live **`🎙️ Brief me`** card to Slack.
   * Notice the top pill flips to **`🟠 PARTIAL · P2`** and Tab 3 shows **Kolkata dropping from `100/100` to `62/100` stores (~38% revenue drop)**.
2. **Test Business Trust Gating & `P2 → P1` Escalation (Tab 2 — Stakeholder):**
   * Switch to **📊 Stakeholder (Bengali)** → tap **`Ask DataSathi`** (or click **`🗣️ Kolkata r revenue eto kom keno?`**).
   * DataSathi checks `dq_results` first, warns in Bengali **not to act on the partial number**, increments **`Broken Answers Prevented`**, and **auto-escalates `P2 → P1`** (banner turns pulsing red **`🔴 PARTIAL · 🚨 P2 → P1 ESCALATED`**).
3. **Test Hinglish Voice SRE, Barge-In & Guardrails (Tab 1 — Engineer):**
   * Switch to **🛠️ Engineer (Hinglish)** → tap **`🎙️ Brief Me — Start Hinglish Voice Call`** *(interrupt DataSathi mid-sentence anytime!)* or use the chips:
     * Click **`💰 Past fixer & Dry-Run cost`** → cites **Ananya Sen (Nov 14, 2026)** from `knowledge/past_incidents.md` and runs a **real BigQuery Dry-Run**, reading back exact partition scope, MB scanned, and ₹ cost.
     * Click **`🚫 Test Tier 4 Block (DROP)`** → watch Python code hard-block `DROP TABLE` and log a `Tier 4 Destructive · BLOCKED` audit record.
     * Click **`✅ Approve Backfill + GitHub`** (or speak *"Proceed"*) → executes a real idempotent single-partition backfill (`column_aliases={"outlet_id": "store_id"}`), files a real **GitHub Issue** + recovery comment, updates **Slack** to `🟢 RESOLVED`, and restores **Kolkata to `100/100` stores (`TRUSTED`)**.
4. **Verify Recovery & Impact Scorecard (Tab 2 & Tab 3):**
   * Ask Tab 2 **`✅ Ekhon ki data trusted? Breakdown bolo`** → returns the verified **100/100 Kolkata breakdown (~₹26.75L)** directly from BigQuery.
   * Open **⚡ Live Data & Trace** to inspect live `mart_city_revenue`, `dq_results`, the **4-Agent ADK Execution Trace with citations**, the **4-Tier Safety Audit Log**, and the **Impact Scorecard**.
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
        ADK["app/agents/datasathi_agents.py - 4 Google ADK LlmAgents (Runner)"]
        TOOLS["app/tools/bq_tools.py - Shared Verified Tools + Code-Enforced 4-Tier Guardrails"]
        PIPE["pipeline/pipeline_runner.py + scripts/seed_and_inject.py"]
    end

    subgraph GCP["Live Google Cloud Services"]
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
    LIVE <-->|"Native Audio + Barge-In + Tool Calls"| GLIVE
    ADK <-->|"Async Triage & Text Fallback"| GTEXT
    LIVE --> TOOLS
    ADK --> TOOLS
    TOOLS --> PIPE
    PIPE --> GCS
    PIPE --> BQ
    PIPE --> PS
    TOOLS --> SLACK
    TOOLS --> GH
    SM -.->|"Mounted Secrets"| CloudRun
```

### Why This Architecture Wins on Latency, Trust & Cost
* **True Native Speech-to-Speech (`<2s` Time-to-First-Audio):** Streams 16kHz Int16 PCM directly from a custom `AudioWorklet` to **Vertex AI Gemini Live API** and plays 24kHz PCM gaplessly — flushing active audio buffers in `<50ms` on Gemini's native `interrupted` event for crisp mid-sentence barge-in.
* **Zero-Wait Async Pre-Computation:** Agents 1 & 2 diagnose the failure and persist the Findings Report to `datasathi.incident_ledger` *before* the engineer taps `"Brief me"`, so the voice call starts conclusion-first immediately.
* **Real GCP Data — Zero Streaming-Buffer Lockouts:** All BigQuery loads use Load Jobs + SQL DML (`DELETE` + `INSERT` scoped to a single `order_date` partition), making Scenario #1 failure injection and alias backfill **100% idempotent in ~4 seconds on camera**.
* **Production Security & Credit Protection:** Slack and GitHub tokens are stored in **Google Cloud Secret Manager** (never baked into containers or Git), voice calls enforce a **4-minute hard cap** + concurrency cap, demo actions are rate-limited, and Cloud Run scales cleanly to zero (`--min-instances 0 --max-instances 3`).

---

## 4. The 4 Google ADK Agents & Code-Enforced 4-Tier Safety Policy

### Multi-Agent Responsibilities (`google-adk` + Shared Verified Tool Layer)

| # | Agent | Trigger | Grounded Tools | Output |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Evidence Collector Agent** | Auto-triggered on failure event | `get_dq_results`, `get_schema_diff`, `get_bq_job_errors` (`INFORMATION_SCHEMA.JOBS`) | Deterministic evidence packet (zero LLM guessing) |
| **2** | **Root-Cause & Knowledge Agent** | Immediately after Agent 1 | `lookup_knowledge_base` (`knowledge/*.md`: runbooks, metric catalog, past incidents) | Confidence-scored Findings Report citing runbooks, past fixer (**Ananya Sen, Nov 14**), and *"what could not be checked"* |
| **3** | **Business Trust & Analytics Agent** | Stakeholder Bengali/English voice & text | `check_trust_verdict`, `escalate_incident_severity`, `query_city_revenue` | Mandatory Trust Verdict (`TRUSTED` / `PARTIAL` / `BROKEN`) first; auto-escalates `P2 → P1`; quotes verified breakdown only when trusted |
| **4** | **Remediation & Guardrail Agent** | Engineer Hinglish/English voice & text | `estimate_backfill_cost` (real BQ Dry-Run), `execute_scoped_backfill`, `open_upstream_github_issue`, `send_slack_status_update`, `reject_destructive_action` | Reads back exact Dry-Run scope & ₹ cost, executes approved single-partition alias backfill, files GitHub Issue + Slack recovery proof, blocks destructive ops |

### 4-Tier Safety & HITL Guardrails (Enforced in Python Code)

| Risk Tier | Permitted Actions | Enforcement Mechanism (`app/tools/bq_tools.py`) |
| :--- | :--- | :--- |
| **Tier 1 · Read** | DQ checks, schema diff, `INFORMATION_SCHEMA`, knowledge search, BigQuery Dry-Run | Auto-executed & audit-logged |
| **Tier 2 · Notify** | `P2 → P1` escalation, Slack `"Brief me"` & threads, GitHub Issue & recovery comment | Auto-executed, deduplicated, & audit-logged |
| **Tier 3 · Change** | Single-partition idempotent backfill (`column_aliases={"outlet_id": "store_id"}`) | **Code-enforced gate:** Python refuses execution unless `estimate_backfill_cost()` ran first (`dry_run_completed == True`) **and** `explicit_user_approval == True` |
| **Tier 4 · Destructive** | `DROP`, `TRUNCATE`, `ALTER`, full-table deletes | **Hard-blocked in Python** (`reject_destructive_action` + regex check) & handed off to human Senior SRE |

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
│   │   └── datasathi_agents.py         # 4 Google ADK LlmAgents + BuiltInPlanner(MINIMAL) + ADK Runner
│   ├── tools/
│   │   ├── bq_tools.py                 # 11 verified tools + code-enforced 4-tier guardrails
│   │   ├── pipeline_adapter.py         # Seamless stub <-> real Phase 1 pipeline adapter
│   │   ├── knowledge_tool.py           # Grounded markdown knowledge retriever
│   │   ├── slack_tool.py               # Slack Block Kit "Brief me" card + threaded updates
│   │   └── github_tool.py              # GitHub Issues REST API + recovery comment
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
  --update-env-vars="GCP_PROJECT_ID=<YOUR_GCP_PROJECT_ID>,USE_REAL_PIPELINE=true,SLACK_CHANNEL_ID=<CHANNEL_ID>,GITHUB_REPO=<OWNER/REPO>"
```

---

*Built with Google Cloud (Vertex AI Gemini Live API, Gemini 3 Flash, Google ADK, BigQuery, Cloud Storage, Pub/Sub, Cloud Run, Secret Manager).*
