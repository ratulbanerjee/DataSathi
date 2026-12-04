# DataSathi — 48-Hour Development Handoff Context

*Use this file to bootstrap a fresh development thread with full project context and zero stale history.*

---

## 1. Mission, Deadline & Constraints
* **Project:** **DataSathi** – Voice Junior SRE for Data Teams (Google Cloud / YourStory / Hack2skill — *Build with Gemini: Shape What's Next*, **Track 1: Voice-powered enterprise knowledge & decision agent**).
* **Hard Deadline:** **Sunday, Dec 6, 2026** (~48-hour sprint starting Fri Dec 4 evening).
* **Budget:** **\$100 Google Cloud credits** (protect carefully; scale-to-zero serverless first).
* **Team:** Ratul (Data Engineer, owns full Voice + ADK Agents + Cloud Run app + Demo) + 1 teammate (DE, limited/uncertain bandwidth — may assist with runbooks/SQL/DAG wrapper; **critical path must NOT block on teammate**).
* **Deliverables Required:**
  1. **Working Prototype Link:** Single public **Cloud Run HTTPS URL** that any judge can test cold (1-click failure injection + voice + text fallback) AND works on mobile via Slack `"Brief me"` link.
  2. **2-Minute Demo Video:** Shows the live **Broken → P1 Escalation → Hinglish Cab Triage (street noise + barge-in + Dry-Run read-back) → Real Backfill → Trusted Bengali Answer → Live Impact Scorecard** loop.

## 2. Reference Files Already on Disk
* **Scenario #1 Pipeline & Data Contract:** `pipeline_handoff_scenario1.md`
* **Build Directory:** repository root (`.`)

---

## 3. Core Scenario #1 (Must Be 100% Bulletproof End-to-End)
Daily retail POS CSVs drop in GCS for 4 Indian cities (**Mumbai, Delhi, Bengaluru, Kolkata**). Kolkata's 100 stores are split across `kolkata_west_orders.csv` (62 stores, clean) and `kolkata_east_orders.csv` (38 stores).
1. **Real Failure Injection:** Dropping a drifted `kolkata_east_orders.csv` (`store_id` renamed to `outlet_id`) causes schema validation to fail on East Kolkata while valid cities still load into BigQuery → **Kolkata revenue literally drops ~38%** in `datasathi.mart_city_revenue`, `datasathi.dq_results` records `FAIL` + `PARTIAL`, Pub/Sub fires an alert, Slack receives a `"Brief me"` alert card, and DataSathi pre-computes the findings report asynchronously.
2. **Bengali Stakeholder Flow (Broken/Partial Protection + Priority Escalation):** Regional head asks *"Kolkata r revenue eto kom keno?"* → DataSathi checks `dq_results` FIRST → issues **PARTIAL / BROKEN Trust Verdict** (*"38% Kolkata stores missing due to an active pipeline failure—don't act on this number yet"*) and **auto-escalates incident severity `P2 → P1`** in `datasathi.incident_ledger` + Slack.
3. **Hinglish On-Call Engineer Flow (Noisy Cab + Barge-In + HITL):** Engineer taps `"Brief me"` in Slack → Gemini Live API starts a <2s Hinglish briefing citing the schema drift AND the P1 business escalation → engineer **interrupts mid-sentence (barge-in)** to ask who changed it / cost → agent runs a **real BigQuery Dry-Run** and reads back exact scope + scan cost → on spoken approval, executes the scoped backfill (`column_aliases: {"outlet_id": "store_id"}`), files a **real GitHub Issue**, and posts updates to Slack.
4. **Real Recovery & Trusted Answer:** Backfill reloads that single date partition idempotently → all 100 Kolkata stores load → DQ checks turn `PASS` → Trust Verdict flips to **`TRUSTED`** → stakeholder asks again (or gets updated) and receives the verified Kolkata breakdown from BigQuery.

---

## 4. 48-Hour Architecture Decisions (High Reliability, Zero Provisioning Bloat)

| Component | 48-Hour Implementation |
| :--- | :--- |
| **Data Pipeline** | **Real Python pipeline (`pipeline_runner.py`) invoked by FastAPI/Cloud Run** over real **GCS → BigQuery (`raw_pos_orders`, `mart_city_revenue`, `dq_results`, `incident_ledger`) → Pub/Sub**. Runs in ~4 seconds on camera. *(Skip spinning up Cloud Composer to save hours & credits; Airflow DAG file is optional bonus only.)* |
| **Voice Layer** | **Gemini Live API** (native bidirectional audio streaming, Hindi/Bengali/English + Hinglish/Benglish code-switching, native barge-in, street-noise handling) proxied via WebSocket from a mobile-first HTML/JS UI on **Cloud Run HTTPS**. |
| **Multi-Agent Backend** | Single **FastAPI Cloud Run** service running **4 real `google-adk` agents**: (1) `Evidence Collector`, (2) `Root-Cause & Knowledge`, (3) `Remediation & Guardrail`, (4) `Business Trust & Analytics`. Uses BigQuery `incident_ledger` for shared incident state/memory + grounded English markdown runbooks/catalog/past incidents in GCS (add Vertex AI Search / Model Armor on Sun AM only if smooth). |
| **Backend Actions (All Real)** | • **BigQuery:** Real `INFORMATION_SCHEMA.JOBS`, real **Dry-Run** bytes/cost check, real partition backfill & SQL DQ verification.<br>• **Slack:** Bot Token (`chat.postMessage` + `chat.update`) for `"Brief me"` Block Kit URL button + threaded log snippets & status updates.<br>• **GitHub Issues API:** Real issue creation with evidence citations & status comment on recovery. |
| **HITL & Guardrails** | 4-tier policy (`Read` auto, `Notify` auto+logged, `Change` requires spoken scope + BigQuery dry-run cost read-back, `Destructive` blocked in code + handed to human). Explicit hand-offs for low confidence, SLA timeout, and out-of-catalog questions. |

---

## 5. Judge-Proof 1-URL Web App Design (`https://datasathi-....run.app`)
* **Top Demo Control Bar** *(hidden via `?kiosk=1` for phone cab demo)*: Live status badge (`TRUSTED` / `PARTIAL P2` / `P1 ESCALATED`) + `⚡ Inject Scenario #1 Failure` button + `🔄 Reset to Clean State` button.
* **Tab 1 — On-Call Engineer (Hinglish Voice):** Live Call button (Gemini Live API) + real-time transcript/tool-call feed (dry-run cost, clickable GitHub/Slack links) + sample prompt chips + **text fallback input** (for mic-blocked judge laptops).
* **Tab 2 — Business Stakeholder (Bengali Voice):** Live Call button + prominent **Trust Verdict Card** (`TRUSTED / PARTIAL / BROKEN`) + live `P2 → P1` escalation indicator + sample Bengali/English prompts + text fallback.
* **Tab 3 — Live Data, 4-Agent Trace & Impact Scorecard:** Live BigQuery `mart_city_revenue` + `dq_results`, 4-agent evidence/audit trail, and real measured impact metrics from `incident_ledger` (diagnosis seconds, broken-data answers prevented, languages, est. compute cost/interaction).
* **Credit Safeguards:** 3–5 min cap per Gemini Live session + rate limit on `Inject Failure` / `Backfill` endpoints.

---

## 6. 48-Hour Sprint Plan
1. **Phase 1 — Fri Dec 4 Evening (~3 hrs):** Check local `gcloud`/Python setup, bootstrap GCP project (GCS, BigQuery dataset/tables, Pub/Sub, billing alerts), build & verify `seed_and_inject.py` + `pipeline_runner.py` + Slack Bot alert card.
2. **Phase 2 — Sat Dec 5 Morning (~4 hrs):** Build & deploy the FastAPI + **Gemini Live API** Mobile Voice Web App on Cloud Run; test Hinglish, Bengali, and barge-in on phone.
3. **Phase 3 — Sat Dec 5 Afternoon/Evening (~5 hrs):** Wire the **4 ADK Agents** + all real tools (Evidence Collector, Trust Verdict + `P2→P1` escalation, BigQuery Dry-Run, Backfill, GitHub Issues, Slack thread updates) + Tab 3 Scorecard; run full Scenario #1 dry run.
4. **Phase 4 — Sun Dec 6 (~5 hrs):** Prompt polish, optional Vertex AI Search/Model Armor, record **2-minute demo video**, push clean GitHub README, submit early.
