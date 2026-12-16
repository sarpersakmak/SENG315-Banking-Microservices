/*
 * Thin fetch wrapper. The UI talks to the API Gateway only, like any real client.
 * request() never throws: it always resolves to a result object, so a stopped
 * service shows up as data (HTTP 503 or a network error) instead of breaking the page.
 */
(function () {
  "use strict";

  function normalizeBaseUrl(url) {
    return String(url || "").trim().replace(/\/+$/, "");
  }

  function header(response, name) {
    const value = response.headers.get(name);
    return value === null ? null : value;
  }

  function number(value) {
    const parsed = Number.parseFloat(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  async function request(baseUrl, method, path, options) {
    const opts = options || {};
    const timeoutMs = opts.timeoutMs || window.BANKING_CONFIG.requestTimeoutMs;
    const headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    const init = { method, headers, mode: "cors", cache: "no-store" };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    init.signal = controller.signal;

    const started = performance.now();
    const base = { method, path, url: normalizeBaseUrl(baseUrl) + path };
    try {
      const response = await fetch(base.url, init);
      const text = await response.text();
      const rttMs = performance.now() - started;
      let data = null;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch (_) {
          data = { message: text.slice(0, 300) };
        }
      }
      return Object.assign(base, {
        ok: response.ok,
        status: response.status,
        data,
        rttMs,
        requestId: header(response, "X-Request-ID"),
        upstream: header(response, "X-Upstream-Service"),
        upstreamLatencyMs: number(header(response, "X-Upstream-Latency-Ms")),
        gatewayTimeMs: number(header(response, "X-Response-Time-Ms")),
        networkError: null,
      });
    } catch (error) {
      const timedOut = error && error.name === "AbortError";
      return Object.assign(base, {
        ok: false,
        status: 0,
        data: null,
        rttMs: performance.now() - started,
        requestId: null,
        upstream: null,
        upstreamLatencyMs: null,
        gatewayTimeMs: null,
        networkError: timedOut
          ? `No answer from the API Gateway within ${Math.round(timeoutMs / 1000)} s`
          : "The API Gateway could not be reached (stopped, wrong URL or blocked by the browser)",
      });
    } finally {
      clearTimeout(timer);
    }
  }

  window.BankingApi = Object.freeze({ request, normalizeBaseUrl });
})();
