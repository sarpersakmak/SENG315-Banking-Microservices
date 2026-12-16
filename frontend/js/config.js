/*
 * Deployment settings of the static UI (no build step: edit and refresh).
 *
 * Gateway URL resolution order (see app.js):
 *   1. ?gateway=https://...           query parameter (handy for sharing a demo link)
 *   2. the URL saved in localStorage  (set with the "Connect" button)
 *   3. localGatewayUrl when the page itself runs on localhost / file://,
 *      deployedGatewayUrl when it is served from GitHub Pages.
 */
window.BANKING_CONFIG = Object.freeze({
  localGatewayUrl: "http://localhost:8000",
  deployedGatewayUrl: "https://seng315-g1-api-gateway.onrender.com",

  pollIntervalMs: 10000,
  requestTimeoutMs: 90000, // free Render instances need up to about a minute to wake up
  coldStartHintAfterMs: 4000,

  // Shown before the first /api/system/status answer arrives (or when the gateway is down).
  services: Object.freeze([
    { key: "gateway", display_name: "API Gateway", port: 8000 },
    { key: "account", display_name: "Account Service", port: 8001 },
    { key: "transaction", display_name: "Transaction Service", port: 8002 },
    { key: "fraud", display_name: "Fraud-Checking Service", port: 8003 },
  ]),
});
