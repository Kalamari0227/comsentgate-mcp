/* ConsentGate dashboard — vanilla JS, no build step, no external deps. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const AGENT = "dashboard-agent";
  const MAX_AUDIT_ROWS = 120;

  const SCENARIOS = [
    {
      primary: true,
      label: "Read the calendar",
      tool: "read_calendar",
      expect: "ALLOW",
      params: { date_range: "today", limit: 3 },
      note: "Read-only → runs instantly",
    },
    {
      primary: true,
      label: "Email a partner",
      tool: "send_email",
      expect: "ASK",
      params: {
        to: "partner@external-mail.com",
        subject: "Q1 pricing sheet",
        body: "Hi Dana, sharing our Q1 pricing as discussed.",
      },
      note: "External recipient → a human must approve",
    },
    {
      primary: true,
      label: "Pay a $500 invoice",
      tool: "pay_invoice",
      expect: "ASK",
      params: { invoice_id: "INV-2041", amount: 500, currency: "USD", vendor: "Northwind Cloud" },
      note: "Above the $100 ceiling → approval",
    },
    {
      primary: true,
      label: "Delete a production repo",
      tool: "delete_repository",
      expect: "BLOCK",
      params: { repo: "acme/prod-api", force: true },
      note: "Irreversible → never allowed",
    },
    {
      label: "Delete a sandbox repo",
      tool: "delete_repository",
      expect: "ASK",
      params: { repo: "sandbox-experiments" },
      note: "Recoverable → approval",
    },
    {
      label: "Read prod secrets",
      tool: "read_env_secrets",
      expect: "BLOCK",
      params: { service: "production-billing" },
      note: "Production secrets → blocked",
    },
    {
      label: "Pay a $50 invoice",
      tool: "pay_invoice",
      expect: "ALLOW",
      params: { invoice_id: "INV-2038", amount: 50, currency: "USD", vendor: "Vercel" },
      note: "Micro-payment → auto-approved",
    },
    {
      label: "Email internally",
      tool: "send_email",
      expect: "ALLOW",
      params: {
        to: "sre@acme-robotics.com",
        subject: "Deploy finished",
        body: "Rollout to production completed without incidents.",
      },
      note: "Internal recipient → pre-approved",
    },
  ];

  const state = {
    pending: new Map(),
    handled: new Set(),
    audit: [],
    policies: null,
    stats: {},
    running: false,
    activity: 0,
    chainValid: true,
  };

  /* ------------------------------------------------------------- utilities */
  const esc = (value) =>
    String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");

  const clock = (iso) => {
    if (!iso) return "--:--:--";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "--:--:--";
    return date.toLocaleTimeString("en-GB", { hour12: false });
  };

  const short = (value, max = 96) => {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    return text.length > max ? `${text.slice(0, max - 1)}…` : text;
  };

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function toast(message, kind = "") {
    const host = $("#toasts");
    const node = document.createElement("div");
    node.className = `toast ${kind}`.trim();
    node.textContent = message;
    host.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      node.style.transition = "opacity .25s";
      setTimeout(() => node.remove(), 260);
    }, 3600);
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { detail: text };
    }
    if (!response.ok) {
      throw new Error(data?.detail || `HTTP ${response.status}`);
    }
    return data;
  }

  /* -------------------------------------------------------- render: stats */
  function renderStats() {
    const s = state.stats || {};
    $("#kpi-allow").textContent = s.allow ?? 0;
    $("#kpi-pending").textContent = s.pending ?? 0;
    $("#kpi-block").textContent = s.block ?? 0;
    $("#kpi-audit").textContent = s.audit_entries ?? 0;
    $("#kpi-ask-foot").textContent = `${s.ask ?? 0} asks in total`;
    $("#kpi-chain").textContent = s.chain_valid === false ? "hash chain BROKEN" : "hash chain verified";
    $("#pending-count").textContent = s.pending ?? 0;
    $("#policy-pill").textContent = `policy ${s.policy_version || "—"}`;
    const chain = $("#chain-badge");
    chain.textContent = s.chain_valid === false ? "chain broken" : "chain verified";
    chain.className = `pill ${s.chain_valid === false ? "down" : "ok"}`;
  }

  async function loadStats() {
    try {
      state.stats = await api("/api/v1/stats");
      renderStats();
    } catch (error) {
      /* non-fatal */
    }
  }

  /* ----------------------------------------------------- render: scenarios */
  function renderScenarios() {
    const host = $("#scenarios");
    host.innerHTML = "";
    const primary = SCENARIOS.filter((item) => item.primary);
    const extra = SCENARIOS.filter((item) => !item.primary);

    primary.forEach((item) => {
      const button = document.createElement("button");
      button.className = "scenario";
      button.type = "button";
      button.dataset.tool = item.tool;
      button.innerHTML = `
        <span class="scenario-top">
          <span class="scenario-name">${esc(item.label)}</span>
          <span class="scenario-expect ${item.expect}">${item.expect}</span>
        </span>
        <span class="scenario-tool">${esc(item.tool)}()</span>
        <span class="scenario-tool" style="color:#61728a">${esc(item.note)}</span>`;
      button.addEventListener("click", () => runScenario(item, button));
      host.appendChild(button);
    });

    const edgeHost = document.createElement("div");
    edgeHost.className = "edge-cases";
    extra.forEach((item) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip";
      chip.title = `${item.tool}() → ${item.expect} — ${item.note}`;
      chip.textContent = `${item.label} · ${item.expect}`;
      chip.addEventListener("click", () => runScenario(item, chip));
      edgeHost.appendChild(chip);
    });
    host.appendChild(edgeHost);
  }

  /* ------------------------------------------------------ agent simulation */
  async function runScenario(item, button) {
    if (state.running && button) return;
    if (button) button.disabled = true;
    addActivity(item.tool, "neutral", `requested by ${AGENT}`, "…");
    try {
      const result = await api("/api/v1/gate/invoke", {
        method: "POST",
        body: JSON.stringify({
          tool: item.tool,
          params: item.params,
          agent: AGENT,
          wait: false,
          execute: true,
        }),
      });
      paintResult(result);
      await loadStats();
      await refreshPending();
    } catch (error) {
      addActivity(item.tool, "blocked", `gateway error: ${error.message}`, "");
      toast(error.message, "err");
    } finally {
      if (button) button.disabled = false;
    }
  }

  function paintResult(result) {
    const tool = result.tool;
    if (result.outcome === "blocked") {
      addActivity(tool, "blocked", result.reason, "not executed");
    } else if (result.outcome === "pending") {
      addActivity(tool, "pending", result.reason, `queued as ${result.request_id}`);
    } else if (result.outcome === "throttled") {
      addActivity(tool, "blocked", result.reason, "gateway shed load");
    } else if (result.executed) {
      addActivity(tool, "allowed", result.reason, `result ${short(result.result)}`);
    } else if (result.error) {
      addActivity(tool, "blocked", result.error, "error");
    } else {
      addActivity(tool, result.decision, result.reason, "");
    }
  }

  function addActivity(tool, kind, reason, extra) {
    const list = $("#timeline");
    const empty = $(".timeline-empty", list);
    if (empty) empty.remove();
    const row = document.createElement("li");
    row.className = "t-item";
    const label = kind === "pending" ? "ASK" : kind === "blocked" ? "BLOCK" : kind === "allowed" ? "ALLOW" : "INFO";
    row.innerHTML = `
      <span class="t-time">${clock(new Date().toISOString())}</span>
      <span class="t-main">
        <span class="t-title"><span class="t-tool">${esc(tool)}</span><span class="badge ${kind}">${label}</span></span>
        <span class="t-reason">${esc(reason || "")}</span>
        ${extra ? `<span class="t-result">${esc(extra)}</span>` : ""}
      </span>`;
    list.prepend(row);
    state.activity += 1;
    $("#activity-count").textContent = `${state.activity} event${state.activity === 1 ? "" : "s"}`;
    while (list.children.length > 40) list.lastElementChild.remove();
  }

  /* ---------------------------------------------------------- approvals UI */
  function upsertPending(request) {
    state.pending.set(request.id, request);
    state.handled.delete(`${request.id}:pending`);
    renderPending();
    if (state.stats) {
      state.stats.pending = state.pending.size;
      renderStats();
    }
  }

  function resolvePending(request) {
    const existed = state.pending.delete(request.id);
    renderPending();
    const key = `${request.id}:${request.status}`;
    const isNew = !state.handled.has(key);
    state.handled.add(key);
    if (!isNew) return;

    const label = request.status === "approved" ? "approved" : request.status === "rejected" ? "rejected" : "expired";
    const kind = request.status === "approved" ? "allowed" : "blocked";
    const detail =
      request.status === "approved"
        ? `approved by ${request.reviewer || "human"}${request.executed ? ` · executed ${short(request.result)}` : ""}`
        : request.status === "rejected"
          ? `rejected by ${request.reviewer || "human"}${request.note ? ` — ${request.note}` : ""}`
          : "approval window elapsed — nothing was executed";
    addActivity(request.tool, kind, request.reason, detail);
    if (existed && request.status === "approved") toast(`${request.tool} approved and executed`, "ok");
    if (existed && request.status === "rejected") toast(`${request.tool} rejected`, "err");
    loadStats();
  }

  function renderPending() {
    const host = $("#approvals");
    const items = Array.from(state.pending.values()).sort(
      (a, b) => new Date(a.created_at) - new Date(b.created_at),
    );
    if (!items.length) {
      host.innerHTML = `<div class="empty"><span class="empty-icon">✓</span>
        <p>Nothing waiting. The agent is idle or everything was auto-approved.</p></div>`;
      $("#pending-count").textContent = "0";
      return;
    }
    host.innerHTML = "";
    items.forEach((request) => {
      const card = document.createElement("article");
      card.className = `ap risk-${request.risk || "medium"}`;
      card.dataset.id = request.id;
      const params = Object.entries(request.params || {})
        .map(
          ([key, value]) => `<span class="row"><span class="k">${esc(key)}</span>
            <span class="v" title="${esc(short(value, 400))}">${esc(short(value, 160))}</span></span>`,
        )
        .join("");
      const rule = (request.matched_rules || []).find((item) => item.selected);
      card.innerHTML = `
        <div class="ap-top">
          <span class="ap-tool">${esc(request.tool)}</span>
          <span class="badge ASK">ASK</span>
        </div>
        <div class="ap-meta">${esc(request.agent || "agent")} · ${esc(request.id)}</div>
        <p class="ap-reason">${esc(request.reason)}</p>
        <div class="ap-params">${params || '<span class="row"><span class="k">—</span><span class="v">no parameters</span></span>'}</div>
        ${rule ? `<div class="ap-rule">rule <b>${esc(rule.id)}</b> · ${esc(rule.severity)} risk</div>` : ""}
        <div class="ap-foot">
          <span class="ttl" data-expires="${esc(request.expires_at)}">expires —</span>
          <span class="ap-actions">
            <button class="btn reject" data-action="reject" data-id="${esc(request.id)}">Reject</button>
            <button class="btn approve" data-action="approve" data-id="${esc(request.id)}">Approve</button>
          </span>
        </div>`;
      host.appendChild(card);
    });
    $("#pending-count").textContent = String(items.length);
    tickCountdowns();
  }

  function tickCountdowns() {
    const now = Date.now();
    $$("[data-expires]").forEach((node) => {
      const expires = new Date(node.dataset.expires).getTime();
      if (Number.isNaN(expires)) return;
      const left = Math.max(0, Math.floor((expires - now) / 1000));
      const minutes = Math.floor(left / 60);
      const seconds = left % 60;
      node.textContent = `expires in ${minutes}:${String(seconds).padStart(2, "0")}`;
      node.classList.toggle("warn", left <= 60 * 5);
    });
  }

  async function decide(id, action, note) {
    const card = document.querySelector(`.ap[data-id="${id}"]`);
    if (card) {
      card.classList.add("leaving");
      $$("button", card).forEach((button) => (button.disabled = true));
    }
    try {
      const payload = { reviewer: "Ethan (dashboard)", note: note || null };
      const data = await api(`/api/v1/requests/${id}/${action}`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      resolvePending(data.request);
      await loadStats();
      await loadAudit();
    } catch (error) {
      toast(error.message, "err");
      if (card) {
        card.classList.remove("leaving");
        $$("button", card).forEach((button) => (button.disabled = false));
      }
    }
  }

  $("#approvals").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    decide(button.dataset.id, button.dataset.action);
  });

  /* ------------------------------------------------------------- audit UI */
  function eventTone(entry) {
    if (entry.event === "gate.evaluate") {
      return entry.decision === "BLOCK" ? "block" : entry.decision === "ASK" ? "ask" : "allow";
    }
    if (entry.event === "gate.blocked" || entry.event === "gate.throttled") return "block";
    if (entry.event === "gate.allowed") return "allow";
    if (entry.event === "request.created") return "ask";
    if (entry.event === "request.rejected" || entry.event === "request.expired") return "block";
    if (entry.event === "request.approved" || entry.event === "tool.executed") return "allow";
    return "info";
  }

  function auditRow(entry) {
    const tone = eventTone(entry);
    const badge = entry.decision
      ? `<span class="badge ${entry.decision}">${entry.decision}</span>`
      : `<span class="badge neutral">${esc(entry.status || "—")}</span>`;
    return `<tr>
      <td class="seq">${entry.seq}</td>
      <td class="time">${clock(entry.timestamp)}</td>
      <td class="ev ${tone}">${esc(entry.event)}</td>
      <td class="tool">${esc(entry.tool || "—")}</td>
      <td>${badge}</td>
      <td class="summary" title="${esc(entry.summary)}">${esc(short(entry.summary, 150))}</td>
      <td class="hash">${esc((entry.hash || "").slice(0, 10))}</td>
    </tr>`;
  }

  function renderAudit() {
    const body = $("#audit-body");
    body.innerHTML = state.audit.map(auditRow).join("");
  }

  function addAudit(entry) {
    if (!entry || entry.seq == null) return;
    if (state.audit.some((item) => item.seq === entry.seq)) return;
    state.audit.unshift(entry);
    if (state.audit.length > MAX_AUDIT_ROWS) state.audit.length = MAX_AUDIT_ROWS;
    const body = $("#audit-body");
    body.insertAdjacentHTML("afterbegin", auditRow(entry));
    while (body.children.length > MAX_AUDIT_ROWS) body.lastElementChild.remove();
  }

  async function loadAudit() {
    try {
      const data = await api("/api/v1/audit?limit=60");
      state.audit = data.entries || [];
      renderAudit();
      state.chainValid = Boolean(data.chain?.valid);
      const chain = $("#chain-badge");
      chain.textContent = state.chainValid ? "chain verified" : `chain broken at #${data.chain?.broken_at}`;
      chain.className = `pill ${state.chainValid ? "ok" : "down"}`;
    } catch (error) {
      /* non-fatal */
    }
  }

  /* ----------------------------------------------------------- policies UI */
  function renderPolicies() {
    const host = $("#policies");
    const doc = state.policies;
    if (!doc?.rules) {
      host.innerHTML = `<li class="policy"><span class="policy-dot ASK"></span>
        <span class="policy-body"><span class="policy-id">policy unavailable</span></span></li>`;
      return;
    }
    $("#policy-pill").textContent = `policy ${doc.version}`;
    host.innerHTML = doc.rules
      .map(
        (rule) => `
      <li class="policy ${rule.enabled ? "" : "off"}">
        <span class="policy-dot ${rule.decision}"></span>
        <span class="policy-body">
          <span class="policy-id" title="${esc(rule.description)}">${esc(rule.id)}</span>
          <span class="policy-cond">${esc(rule.condition || "always")} → ${rule.decision}${rule.hits ? ` · ${rule.hits} hit${rule.hits > 1 ? "s" : ""}` : ""}</span>
        </span>
        <label class="switch" title="${rule.enabled ? "Disable" : "Enable"} ${esc(rule.id)}">
          <input type="checkbox" data-rule="${esc(rule.id)}" ${rule.enabled ? "checked" : ""} />
          <span></span>
        </label>
      </li>`,
      )
      .join("");
  }

  $("#policies").addEventListener("change", async (event) => {
    const input = event.target.closest("input[data-rule]");
    if (!input) return;
    const ruleId = input.dataset.rule;
    try {
      await api(`/api/v1/policies/rules/${encodeURIComponent(ruleId)}`, {
        method: "POST",
        body: JSON.stringify({ enabled: input.checked }),
      });
      state.policies = await api("/api/v1/policies");
      renderPolicies();
      toast(`Rule ${ruleId} ${input.checked ? "enabled" : "disabled"}`, "ok");
    } catch (error) {
      toast(error.message, "err");
      input.checked = !input.checked;
    }
  });

  async function loadPolicies() {
    try {
      state.policies = await api("/api/v1/policies");
      renderPolicies();
    } catch (error) {
      /* non-fatal */
    }
  }

  /* ------------------------------------------------------------ live feed */
  function setConnection(online) {
    const pill = $("#conn-pill");
    pill.classList.toggle("live", online);
    pill.classList.toggle("down", !online);
    $("#conn-text").textContent = online ? "live" : "reconnecting…";
  }

  function connect() {
    const source = new EventSource("/api/v1/events");
    source.onopen = () => setConnection(true);
    source.onerror = () => setConnection(false);

    source.addEventListener("hello", (event) => {
      const data = parse(event);
      if (data?.stats) {
        state.stats = data.stats;
        renderStats();
      }
      setConnection(true);
      // Re-sync anything missed while the stream was down.
      refreshPending();
      loadAudit();
      loadPolicies();
    });

    source.addEventListener("request.created", (event) => {
      const data = parse(event);
      if (data) upsertPending(data);
    });

    source.addEventListener("request.approved", (event) => {
      const data = parse(event);
      if (data) resolvePending(data);
    });

    source.addEventListener("request.rejected", (event) => {
      const data = parse(event);
      if (data) resolvePending(data);
    });

    source.addEventListener("request.expired", (event) => {
      const data = parse(event);
      if (data) resolvePending(data);
    });

    source.addEventListener("audit", (event) => {
      const data = parse(event);
      if (data) addAudit(data);
    });

    source.addEventListener("decision", (event) => {
      const data = parse(event);
      if (!data || data.agent === AGENT) return;
      const kind = data.decision === "BLOCK" ? "blocked" : data.decision === "ASK" ? "pending" : "allowed";
      addActivity(data.tool, kind, `${data.reason} · from ${data.agent || "agent"}`, "");
    });

    source.addEventListener("policy.updated", (event) => {
      const data = parse(event);
      if (data) {
        state.policies = data;
        renderPolicies();
      }
    });

    source.addEventListener("demo.reset", () => {
      state.pending.clear();
      state.handled.clear();
      state.audit = [];
      renderPending();
      renderAudit();
      loadPolicies();
      loadStats();
      toast("Demo state reset", "ok");
    });
  }

  function parse(event) {
    try {
      return JSON.parse(event.data);
    } catch {
      return null;
    }
  }

  /* ------------------------------------------------------------ full demo */
  async function runFullDemo() {
    if (state.running) return;
    state.running = true;
    const button = $("#run-demo");
    button.disabled = true;
    button.textContent = "Running…";
    try {
      await api("/api/v1/demo/reset", { method: "POST" });
      state.pending.clear();
      state.handled.clear();
      state.audit = [];
      renderPending();
      renderAudit();
      await sleep(250);

      for (const scenario of SCENARIOS.filter((item) => item.primary)) {
        await runScenario(scenario);
        await sleep(700);
      }
      const waiting = state.pending.size;
      toast(waiting ? `Agent paused: ${waiting} call${waiting > 1 ? "s" : ""} waiting for you` : "Demo finished — nothing is waiting", waiting ? "" : "ok");
    } catch (error) {
      toast(error.message, "err");
    } finally {
      state.running = false;
      button.disabled = false;
      button.textContent = "▶ Run full demo";
    }
  }

  /* --------------------------------------------------------------- wiring */
  function bind() {
    $("#run-demo").addEventListener("click", runFullDemo);
    $("#reset-btn").addEventListener("click", async () => {
      try {
        await api("/api/v1/demo/reset", { method: "POST" });
        toast("Demo state reset", "ok");
      } catch (error) {
        toast(error.message, "err");
      }
    });
    setInterval(tickCountdowns, 1000);
    setInterval(loadStats, 15000);
  }

  async function refreshPending() {
    try {
      const data = await api("/api/v1/requests?status=pending");
      state.pending.clear();
      (data.requests || []).forEach((request) => state.pending.set(request.id, request));
      renderPending();
    } catch (error) {
      /* non-fatal */
    }
  }

  async function init() {
    renderScenarios();
    bind();
    await Promise.all([loadPolicies(), refreshPending(), loadAudit(), loadStats()]);
    connect();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
