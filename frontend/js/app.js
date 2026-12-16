/*
 * Banking demo console (Panels 1-4). It talks ONLY to the API Gateway, exactly like a real client:
 *   GET  /api/system/status          health pills (gateway probes every service concurrently)
 *   *    /api/accounts*              Panel 1  -> Account Service
 *   POST /api/transactions/*         Panel 2  -> Transaction Service (saga: Account + Fraud services)
 *   GET  /api/transactions, /api/fraud/logs   Panel 4
 * Panel 3 draws the hops of the last call from the `service_trace` the Transaction Service returns.
 * All DOM is built with textContent / createElement (never innerHTML with server data).
 */
(function () {
  "use strict";

  const CONFIG = window.BANKING_CONFIG;
  const Api = window.BankingApi;
  const KEYS = { gateway: "seng315-g1.gatewayUrl", auto: "seng315-g1.autoRefresh" };
  const ACCOUNT_STATUSES = ["ACTIVE", "FROZEN", "BLACKLISTED"];
  const SERVICE_KEY_BY_NAME = {
    Browser: "browser",
    "API Gateway": "gateway",
    "Transaction Service": "transaction",
    "Account Service": "account",
    "Fraud Service": "fraud",
    "Fraud-Checking Service": "fraud",
  };
  const DISPLAY_NAME_BY_UPSTREAM = {
    "account-service": "Account Service",
    "transaction-service": "Transaction Service",
    "fraud-service": "Fraud-Checking Service",
  };

  const state = {
    gatewayUrl: "",
    generation: 0,
    status: null,
    statusFailure: null,
    statusCheckedAt: null,
    accounts: [],
    accountsError: null,
    transactions: [],
    transactionsError: null,
    fraudLogs: [],
    fraudError: null,
    signatures: {},
    selectedRef: null,
    busy: 0,
    autoRefresh: true,
    timer: null,
  };

  const $ = (selector) => document.querySelector(selector);

  /* =================================================================== DOM helpers */
  function append(el, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") el.className = value;
      else if (key === "style") Object.assign(el.style, value);
      else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, value === true ? "" : String(value));
    }
    return append(el, children);
  }

  function fill(el, ...children) {
    el.replaceChildren();
    return append(el, children);
  }

  function notice(el, text) {
    el.hidden = !text;
    el.textContent = text || "";
  }

  const emptyRow = (columns, text) => h("tr", null, h("td", { colspan: columns, class: "empty" }, text));

  function load(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (_) {
      return null;
    }
  }

  function save(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (_) {
      /* storage disabled: the setting simply is not remembered */
    }
  }

  /* =================================================================== formatting */
  const moneyFormat = new Intl.NumberFormat("en-US", { style: "currency", currency: "TRY", currencyDisplay: "narrowSymbol" });
  const money = (value) => (Number.isFinite(Number(value)) ? moneyFormat.format(Number(value)) : "—");
  const iban = (value) => String(value || "").replace(/(.{4})(?=.)/g, "$1 ");
  const safeUrl = (url) => (typeof url === "string" && /^https?:\/\//i.test(url) ? url : null);

  function toDate(iso) {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  const clock = (iso) => (toDate(iso) ? toDate(iso).toLocaleTimeString("en-GB") : "—");
  const stamp = (iso) =>
    toDate(iso)
      ? toDate(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      : "—";

  function ms(value) {
    const n = Number(value);
    if (value === null || value === undefined || !Number.isFinite(n)) return "—";
    if (n >= 1000) return `${(n / 1000).toFixed(2)} s`;
    return `${n < 10 ? n.toFixed(1) : Math.round(n)} ms`;
  }

  const GOOD = new Set(["UP", "OK", "COMPLETED", "APPROVED", "ACTIVE", "ALL_CHECKS_PASSED"]);
  const INFO = new Set(["FROZEN", "PENDING", "IN_PROGRESS", "CHECKING", "UNKNOWN"]);
  const WARN = new Set([
    "DEGRADED", "FAILED_VALIDATION", "FAILED_INSUFFICIENT_FUNDS", "INSUFFICIENT_FUNDS", "ACCOUNT_NOT_FOUND",
    "SAME_ACCOUNT_TRANSFER", "VALIDATION_ERROR", "ACCOUNT_NOT_ACTIVE", "CREDIT_FAILED_COMPENSATED",
  ]);

  function tone(value) {
    const v = String(value || "").toUpperCase();
    if (GOOD.has(v)) return "good";
    if (INFO.has(v)) return "info";
    if (WARN.has(v)) return "warn";
    return "bad";
  }

  const codeTone = (code) => (!code ? "info" : code < 300 ? "good" : code < 500 ? "warn" : "bad");
  const badge = (text, toneName) => h("span", { class: `badge tone-${toneName || tone(text)}` }, String(text));
  const serviceKey = (name) => SERVICE_KEY_BY_NAME[name] || "other";
  const route = (from, to) => `${from ? `#${from}` : "cash"} → ${to ? `#${to}` : "cash"}`;

  function who(id) {
    const account = state.accounts.find((a) => a.id === id);
    return account ? `#${id} ${account.owner_name.split(" ")[0]}` : `#${id}`;
  }

  function failureText(res) {
    if (res.networkError) return res.networkError;
    const data = res.data || {};
    return `HTTP ${res.status}${data.error_code ? ` ${data.error_code}` : ""}${data.message ? `: ${data.message}` : ""}`;
  }

  /* =================================================================== toasts */
  function toast(toneName, title, message) {
    const box = $("#toasts");
    const close = h("button", { type: "button", class: "toast-close", "aria-label": "Dismiss" }, "×");
    const node = h(
      "div",
      { class: `toast tone-${toneName}`, role: toneName === "bad" ? "alert" : "status" },
      h("div", { class: "toast-body" }, h("strong", null, title), message ? h("p", null, message) : null),
      close
    );
    const remove = () => node.remove();
    close.addEventListener("click", remove);
    box.append(node);
    while (box.children.length > 4) box.firstElementChild.remove();
    setTimeout(remove, toneName === "good" || toneName === "info" ? 6000 : 9000);
  }

  /* =================================================================== gateway selection */
  const isLocalPage = () => location.protocol === "file:" || ["localhost", "127.0.0.1", "[::1]", ""].includes(location.hostname);
  const isRenderUrl = (url) => /\.onrender\.com/i.test(url);
  const isLoopbackUrl = (url) => /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(url);

  function initialGatewayUrl() {
    const fromQuery = new URLSearchParams(location.search).get("gateway");
    if (fromQuery && /^https?:\/\//i.test(fromQuery)) return fromQuery;
    return load(KEYS.gateway) || (isLocalPage() ? CONFIG.localGatewayUrl : CONFIG.deployedGatewayUrl);
  }

  function setGateway(url, announce) {
    const normalized = Api.normalizeBaseUrl(url);
    if (!/^https?:\/\/[^\s/]+/i.test(normalized)) {
      toast("bad", "Invalid gateway URL", "Use a full URL such as http://localhost:8000");
      return;
    }
    state.gatewayUrl = normalized;
    state.generation += 1;
    Object.assign(state, {
      status: null, statusFailure: null, statusCheckedAt: null,
      accounts: [], accountsError: null, transactions: [], transactionsError: null, fraudLogs: [], fraudError: null,
      signatures: {}, selectedRef: null,
    });
    save(KEYS.gateway, normalized);
    $("#gateway-url").value = normalized;
    document.querySelectorAll("[data-preset]").forEach((button) => {
      const preset = button.dataset.preset === "local" ? CONFIG.localGatewayUrl : CONFIG.deployedGatewayUrl;
      button.setAttribute("aria-pressed", String(Api.normalizeBaseUrl(preset) === normalized));
    });
    $("#gateway-docs").href = `${normalized}/docs`;
    renderStatus();
    renderAccounts();
    renderTransactions();
    renderFraudLogs();
    renderInspectorEmpty();
    if (announce) toast("info", "Gateway switched", normalized);
    refreshAll();
  }

  /* =================================================================== data loading */
  const call = (method, path, body, headers) => Api.request(state.gatewayUrl, method, path, { body, headers });

  let refreshing = null;
  let refreshAgain = false;

  function refreshAll() {
    if (refreshing) {
      refreshAgain = true;
      return refreshing;
    }
    refreshing = loadEverything().finally(() => {
      refreshing = null;
      if (refreshAgain) {
        refreshAgain = false;
        refreshAll();
      }
    });
    return refreshing;
  }

  async function loadEverything() {
    const generation = state.generation;
    const hint = isRenderUrl(state.gatewayUrl)
      ? setTimeout(() => { $("#cold-start").hidden = false; }, CONFIG.coldStartHintAfterMs)
      : null;
    try {
      // Independent requests: one failing service never blocks the other panels (fault isolation).
      await Promise.all([loadStatus(generation), loadAccounts(generation), loadTransactions(generation), loadFraudLogs(generation)]);
    } finally {
      clearTimeout(hint);
      $("#cold-start").hidden = true;
    }
  }

  async function loadStatus(generation) {
    const res = await call("GET", "/api/system/status");
    if (generation !== state.generation) return;
    if (res.ok && res.data && Array.isArray(res.data.services)) {
      state.status = res.data;
      state.statusFailure = null;
    } else {
      state.status = null;
      state.statusFailure = res;
    }
    state.statusCheckedAt = new Date();
    renderStatus();
  }

  async function loadAccounts(generation) {
    const res = await call("GET", "/api/accounts");
    if (generation !== state.generation) return;
    if (res.ok && Array.isArray(res.data)) {
      state.accounts = res.data;
      state.accountsError = null;
    } else {
      state.accountsError = failureText(res);
    }
    renderAccounts();
  }

  async function loadTransactions(generation) {
    const res = await call("GET", "/api/transactions?limit=30");
    if (generation !== state.generation) return;
    if (res.ok && Array.isArray(res.data)) {
      state.transactions = res.data;
      state.transactionsError = null;
    } else {
      state.transactionsError = failureText(res);
    }
    renderTransactions();
  }

  async function loadFraudLogs(generation) {
    const res = await call("GET", "/api/fraud/logs?limit=30");
    if (generation !== state.generation) return;
    if (res.ok && Array.isArray(res.data)) {
      state.fraudLogs = res.data;
      state.fraudError = null;
    } else {
      state.fraudError = failureText(res);
    }
    renderFraudLogs();
  }

  function schedulePolling() {
    clearInterval(state.timer);
    state.timer = state.autoRefresh
      ? setInterval(() => { if (!document.hidden && state.busy === 0) refreshAll(); }, CONFIG.pollIntervalMs)
      : null;
  }

  /* =================================================================== status strip */
  function databaseLabel(database) {
    if (!database || !database.engine) return null;
    const engine = { postgresql: "PostgreSQL", sqlite: "SQLite" }[database.engine] || database.engine;
    return `${engine} · ${database.name}`;
  }

  function pill(service) {
    const status = service.status || "UNKNOWN";
    const docs = safeUrl(service.docs_url);
    const db = databaseLabel(service.database);
    const title = [service.display_name, status, service.url, db, service.error].filter(Boolean).join("\n");
    return h(
      "li",
      { class: `pill tone-${status === "UNKNOWN" ? "muted" : tone(status)}`, title },
      h("span", { class: "dot", "aria-hidden": "true" }),
      h("span", { class: "pill-name" }, service.display_name),
      service.port ? h("span", { class: "pill-meta" }, `:${service.port}`) : null,
      service.latency_ms !== undefined && service.latency_ms !== null ? h("span", { class: "pill-meta" }, ms(service.latency_ms)) : null,
      db ? h("span", { class: "pill-db" }, db) : null,
      h("span", { class: "sr-only" }, `, status ${status}`),
      docs ? h("a", { href: docs, target: "_blank", rel: "noopener noreferrer", class: "pill-link" }, "Swagger") : null
    );
  }

  function renderStatus() {
    const status = state.status;
    const failure = state.statusFailure;
    const services = status
      ? [status.gateway, ...status.services]
      : CONFIG.services.map((service) => {
          const isGateway = service.key === "gateway";
          return Object.assign({}, service, {
            status: isGateway ? (failure ? "DOWN" : "CHECKING") : "UNKNOWN",
            docs_url: isGateway ? `${state.gatewayUrl}/docs` : null,
            error: isGateway ? (failure ? failureText(failure) : null) : "Not checked: the API Gateway did not answer",
          });
        });
    fill($("#service-pills"), services.map(pill));

    const overall = $("#overall-status");
    if (status) {
      const down = status.services.filter((service) => service.status !== "UP").map((service) => service.display_name);
      const text =
        status.overall_status === "UP"
          ? "All services UP"
          : status.overall_status === "DEGRADED"
            ? `Degraded · ${down.join(", ")} down`
            : "All backend services DOWN";
      fill(overall, h("span", { class: `dot tone-${tone(status.overall_status)}`, "aria-hidden": "true" }), text);
    } else if (failure) {
      fill(overall, h("span", { class: "dot tone-bad", "aria-hidden": "true" }), "API Gateway unreachable");
    } else {
      fill(overall, h("span", { class: "dot tone-info", "aria-hidden": "true" }), "Checking services…");
    }
    $("#status-checked").textContent = state.statusCheckedAt
      ? `Checked ${state.statusCheckedAt.toLocaleTimeString("en-GB")}${status ? ` in ${ms(status.check_duration_ms)}` : ""}`
      : "";
    renderGatewayBanner();
  }

  function renderGatewayBanner() {
    const banner = $("#gateway-banner");
    const failure = state.statusFailure;
    if (!failure || !failure.networkError) {
      banner.hidden = true;
      return;
    }
    const pageIsHttps = location.protocol === "https:";
    const hints = [];
    if (isRenderUrl(state.gatewayUrl)) {
      hints.push("Free Render instances sleep when idle; the first request can take about a minute. Retrying automatically.");
    } else {
      hints.push("Start the backend with .\\run_local.ps1 (or docker compose up -d); this page reconnects automatically.");
    }
    if (pageIsHttps && isLoopbackUrl(state.gatewayUrl)) {
      hints.push("If the browser asks whether this site may access devices on your local network, choose Allow.");
    } else if (pageIsHttps && /^http:\/\//i.test(state.gatewayUrl)) {
      hints.push("An HTTPS page cannot call a plain-HTTP gateway (mixed content): use an https:// URL.");
    }
    fill(banner, h("strong", null, `Cannot reach the API Gateway at ${state.gatewayUrl}. `), hints.join(" "));
    banner.hidden = false;
  }

  /* =================================================================== panel 1: accounts */
  function accountRow(account) {
    const select = h(
      "select",
      {
        class: `status-select tone-${tone(account.status)}`,
        "aria-label": `Status of account ${account.id}`,
        "data-busy-disable": true,
        disabled: state.busy > 0,
        onchange: (event) => changeStatus(account, event.currentTarget),
      },
      ACCOUNT_STATUSES.map((status) => h("option", { value: status, selected: status === account.status }, status))
    );
    return h(
      "tr",
      null,
      h("td", { class: "mono muted" }, account.id),
      h("td", null, h("div", { class: "strong" }, account.owner_name), h("div", { class: "muted small mono" }, `TCKN ${account.national_id_masked}`)),
      h("td", { class: "mono small nowrap" }, iban(account.account_number)),
      h("td", { class: "num strong" }, money(account.balance)),
      h("td", null, select)
    );
  }

  function renderAccounts() {
    const table = $("#accounts-table");
    const editing = table.contains(document.activeElement) && document.activeElement.tagName === "SELECT";
    const signature = JSON.stringify([state.accounts, Boolean(state.accountsError)]);
    if (signature !== state.signatures.accounts && !editing) {
      state.signatures.accounts = signature;
      const message = state.accountsError ? "Account Service unavailable." : state.statusCheckedAt ? "No accounts yet." : "Loading…";
      fill($("#accounts-body"), state.accounts.length ? state.accounts.map(accountRow) : emptyRow(5, message));
      renderAccountOptions();
      renderScenarios();
    }
    notice(
      $("#accounts-notice"),
      state.accountsError && `Account Service request failed (${state.accountsError}).${state.accounts.length ? " Showing the last known data." : ""}`
    );
    const total = state.accounts.reduce((sum, account) => sum + Number(account.balance || 0), 0);
    const blocked = state.accounts.filter((account) => account.status !== "ACTIVE").length;
    fill(
      $("#accounts-summary"),
      state.accounts.length
        ? [
            h("span", null, h("strong", null, String(state.accounts.length)), " accounts"),
            h("span", null, h("strong", null, money(total)), " total"),
            blocked ? h("span", null, h("strong", null, String(blocked)), " blocked") : null,
          ]
        : null
    );
  }

  function renderAccountOptions() {
    document.querySelectorAll("select[data-accounts]").forEach((select) => {
      const previous = select.value || select.dataset.default;
      if (!state.accounts.length) {
        fill(select, h("option", { value: "", disabled: true, selected: true }, "No accounts loaded"));
        return;
      }
      fill(
        select,
        state.accounts.map((account) =>
          h("option", { value: account.id },
            `#${account.id} ${account.owner_name} · ${money(account.balance)}${account.status === "ACTIVE" ? "" : ` · ${account.status}`}`)
        )
      );
      if (state.accounts.some((account) => String(account.id) === String(previous))) select.value = previous;
    });
  }

  async function changeStatus(account, select) {
    const next = select.value;
    if (next === account.status) return;
    const res = await execute(
      `Account #${account.id} → ${next}`,
      "PATCH",
      `/api/accounts/${account.id}/status`,
      { status: next, reason: "Changed from the web console" },
      undefined,
      { success: (data) => `${data.owner_name} is now ${data.status}` }
    );
    if (!res.ok) select.value = account.status;
  }

  function generateTckn() {
    // Same algorithm the Account Service validates: 10th and 11th digits are check digits.
    const d = [1 + Math.floor(Math.random() * 9)];
    while (d.length < 9) d.push(Math.floor(Math.random() * 10));
    const odd = d[0] + d[2] + d[4] + d[6] + d[8];
    const even = d[1] + d[3] + d[5] + d[7];
    d.push((((odd * 7 - even) % 10) + 10) % 10);
    d.push(d.reduce((sum, digit) => sum + digit, 0) % 10);
    return d.join("");
  }

  async function createAccount(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const f = form.elements;
    const res = await execute(
      "Open account",
      "POST",
      "/api/accounts",
      {
        owner_name: f.owner_name.value.trim(),
        national_id: f.national_id.value.trim(),
        initial_deposit: f.initial_deposit.value || "0",
      },
      undefined,
      { success: (data) => `#${data.id} ${data.owner_name} · ${iban(data.account_number)}` }
    );
    const box = $("#create-errors");
    const errors = res.data && res.data.details && res.data.details.errors;
    if (res.ok) {
      form.reset();
      box.hidden = true;
    } else if (Array.isArray(errors) && errors.length) {
      fill(box, h("ul", null, errors.map((error) => h("li", null, h("strong", null, error.field), `: ${error.message}`))));
      box.hidden = false;
    } else {
      box.hidden = true;
    }
  }

  /* =================================================================== panel 2: operations */
  function setBusy(delta) {
    state.busy = Math.max(0, state.busy + delta);
    const busy = state.busy > 0;
    document.body.classList.toggle("is-busy", busy);
    document.querySelectorAll("[data-busy-disable]").forEach((el) => { el.disabled = busy; });
  }

  function announce(label, res, success) {
    if (res.networkError) {
      toast("bad", `${label}: gateway unreachable`, res.networkError);
      return;
    }
    const data = res.data || {};
    if (res.ok) {
      toast("good", label, success ? success(data) : data.message || `HTTP ${res.status}`);
      return;
    }
    const code = data.error_code || `HTTP ${res.status}`;
    toast(tone(data.error_code) === "warn" ? "warn" : "bad", `${label} · ${code}`, data.message || "");
  }

  async function execute(label, method, path, body, headers, options) {
    const opts = options || {};
    setBusy(1);
    try {
      const res = await call(method, path, body, headers);
      showLive(res, label);
      if (!opts.quiet) announce(label, res, opts.success);
      if (opts.refresh !== false) await refreshAll();
      return res;
    } finally {
      setBusy(-1);
    }
  }

  function transfer(from, to, amount, description, simulateCreditFailure, options) {
    const opts = Object.assign({ label: simulateCreditFailure ? "Transfer with simulated CREDIT failure" : "Transfer" }, options);
    return execute(
      opts.label,
      "POST",
      "/api/transactions/transfer",
      { from_account_id: from, to_account_id: to, amount, description: description || null },
      simulateCreditFailure ? { "X-Simulate-Failure": "credit" } : undefined,
      opts
    );
  }

  function insufficientAmount() {
    const source = state.accounts.find((account) => account.id === 2);
    const balance = source ? Number(source.balance) : 0;
    return balance < 20000 ? 20000 : Math.ceil((balance + 1) / 10000) * 10000;
  }

  async function velocityBurst() {
    const codes = [];
    let last = null;
    for (let i = 1; i <= 4; i += 1) {
      last = await transfer(2, 1, "50.00", `Demo: velocity burst ${i}/4`, false, {
        label: `Velocity burst ${i}/4`,
        quiet: true,
        refresh: false,
      });
      codes.push(last.status || "ERR");
    }
    await refreshAll();
    const reason = last && last.data && last.data.details && last.data.details.reason;
    toast(last && last.status === 422 ? "warn" : "info", "Velocity burst finished", `HTTP ${codes.join(" → ")}${reason ? ` · 4th: ${reason}` : ""}`);
  }

  const SCENARIOS = [
    {
      title: "Normal transfer",
      expect: "201 COMPLETED",
      tone: "good",
      describe: () => `${money(1250)} from ${who(1)} to ${who(2)}`,
      run: () => transfer(1, 2, "1250.00", "Demo: normal transfer"),
    },
    {
      title: "Fraud rule: amount over ₺50,000",
      expect: "422 FRAUD_REJECTED",
      tone: "bad",
      describe: () => `${money(60000)} from ${who(3)} to ${who(2)}`,
      run: () => transfer(3, 2, "60000.00", "Demo: high amount"),
    },
    {
      title: "Fraud rule: blacklisted account",
      expect: "422 FRAUD_REJECTED",
      tone: "bad",
      describe: () => `${money(500)} from ${who(1)} to ${who(4)}`,
      run: () => transfer(1, 4, "500.00", "Demo: blacklisted destination"),
    },
    {
      title: "Fraud rule: velocity burst",
      expect: "3 × 201, then 422",
      tone: "bad",
      describe: () => `4 × ${money(50)} from ${who(2)} to ${who(1)} within 60 s`,
      run: velocityBurst,
    },
    {
      title: "Insufficient funds",
      expect: "422 INSUFFICIENT_FUNDS",
      tone: "warn",
      describe: () => `${money(insufficientAmount())} from ${who(2)} to ${who(1)}`,
      run: () => transfer(2, 1, insufficientAmount().toFixed(2), "Demo: insufficient funds"),
    },
    {
      title: "Saga compensation",
      expect: "503 CREDIT_FAILED_COMPENSATED",
      tone: "warn",
      // Own source account (#3), so earlier demo transfers from #1/#2 never trip the velocity rule here.
      describe: () => `${money(100)} from ${who(3)} to ${who(1)}; CREDIT fails, debit is refunded`,
      run: () => transfer(3, 1, "100.00", "Demo: saga compensation", true),
    },
  ];

  async function runScenario(scenario) {
    if (state.busy > 0) return;
    setBusy(1);
    try {
      await scenario.run();
    } finally {
      setBusy(-1);
    }
  }

  function renderScenarios() {
    fill(
      $("#scenario-list"),
      SCENARIOS.map((scenario) =>
        h(
          "li",
          null,
          h(
            "button",
            { type: "button", class: "scenario", "data-busy-disable": true, disabled: state.busy > 0, onclick: () => runScenario(scenario) },
            h("span", { class: "scenario-title" }, scenario.title),
            h("span", { class: "scenario-desc" }, scenario.describe()),
            h("span", { class: `scenario-expect tone-${scenario.tone}` }, scenario.expect)
          )
        )
      )
    );
  }

  function bindForms() {
    $("#form-transfer").addEventListener("submit", (event) => {
      event.preventDefault();
      const f = event.currentTarget.elements;
      transfer(Number(f.from.value), Number(f.to.value), f.amount.value, f.description.value.trim(), f.simulate.checked);
    });
    for (const [id, path, label] of [
      ["#form-deposit", "/api/transactions/deposit", "Deposit"],
      ["#form-withdraw", "/api/transactions/withdraw", "Withdraw"],
    ]) {
      $(id).addEventListener("submit", (event) => {
        event.preventDefault();
        const f = event.currentTarget.elements;
        execute(label, "POST", path, {
          account_id: Number(f.account.value),
          amount: f.amount.value,
          description: f.description.value.trim() || null,
        });
      });
    }
    $("#create-account-form").addEventListener("submit", createAccount);
    $("#generate-tckn").addEventListener("click", () => {
      $("#national-id").value = generateTckn();
    });
  }

  function bindTabs() {
    const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
    const select = (tab) => {
      for (const t of tabs) {
        const selected = t === tab;
        t.setAttribute("aria-selected", String(selected));
        t.tabIndex = selected ? 0 : -1;
        document.getElementById(t.getAttribute("aria-controls")).hidden = !selected;
      }
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (event) => {
        const delta = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
        if (!delta) return;
        event.preventDefault();
        const next = tabs[(index + delta + tabs.length) % tabs.length];
        select(next);
        next.focus();
      });
    });
  }

  /* =================================================================== panel 3: trace inspector */
  function liveHops(res, data) {
    const hops = [
      {
        source: "Browser",
        target: "API Gateway",
        action: `${res.method} ${res.path}`,
        status_code: res.status || null,
        offset_ms: 0,
        latency_ms: res.rttMs,
        outcome: res.networkError ? "UNREACHABLE" : res.ok ? "OK" : data.error_code || `HTTP_${res.status}`,
        detail: res.networkError || "Full round trip, measured in the browser",
      },
    ];
    const trace = Array.isArray(data.service_trace) ? data.service_trace : [];
    if (trace.length) {
      // Inner offsets are relative to the Transaction Service; centre them inside the browser round trip.
      const inner = Number(trace[0].latency_ms) || 0;
      const base = Math.max(0, (res.rttMs - inner) / 2);
      for (const hop of trace) hops.push(Object.assign({}, hop, { offset_ms: base + (Number(hop.offset_ms) || 0) }));
    } else if (res.upstream) {
      const latency = res.upstreamLatencyMs || 0;
      const failedAtGateway = res.status === 503 && ["SERVICE_UNAVAILABLE", "UPSTREAM_TIMEOUT"].includes(data.error_code);
      hops.push({
        source: "API Gateway",
        target: DISPLAY_NAME_BY_UPSTREAM[res.upstream] || res.upstream,
        action: `${res.method} ${res.path}`,
        status_code: failedAtGateway ? null : res.status,
        offset_ms: Math.max(0, (res.rttMs - latency) / 2),
        latency_ms: latency,
        outcome: failedAtGateway ? data.error_code : res.ok ? "OK" : data.error_code || `HTTP_${res.status}`,
        detail: failedAtGateway ? data.message : null,
      });
    }
    return hops;
  }

  function showLive(res, label) {
    const data = res.data && typeof res.data === "object" && !Array.isArray(res.data) ? res.data : {};
    const tx = data.transaction || null;
    const outcome = res.networkError ? "GATEWAY_UNREACHABLE" : res.ok ? (tx ? tx.status : "OK") : data.error_code || `HTTP_${res.status}`;
    const meta = [];
    if (tx) meta.push(["Transaction", tx.reference_code], ["Stored as", tx.status]);
    if (res.requestId) meta.push(["X-Request-ID", res.requestId]);
    meta.push(["Browser round trip", ms(res.rttMs)]);
    if (res.upstreamLatencyMs !== null && res.upstreamLatencyMs !== undefined) meta.push(["Gateway → service", ms(res.upstreamLatencyMs)]);
    if (data.error_code === "FRAUD_REJECTED" && data.details) {
      meta.push(["Fraud decision", `${data.details.reason} · risk ${data.details.risk_score}`]);
    }
    if (data.details && data.details.compensation) meta.push(["Compensation", data.details.compensation]);
    state.selectedRef = tx ? tx.reference_code : null;
    renderInspector({
      kind: "live",
      label,
      request: `${res.method} ${res.path}`,
      statusCode: res.status || null,
      outcome,
      message: res.networkError || data.message || "",
      meta,
      hops: liveHops(res, data),
      raw: res.data,
    });
    highlightSelected();
  }

  function describeTransaction(tx) {
    if (tx.tx_type === "TRANSFER") return `Transfer of ${money(tx.amount)} from #${tx.from_account_id} to #${tx.to_account_id}`;
    if (tx.tx_type === "DEPOSIT") return `Deposit of ${money(tx.amount)} into #${tx.to_account_id}`;
    return `Withdrawal of ${money(tx.amount)} from #${tx.from_account_id}`;
  }

  function showStored(tx) {
    state.selectedRef = tx.reference_code;
    const hops = Array.isArray(tx.trace_log) ? tx.trace_log : [];
    const meta = [
      ["Transaction", tx.reference_code],
      ["Type", tx.tx_type],
      ["Amount", money(tx.amount)],
      ["Created", stamp(tx.created_at)],
    ];
    if (tx.error_code) meta.push(["Error code", tx.error_code]);
    renderInspector({
      kind: "stored",
      label: describeTransaction(tx),
      request: hops.length ? hops[0].action : tx.tx_type,
      statusCode: hops.length ? hops[0].status_code : null,
      outcome: tx.status,
      message: tx.failure_reason || "",
      meta,
      hops,
      raw: tx,
    });
    highlightSelected();
    const panel = $("#panel-trace");
    if (panel.getBoundingClientRect().top < 0) panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function hopRow(hop, index, total) {
    const offset = Math.max(0, Number(hop.offset_ms) || 0);
    const latency = Math.max(0, Number(hop.latency_ms) || 0);
    const left = Math.min(99.4, (offset / total) * 100);
    const width = Math.min(100 - left, Math.max(0.6, (latency / total) * 100));
    return h(
      "li",
      { class: `hop svc-${serviceKey(hop.target)}` },
      h("span", { class: "hop-index", "aria-hidden": "true" }, String(index)),
      h(
        "div",
        { class: "hop-route" },
        h("div", { class: "hop-path" }, h("span", null, hop.source), h("span", { class: "hop-arrow", "aria-hidden": "true" }, " → "), h("strong", null, hop.target)),
        h("code", { class: "hop-action" }, hop.action),
        hop.detail ? h("div", { class: "hop-detail" }, hop.detail) : null
      ),
      h(
        "div",
        { class: "hop-track", role: "img", "aria-label": `Started at ${ms(offset)}, took ${ms(hop.latency_ms)}` },
        h("span", { class: "hop-bar", style: { left: `${left}%`, width: `${width}%` } })
      ),
      h(
        "div",
        { class: "hop-result" },
        hop.status_code ? h("span", { class: `badge tone-${codeTone(hop.status_code)}` }, String(hop.status_code)) : null,
        badge(hop.outcome || "—")
      ),
      h("div", { class: "hop-latency" }, ms(hop.latency_ms))
    );
  }

  function renderInspector(view) {
    const total = Math.max(1, ...view.hops.map((hop) => (Number(hop.offset_ms) || 0) + (Number(hop.latency_ms) || 0)));
    const summary = h(
      "div",
      { class: "trace-summary" },
      h(
        "div",
        { class: "trace-title" },
        h("span", { class: `trace-kind trace-kind-${view.kind}` }, view.kind === "live" ? "Live call" : "Stored trace"),
        h("strong", null, view.label)
      ),
      h(
        "div",
        { class: "trace-result" },
        h("code", { class: "trace-request" }, view.request),
        view.statusCode ? h("span", { class: `badge tone-${codeTone(view.statusCode)}` }, `HTTP ${view.statusCode}`) : null,
        badge(view.outcome)
      ),
      view.message ? h("p", { class: "trace-message" }, view.message) : null,
      h("dl", { class: "trace-meta" }, view.meta.map(([key, value]) => h("div", null, h("dt", null, key), h("dd", null, value))))
    );
    const scale = h(
      "div",
      { class: "hop hop-scale", "aria-hidden": "true" },
      h("span"),
      h("span", null, "Hop"),
      h("div", { class: "scale-ticks" }, [0, 0.25, 0.5, 0.75, 1].map((f) => h("span", { style: { left: `${f * 100}%` } }, ms(total * f)))),
      h("span", null, "Result"),
      h("span", { class: "num" }, "Latency")
    );
    const waterfall = view.hops.length
      ? h("ol", { class: "waterfall" }, view.hops.map((hop, i) => hopRow(hop, i + 1, total)))
      : h("p", { class: "empty" }, "No hops were recorded for this transaction.");
    fill(
      $("#trace-view"),
      summary,
      h("div", { class: "waterfall-wrap" }, scale, waterfall),
      h(
        "p",
        { class: "hint" },
        view.kind === "live"
          ? "Each bar shows when a hop started and how long it took. Hops after the gateway come from the service_trace the Transaction Service returns."
          : "Replayed from trace_log, stored with the transaction in transaction_db."
      ),
      h("details", { class: "raw-json" }, h("summary", null, "Raw JSON"), h("pre", null, JSON.stringify(view.raw, null, 2) || "null"))
    );
  }

  function renderInspectorEmpty() {
    const chip = (key, text) => h("span", { class: `flow-chip svc-${key}` }, text);
    const arrow = () => h("span", { class: "flow-arrow", "aria-hidden": "true" }, "→");
    fill(
      $("#trace-view"),
      h(
        "div",
        { class: "trace-empty" },
        h("p", { class: "strong" }, "No call yet"),
        h("p", { class: "muted" },
          "Send a transfer or run a demo scenario, or click a row in the transaction history. Each hop between the microservices appears here with its HTTP status and latency."),
        h("div", { class: "flow" },
          chip("browser", "Browser"), arrow(), chip("gateway", "API Gateway"), arrow(), chip("transaction", "Transaction Service"), arrow(),
          chip("account", "Account Service"), h("span", { class: "flow-plus" }, "+"), chip("fraud", "Fraud-Checking Service"))
      )
    );
  }

  /* =================================================================== panel 4: history + fraud log */
  function highlightSelected() {
    document.querySelectorAll("#tx-body tr[data-ref]").forEach((row) => {
      row.classList.toggle("is-selected", row.dataset.ref === state.selectedRef);
    });
  }

  function txRow(tx) {
    const open = () => showStored(tx);
    const showCode = tx.error_code && !String(tx.status).includes(tx.error_code);
    return h(
      "tr",
      {
        class: "clickable",
        "data-ref": tx.reference_code,
        tabindex: "0",
        title: "Show the stored service trace",
        onclick: open,
        onkeydown: (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            open();
          }
        },
      },
      h("td", { class: "nowrap muted" }, clock(tx.created_at)),
      h("td", null, h("div", { class: "mono small" }, tx.reference_code), h("div", { class: "muted small" }, tx.tx_type)),
      h("td", { class: "nowrap" }, route(tx.from_account_id, tx.to_account_id)),
      h("td", { class: "num" }, money(tx.amount)),
      h("td", null, badge(tx.status), showCode ? h("div", { class: "muted small mono" }, tx.error_code) : null)
    );
  }

  function renderTransactions() {
    const signature = JSON.stringify([state.transactions, Boolean(state.transactionsError)]);
    if (signature !== state.signatures.transactions) {
      state.signatures.transactions = signature;
      const message = state.transactionsError
        ? "Transaction Service unavailable."
        : state.statusCheckedAt ? "No transactions yet. Try a demo scenario." : "Loading…";
      fill($("#tx-body"), state.transactions.length ? state.transactions.map(txRow) : emptyRow(5, message));
      highlightSelected();
    }
    notice($("#tx-notice"), state.transactionsError && `Transaction Service request failed (${state.transactionsError}).`);
    $("#tx-count").textContent = state.transactions.length ? String(state.transactions.length) : "";
  }

  function riskMeter(score) {
    const value = Math.max(0, Math.min(100, Number(score) || 0));
    const level = value >= 80 ? "bad" : value >= 50 ? "warn" : "good";
    return h(
      "span",
      { class: "risk", title: `Risk score ${value}/100` },
      h("span", { class: "risk-track" }, h("span", { class: `risk-fill tone-${level}`, style: { width: `${value}%` } })),
      h("span", { class: "risk-value" }, String(value))
    );
  }

  function fraudRow(log) {
    const others = (Array.isArray(log.triggered_rules) ? log.triggered_rules : []).filter((rule) => rule !== log.reason);
    return h(
      "tr",
      { title: log.message },
      h("td", { class: "nowrap muted" }, clock(log.checked_at)),
      h("td", null, h("div", { class: "mono small" }, log.transaction_ref), h("div", { class: "muted small" }, route(log.from_account_id, log.to_account_id))),
      h("td", { class: "num" }, money(log.amount)),
      h("td", null, badge(log.decision)),
      h("td", null, riskMeter(log.risk_score)),
      h("td", { class: "small" }, h("div", { class: "mono reason" }, log.reason), others.length ? h("div", { class: "muted" }, `also ${others.join(", ")}`) : null)
    );
  }

  function renderFraudLogs() {
    const signature = JSON.stringify([state.fraudLogs, Boolean(state.fraudError)]);
    if (signature !== state.signatures.fraud) {
      state.signatures.fraud = signature;
      const message = state.fraudError
        ? "Fraud-Checking Service unavailable."
        : state.statusCheckedAt ? "No fraud evaluations yet." : "Loading…";
      fill($("#fraud-body"), state.fraudLogs.length ? state.fraudLogs.map(fraudRow) : emptyRow(6, message));
    }
    notice($("#fraud-notice"), state.fraudError && `Fraud-Checking Service request failed (${state.fraudError}).`);
    $("#fraud-count").textContent = state.fraudLogs.length ? String(state.fraudLogs.length) : "";
  }

  /* =================================================================== start-up */
  function bindControls() {
    $("#gateway-form").addEventListener("submit", (event) => {
      event.preventDefault();
      setGateway($("#gateway-url").value, true);
    });
    document.querySelectorAll("[data-preset]").forEach((button) => {
      button.addEventListener("click", () =>
        setGateway(button.dataset.preset === "local" ? CONFIG.localGatewayUrl : CONFIG.deployedGatewayUrl, true)
      );
    });
    $("#refresh-now").addEventListener("click", () => refreshAll());
    $("#auto-refresh").addEventListener("change", (event) => {
      state.autoRefresh = event.currentTarget.checked;
      save(KEYS.auto, String(state.autoRefresh));
      schedulePolling();
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && state.autoRefresh) refreshAll();
    });
  }

  function init() {
    state.autoRefresh = load(KEYS.auto) !== "false";
    $("#auto-refresh").checked = state.autoRefresh;
    bindControls();
    bindTabs();
    bindForms();
    renderScenarios();
    setGateway(initialGatewayUrl(), false);
    schedulePolling();
  }

  init();
})();
