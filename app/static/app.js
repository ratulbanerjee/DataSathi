/* DataSathi — Mobile-First Live Voice + 3-Tab SRE & Stakeholder UI Controller */

const state = {
  activeTab: "engineer",
  kioskMode: false,
  statusData: null,
  // Live voice state
  clientId: "tab_" + Math.random().toString(36).slice(2, 10),
  voiceActive: false,
  voiceConnecting: false,
  voiceSessionSeq: 0,
  voicePersona: null,
  ws: null,
  audioCtx: null,
  micStream: null,
  workletNode: null,
  playSources: [],
  nextPlayTime: 0,
  timerInterval: null,
  secondsLeft: 240,
  micLevel: 0,
  // Streaming transcript bubble trackers per persona
  lastBubble: { engineer: null, stakeholder: null },
  lastRole: { engineer: null, stakeholder: null },
  textSessionIds: {
    engineer: "eng_" + Math.random().toString(36).slice(2, 8),
    stakeholder: "stk_" + Math.random().toString(36).slice(2, 8),
  },
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatInrLakhs(val) {
  const num = Number(val || 0);
  if (num >= 100000) return `₹${(num / 100000).toFixed(2)}L`;
  return `₹${num.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function formatTimer(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function showToast(msg, kind = "info") {
  const el = $("toast");
  el.textContent = msg;
  el.className = `toast show ${kind}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => {
    el.className = "toast";
  }, 4200);
}

/* ---------------- Tabs & Deep Links ---------------- */

function switchTab(tab) {
  if (!["engineer", "stakeholder", "data"].includes(tab)) tab = "engineer";
  state.activeTab = tab;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${tab}`);
  });
  if (tab === "data") fetchStatus();
}

function initFromQueryParams() {
  const params = new URLSearchParams(window.location.search);
  const kiosk = params.get("kiosk") === "1" || params.get("kiosk") === "true";
  state.kioskMode = kiosk;
  if (kiosk) {
    $("demoControlBar").classList.add("hidden");
  }
  const tab = params.get("tab");
  if (tab) switchTab(tab);

  const incId = params.get("incident_id");
  if (incId) {
    showToast(`Deep-linked from Slack for ${incId}. Tap Start Briefing!`, "info");
  }
}

/* ---------------- Status Polling & Rendering ---------------- */

async function fetchStatus() {
  try {
    const res = await fetch("/api/status");
    if (!res.ok) return;
    const data = await res.json();
    state.statusData = data;
    renderAllStatus(data);
  } catch (err) {
    console.warn("fetchStatus failed", err);
  }
}

function renderAllStatus(data) {
  const verdict = data.trust_verdict || "TRUSTED";
  const inc = data.active_incident;
  const sev = inc ? inc.severity : "NONE";
  const isResolved = inc && inc.status === "RESOLVED";

  // 1. Top Demo Bar Status Pill
  const pill = $("globalStatusPill");
  if (verdict === "TRUSTED" || isResolved) {
    pill.className = "status-pill trusted";
    pill.textContent = "🟢 TRUSTED · 100/100 Kolkata";
  } else if (sev === "P1") {
    pill.className = "status-pill critical";
    pill.textContent = `🔴 ${verdict} · P1 ESCALATED`;
  } else {
    pill.className = "status-pill partial";
    pill.textContent = `🟠 ${verdict} · ${sev}`;
  }

  // 2. Adapter Mode Badge
  const modeBadge = $("adapterModeBadge");
  if (modeBadge && data.config) {
    modeBadge.textContent = data.config.use_real_pipeline
      ? "LIVE BIGQUERY"
      : "ADAPTER STUB · LIVE GEMINI";
  }

  // 3. Engineer Incident Banner
  const engCard = $("engineerIncidentSummary");
  if (inc && inc.status !== "RESOLVED") {
    const findings = data.findings_report;
    const conf = findings?.confidence ? `${Math.round(findings.confidence * 100)}% conf` : "Pre-computed";
    engCard.className = `incident-banner ${sev === "P1" ? "critical" : "partial"}`;
    engCard.innerHTML = `
      <div class="banner-row">
        <span class="badge ${sev === "P1" ? "badge-red" : "badge-amber"}">${escapeHtml(sev)} · ${escapeHtml(verdict)}</span>
        <span class="mono small">${escapeHtml(inc.incident_id)} · ${escapeHtml(inc.run_date)}</span>
        <span class="badge badge-blue">${escapeHtml(conf)}</span>
      </div>
      <div class="banner-text">${escapeHtml(inc.root_cause_summary)}</div>
      ${
        inc.dry_run_completed
          ? `<div class="banner-sub">✅ Dry-Run verified: ${escapeHtml((inc.dry_run_bytes / (1024 * 1024)).toFixed(1))} MB · est. ₹${escapeHtml(inc.dry_run_cost_inr)}</div>`
          : `<div class="banner-sub">Tap <strong>Brief Me</strong> for <2s Hinglish briefing. Interrupt mid-sentence anytime!</div>`
      }
    `;
  } else if (inc && inc.status === "RESOLVED") {
    engCard.className = "incident-banner trusted";
    engCard.innerHTML = `
      <div class="banner-row">
        <span class="badge badge-green">RESOLVED · TRUSTED</span>
        <span class="mono small">${escapeHtml(inc.incident_id)}</span>
        ${inc.github_issue_url ? `<a class="link-chip" href="${escapeHtml(inc.github_issue_url)}" target="_blank">🐙 GitHub Issue</a>` : ""}
      </div>
      <div class="banner-text">Scoped backfill verified. All 100/100 Kolkata stores restored and DQ checks PASS.</div>
    `;
  } else {
    engCard.className = "incident-banner trusted";
    engCard.innerHTML = `
      <div class="banner-row"><span class="badge badge-green">ALL PIPELINES HEALTHY</span><span class="mono small">dt=${escapeHtml(data.run_date)}</span></div>
      <div class="banner-text">All 4 cities (Mumbai, Delhi, Bengaluru, Kolkata 100/100) are TRUSTED. Click <strong>⚡ Inject Scenario #1</strong> above to simulate POS schema drift.</div>
    `;
  }

  // 4. Stakeholder Trust Verdict Banner (Tab 2)
  const trustBanner = $("stakeholderTrustBanner");
  if (verdict === "TRUSTED" || isResolved) {
    trustBanner.className = "trust-card trusted";
    trustBanner.innerHTML = `
      <div class="trust-header">
        <div>
          <div class="trust-eyebrow">DATA TRUST VERDICT · ${escapeHtml(data.run_date)}</div>
          <div class="trust-title">🟢 TRUSTED — Safe for Business Decisions</div>
        </div>
        <span class="badge badge-green">100/100 Kolkata Stores</span>
      </div>
      <div class="trust-body">All POS feeds passed schema validation &amp; store coverage checks. Ask DataSathi in Bengali or English for verified revenue numbers.</div>
    `;
  } else {
    const escalated = sev === "P1";
    trustBanner.className = `trust-card ${escalated ? "critical" : "partial"}`;
    trustBanner.innerHTML = `
      <div class="trust-header">
        <div>
          <div class="trust-eyebrow">DATA TRUST VERDICT · ${escapeHtml(data.run_date)}</div>
          <div class="trust-title">${escalated ? "🔴" : "🟠"} ${escapeHtml(verdict)} — Do NOT Act on Kolkata Numbers Yet</div>
        </div>
        <span class="badge ${escalated ? "badge-red pulse" : "badge-amber"}">
          ${escalated ? "🚨 P2 → P1 ESCALATED" : "Active P2 Incident"}
        </span>
      </div>
      <div class="trust-body">38 of 100 Kolkata stores (East Kolkata POS feed) are missing due to an upstream schema drift (<code>store_id → outlet_id</code>). Reported Kolkata revenue is artificially ~38% lower.</div>
    `;
  }

  // 5. Action Feed (Tab 1)
  renderActionFeed(data.action_feed || []);

  // 6. Tab 3: Live Data, 4-Agent Trace, Audit Log & Scorecard
  renderLiveDataTab(data);
}

function renderActionFeed(items) {
  const container = $("engineerActionFeed");
  if (!items.length) {
    container.innerHTML = `<div class="empty-note">Live tool calls, BigQuery Dry-Run costs, GitHub issues &amp; Slack thread links will appear here in real time.</div>`;
    return;
  }
  container.innerHTML = items
    .slice(0, 10)
    .map(
      (ev) => `
      <div class="action-item kind-${escapeHtml(ev.kind || "info")}">
        <div class="action-head">
          <strong>${escapeHtml(ev.title)}</strong>
          <span class="mono muted">${escapeHtml((ev.ts || "").slice(11, 19))}Z</span>
        </div>
        <div class="action-detail">${escapeHtml(ev.detail)}</div>
        ${
          ev.url
            ? `<a class="link-chip" href="${escapeHtml(ev.url)}" target="_blank" rel="noopener">${escapeHtml(ev.url_label || "Open Link")} ↗</a>`
            : ""
        }
      </div>
    `
    )
    .join("");
}

function renderLiveDataTab(data) {
  // Scorecard
  const sc = data.scorecard || {};
  $("scDiagnosis").textContent = sc.diagnosis_seconds != null ? `${sc.diagnosis_seconds}s` : "—";
  $("scPrevented").textContent = String(sc.broken_answers_prevented ?? 0);
  $("scLanguages").textContent = (sc.languages_active || ["Hinglish", "Bengali"]).join(" · ");
  $("scCost").textContent = sc.est_cost_inr_per_interaction || "₹14–₹24";

  // City Revenue Table
  const cities = data.cities || [];
  const tbody = $("cityRevenueBody");
  tbody.innerHTML = cities
    .map((c) => {
      const warn = c.active_stores < c.expected_stores;
      return `
        <tr class="${warn ? "row-warn" : ""}">
          <td><strong>${escapeHtml(c.city)}</strong></td>
          <td><span class="badge ${warn ? "badge-red" : "badge-green"}">${c.active_stores}/${c.expected_stores} (${c.coverage_pct}%)</span></td>
          <td class="mono">${Number(c.order_count).toLocaleString("en-IN")}</td>
          <td class="mono"><strong>${formatInrLakhs(c.total_revenue_inr)}</strong></td>
        </tr>
      `;
    })
    .join("");

  // DQ Checks Table
  const dq = data.dq_results || [];
  $("dqResultsBody").innerHTML = dq
    .map(
      (r) => `
      <tr class="${r.status === "FAIL" ? "row-warn" : ""}">
        <td>${escapeHtml(r.city)}</td>
        <td class="mono">${escapeHtml(r.check_name)}</td>
        <td><span class="badge ${r.status === "FAIL" ? "badge-red" : "badge-green"}">${escapeHtml(r.status)}</span></td>
        <td class="small">${escapeHtml(r.observed_value)}</td>
      </tr>
    `
    )
    .join("");

  // 4-Agent Trace
  const trace = data.agent_trace || [];
  const traceEl = $("agentTraceList");
  if (!trace.length) {
    traceEl.innerHTML = `<div class="empty-note">Inject Scenario #1 or query DataSathi to inspect live 4-Agent ADK reasoning &amp; citations.</div>`;
  } else {
    traceEl.innerHTML = trace
      .map(
        (t) => `
        <div class="trace-item">
          <div class="action-head">
            <span class="badge badge-blue">${escapeHtml(t.agent)}</span>
            <span class="mono muted">${escapeHtml(t.stage)}${t.latency_ms ? ` · ${t.latency_ms}ms` : ""}</span>
          </div>
          <div class="action-detail">${escapeHtml(t.summary)}</div>
          ${
            t.citations && t.citations.length
              ? `<div class="citation-row">${t.citations.map((c) => `<span class="cite-pill">📄 ${escapeHtml(c)}</span>`).join("")}</div>`
              : ""
          }
        </div>
      `
      )
      .join("");
  }

  // 4-Tier Safety Audit Log
  const audit = data.audit_log || [];
  const auditEl = $("auditLogList");
  if (!audit.length) {
    auditEl.innerHTML = `<div class="empty-note">No audit events recorded yet.</div>`;
  } else {
    auditEl.innerHTML = audit
      .slice(0, 20)
      .map(
        (a) => `
        <div class="audit-row">
          <span class="badge ${
            a.status === "BLOCKED"
              ? "badge-red"
              : a.tier.includes("Tier 3")
              ? "badge-amber"
              : "badge-slate"
          }">${escapeHtml(a.tier)}</span>
          <span class="mono small">${escapeHtml(a.action)}</span>
          <span class="small muted">${escapeHtml(a.details)}</span>
        </div>
      `
      )
      .join("");
  }
}

/* ---------------- Demo Control Bar Actions ---------------- */

async function injectScenario1() {
  const btn = $("btnInject");
  btn.disabled = true;
  btn.textContent = "⏳ Injecting & Running Agents 1–2...";
  try {
    const res = await fetch("/api/pipeline/inject-scenario1", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Could not inject failure", "error");
      return;
    }
    state.statusData = data.status;
    renderAllStatus(data.status);
    showToast("Scenario #1 injected! Agents 1–2 pre-computed Findings Report.", "warn");
  } catch (err) {
    showToast(`Inject error: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Inject Scenario #1 Failure";
  }
}

async function resetToClean() {
  const btn = $("btnReset");
  btn.disabled = true;
  btn.textContent = "⏳ Resetting...";
  try {
    const res = await fetch("/api/pipeline/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Reset failed", "error");
      return;
    }
    state.statusData = data.status;
    renderAllStatus(data.status);
    showToast("Reset complete: all 100/100 Kolkata stores TRUSTED.", "success");
  } catch (err) {
    showToast(`Reset error: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "🔄 Reset to Clean";
  }
}

/* ---------------- Transcript Helpers ---------------- */

function appendTranscript(persona, role, text, isFinal = false) {
  const box = $(persona === "stakeholder" ? "stakeholderTranscript" : "engineerTranscript");
  const placeholder = box.querySelector(".empty-note");
  if (placeholder) placeholder.remove();

  // Merge streaming chunks into the current bubble when role matches
  if (!isFinal && state.lastRole[persona] === role && state.lastBubble[persona]) {
    state.lastBubble[persona].querySelector(".msg-text").textContent += text;
    box.scrollTop = box.scrollHeight;
    return;
  }

  const div = document.createElement("div");
  div.className = `msg msg-${role}`;
  const label = role === "user" ? (persona === "stakeholder" ? "Stakeholder" : "On-Call Engineer") : "DataSathi";
  div.innerHTML = `<div class="msg-role">${label}</div><div class="msg-text"></div>`;
  div.querySelector(".msg-text").textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;

  state.lastRole[persona] = isFinal ? null : role;
  state.lastBubble[persona] = isFinal ? null : div;
}

function finalizeTurnBubbles(persona) {
  state.lastRole[persona] = null;
  state.lastBubble[persona] = null;
}

/* ---------------- WebAudio Live Voice Engine (16kHz in / 24kHz out + Barge-In) ---------------- */

function flushPlaybackQueue() {
  for (const src of state.playSources) {
    try {
      src.stop();
      src.disconnect();
    } catch (_) {}
  }
  state.playSources = [];
  if (state.audioCtx) {
    state.nextPlayTime = state.audioCtx.currentTime;
  }
}

function enqueuePcm24k(arrayBuffer) {
  if (!state.audioCtx) return;
  if (state.audioCtx.state === "suspended") {
    state.audioCtx.resume().catch(() => {});
  }
  const int16 = new Int16Array(arrayBuffer);
  if (!int16.length) return;

  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) {
    float32[i] = int16[i] / 32768;
  }

  const audioBuffer = state.audioCtx.createBuffer(1, float32.length, 24000);
  audioBuffer.getChannelData(0).set(float32);

  const src = state.audioCtx.createBufferSource();
  src.buffer = audioBuffer;
  src.connect(state.audioCtx.destination);

  const now = state.audioCtx.currentTime;
  const startAt = Math.max(now + 0.01, state.nextPlayTime);
  src.start(startAt);
  state.nextPlayTime = startAt + audioBuffer.duration;

  state.playSources.push(src);
  src.onended = () => {
    const idx = state.playSources.indexOf(src);
    if (idx !== -1) state.playSources.splice(idx, 1);
  };
}

function updateVoiceButtons() {
  ["engineer", "stakeholder"].forEach((p) => {
    const btn = $(p === "engineer" ? "btnVoiceEngineer" : "btnVoiceStakeholder");
    const timer = $(p === "engineer" ? "timerEngineer" : "timerStakeholder");
    const wave = $(p === "engineer" ? "waveEngineer" : "waveStakeholder");
    const isThisActive = state.voiceActive && state.voicePersona === p;
    const isThisConnecting = state.voiceConnecting && state.voicePersona === p;

    btn.disabled = state.voiceConnecting;

    if (isThisConnecting) {
      btn.classList.remove("live");
      btn.innerHTML = `⏳ Connecting Mic &amp; Gemini Live...`;
      timer.textContent = "Connecting...";
      timer.classList.remove("live");
      wave.classList.remove("live");
    } else if (isThisActive) {
      btn.classList.add("live");
      btn.innerHTML = `<span class="mic-dot"></span> End Live Call (Tap to Stop)`;
      timer.textContent = `LIVE · ${formatTimer(state.secondsLeft)}`;
      timer.classList.add("live");
      wave.classList.add("live");
    } else {
      btn.classList.remove("live");
      btn.innerHTML =
        p === "engineer"
          ? `🎙️ Brief Me — Start Hinglish Voice Call`
          : `🎙️ Ask DataSathi — Start Bengali Voice Call`;
      timer.textContent = "Max 04:00 / call";
      timer.classList.remove("live");
      wave.classList.remove("live");
    }
  });
}

function animateWaveform(rms) {
  const waveId = state.voicePersona === "stakeholder" ? "waveStakeholder" : "waveEngineer";
  const bars = $(waveId)?.querySelectorAll("span");
  if (!bars) return;
  const boost = Math.min(1, rms * 10);
  bars.forEach((b, idx) => {
    const h = 6 + Math.round((boost * 24 + Math.random() * 6) * (0.6 + 0.4 * Math.sin(idx + Date.now() / 120)));
    b.style.height = `${Math.min(30, h)}px`;
  });
}

async function stopVoiceSession(sendClose = true) {
  state.voiceSessionSeq += 1;
  clearInterval(state.timerInterval);
  state.timerInterval = null;
  flushPlaybackQueue();

  if (state.workletNode) {
    try {
      state.workletNode.port.onmessage = null;
      state.workletNode.disconnect();
    } catch (_) {}
    state.workletNode = null;
  }
  if (state.micStream) {
    state.micStream.getTracks().forEach((t) => t.stop());
    state.micStream = null;
  }
  if (state.ws) {
    const oldWs = state.ws;
    state.ws = null;
    try {
      oldWs.onmessage = null;
      oldWs.onerror = null;
      oldWs.onclose = null;
      if (sendClose && oldWs.readyState === WebSocket.OPEN) {
        oldWs.send(JSON.stringify({ type: "end_session" }));
      }
      oldWs.close();
    } catch (_) {}
  }
  if (state.audioCtx) {
    const oldCtx = state.audioCtx;
    state.audioCtx = null;
    try {
      await oldCtx.close();
    } catch (_) {}
  }

  state.voiceActive = false;
  state.voiceConnecting = false;
  state.voicePersona = null;
  finalizeTurnBubbles("engineer");
  finalizeTurnBubbles("stakeholder");
  updateVoiceButtons();
}

async function toggleVoiceSession(persona) {
  // Ignore double-taps while mic/WebSocket setup is in flight
  if (state.voiceConnecting) return;

  if (state.voiceActive) {
    const wasSame = state.voicePersona === persona;
    await stopVoiceSession(true);
    if (wasSame) return;
  }

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    showToast("Microphone requires HTTPS (or localhost). Use the text fallback box below!", "error");
    return;
  }

  const mySeq = ++state.voiceSessionSeq;
  state.voiceConnecting = true;
  state.voicePersona = persona;
  updateVoiceButtons();

  try {
    // 1. Create & unlock AudioContext directly inside user tap handler (required on iOS Safari)
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const audioCtx = new AudioCtx();
    if (audioCtx.state === "suspended") await audioCtx.resume();
    if (mySeq !== state.voiceSessionSeq) {
      await audioCtx.close().catch(() => {});
      return;
    }
    state.audioCtx = audioCtx;
    state.nextPlayTime = audioCtx.currentTime;

    // 2. Request mic with noise suppression & echo cancellation for cab audio
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (mySeq !== state.voiceSessionSeq) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    state.micStream = stream;

    // 3. Load 16kHz PCM AudioWorklet
    await audioCtx.audioWorklet.addModule("/static/pcm-processor.js");
    if (mySeq !== state.voiceSessionSeq) return;
    const source = audioCtx.createMediaStreamSource(stream);
    const worklet = new AudioWorkletNode(audioCtx, "pcm-16k-processor");
    source.connect(worklet);
    state.workletNode = worklet;

    // 4. Connect WebSocket to FastAPI -> Vertex AI Gemini Live API (with unique per-tab client_id)
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(
      `${proto}//${window.location.host}/ws/voice/${persona}?client_id=${encodeURIComponent(state.clientId)}`
    );
    ws.binaryType = "arraybuffer";
    state.ws = ws;
    state.voiceActive = true;
    state.voiceConnecting = false;
    state.voicePersona = persona;
    state.secondsLeft = 240;
    updateVoiceButtons();

    worklet.port.onmessage = (ev) => {
      if (mySeq !== state.voiceSessionSeq || state.ws !== ws) return;
      const { pcm, rms } = ev.data;
      animateWaveform(rms);
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(pcm);
      }
    };

    ws.onmessage = (ev) => {
      if (mySeq !== state.voiceSessionSeq || state.ws !== ws) return;
      if (ev.data instanceof ArrayBuffer) {
        enqueuePcm24k(ev.data);
        return;
      }
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "session_ready") {
          state.secondsLeft = msg.max_seconds || 240;
          showToast(`Connected to Gemini Live (${persona}). Speak anytime — interrupt mid-sentence!`, "success");
          clearInterval(state.timerInterval);
          state.timerInterval = setInterval(() => {
            state.secondsLeft -= 1;
            updateVoiceButtons();
          }, 1000);
        } else if (msg.type === "interrupted") {
          // Native Barge-In: flush speaker audio immediately!
          flushPlaybackQueue();
          finalizeTurnBubbles(persona);
        } else if (msg.type === "transcript") {
          appendTranscript(persona, msg.role, msg.text, Boolean(msg.final));
        } else if (msg.type === "turn_complete") {
          finalizeTurnBubbles(persona);
        } else if (msg.type === "tool_event") {
          if (msg.status === "running") {
            showToast(`⚙️ Running ${msg.tool}...`, "info");
          } else if (msg.status === "done") {
            if (msg.state) {
              fetchStatus();
            }
          }
        } else if (msg.type === "session_warning") {
          showToast(msg.message, "warn");
        } else if (msg.type === "session_limit") {
          showToast(msg.message, "warn");
          stopVoiceSession(false);
        } else if (msg.type === "error") {
          showToast(msg.message, "error");
          stopVoiceSession(false);
        }
      } catch (e) {
        console.warn("WS JSON parse err", e);
      }
    };

    ws.onerror = () => {
      if (mySeq !== state.voiceSessionSeq || state.ws !== ws) return;
      showToast("Voice WebSocket connection error. Try again or use text fallback.", "error");
    };

    ws.onclose = () => {
      if (mySeq === state.voiceSessionSeq && state.ws === ws) {
        stopVoiceSession(false);
      }
    };
  } catch (err) {
    console.error("Voice start error:", err);
    showToast(`Mic/Voice setup failed: ${err.message}`, "error");
    await stopVoiceSession(false);
  }
}

/* ---------------- Quick Prompt Chips & Text Fallback ---------------- */

async function sendPrompt(persona, text) {
  const clean = (text || "").trim();
  if (!clean) return;

  // If live voice is open on this persona, inject directly into the Live API session!
  if (state.voiceActive && state.voicePersona === persona && state.ws?.readyState === WebSocket.OPEN) {
    flushPlaybackQueue();
    state.ws.send(JSON.stringify({ type: "text_input", text: clean }));
    return;
  }

  // Otherwise invoke REST Text Fallback (/api/chat/{persona}) backed by the 4 ADK Agents
  appendTranscript(persona, "user", clean, true);
  const inputEl = $(persona === "stakeholder" ? "stakeholderTextInput" : "engineerTextInput");
  const sendBtn = $(persona === "stakeholder" ? "btnSendStakeholder" : "btnSendEngineer");
  if (inputEl) inputEl.value = "";
  if (sendBtn) {
    sendBtn.disabled = true;
    sendBtn.textContent = "Thinking...";
  }

  try {
    const res = await fetch(`/api/chat/${persona}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: clean,
        session_id: state.textSessionIds[persona],
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Chat error", "error");
      return;
    }
    appendTranscript(persona, "agent", data.reply || "(No response)", true);
    if (data.full_status) {
      state.statusData = data.full_status;
      renderAllStatus(data.full_status);
    } else {
      fetchStatus();
    }
  } catch (err) {
    showToast(`Chat request failed: ${err.message}`, "error");
  } finally {
    if (sendBtn) {
      sendBtn.disabled = false;
      sendBtn.textContent = "Send";
    }
  }
}

/* ---------------- Bootstrap ---------------- */

document.addEventListener("DOMContentLoaded", () => {
  initFromQueryParams();

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btnInject").addEventListener("click", injectScenario1);
  $("btnReset").addEventListener("click", resetToClean);

  $("btnVoiceEngineer").addEventListener("click", () => toggleVoiceSession("engineer"));
  $("btnVoiceStakeholder").addEventListener("click", () => toggleVoiceSession("stakeholder"));

  $("btnSendEngineer").addEventListener("click", () => sendPrompt("engineer", $("engineerTextInput").value));
  $("engineerTextInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendPrompt("engineer", $("engineerTextInput").value);
  });

  $("btnSendStakeholder").addEventListener("click", () => sendPrompt("stakeholder", $("stakeholderTextInput").value));
  $("stakeholderTextInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendPrompt("stakeholder", $("stakeholderTextInput").value);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      sendPrompt(chip.dataset.persona, chip.dataset.prompt);
    });
  });

  fetchStatus();
  setInterval(fetchStatus, 10000);
  window.addEventListener("beforeunload", () => stopVoiceSession(true));
});
