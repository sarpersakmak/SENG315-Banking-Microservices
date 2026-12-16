"""API Gateway: routing, correlation ids, health aggregation and fault isolation."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from support import INTERNAL_KEY

pytestmark = pytest.mark.anyio


async def test_gateway_health(system):
    response = await system.gateway.get("/health")
    assert response.status_code == 200 and response.json()["service"] == "api-gateway"


@pytest.mark.parametrize(
    ("path", "service"),
    [("/api/accounts", "account-service"), ("/api/transactions", "transaction-service"), ("/api/fraud/rules", "fraud-service")],
)
async def test_routes_each_prefix_to_the_owning_service(system, path, service):
    response = await system.gateway.get(path)
    assert response.status_code == 200
    assert response.headers["x-upstream-service"] == service
    assert float(response.headers["x-upstream-latency-ms"]) >= 0


async def test_query_parameters_are_forwarded(system):
    response = await system.gateway.get("/api/accounts", params={"status": "BLACKLISTED"})
    assert [account["id"] for account in response.json()] == [4]


async def test_end_to_end_transfer_through_the_gateway(system):
    response = await system.transfer(1, 2, "100", client=system.gateway, headers={"X-Request-ID": "demo-req-42"})
    assert response.status_code == 201
    assert response.headers["x-request-id"] == "demo-req-42"
    trace = response.json()["service_trace"]
    assert (trace[0]["source"], trace[0]["target"]) == ("API Gateway", "Transaction Service")
    assert [hop["target"] for hop in trace[1:]] == [
        "Account Service", "Account Service", "Fraud Service", "Account Service", "Account Service",
    ]
    # The same correlation id travelled through every hop of the saga.
    downstream = [call for call in system.network.calls if call[1] != "api-gateway"]
    assert downstream and all(call[3] == "demo-req-42" for call in downstream)


async def test_internal_endpoints_are_not_exposed(system):
    payload = {"operation": "CREDIT", "amount": "1000", "transaction_ref": "TX-HACK-1"}
    response = await system.gateway.post(
        "/api/accounts/1/internal-transfer-adjust", json=payload, headers={"X-Internal-Api-Key": INTERNAL_KEY}
    )
    assert response.status_code == 404 and response.json()["error_code"] == "ROUTE_NOT_EXPOSED"
    assert await system.balance(1) == Decimal("25000.00")


async def test_system_status_reports_every_service(system):
    body = (await system.gateway.get("/api/system/status")).json()
    assert body["overall_status"] == "UP" and body["gateway"]["status"] == "UP"
    assert {s["name"]: s["status"] for s in body["services"]} == {
        "account-service": "UP", "transaction-service": "UP", "fraud-service": "UP",
    }
    assert all(s["latency_ms"] is not None and s["docs_url"].endswith("/docs") for s in body["services"])
    assert all(s["database"]["status"] == "UP" for s in body["services"])


async def test_stopped_service_gives_clean_503_while_other_routes_keep_working(system):
    system.network.stop("fraud-service")
    response = await system.gateway.get("/api/fraud/logs")
    assert response.status_code == 503
    body = response.json()
    assert body["error_code"] == "SERVICE_UNAVAILABLE" and body["service"] == "api-gateway"
    assert body["details"]["service"] == "fraud-service"
    assert response.headers["retry-after"] == "5"

    assert (await system.gateway.get("/api/accounts")).status_code == 200  # fault isolation
    status = (await system.gateway.get("/api/system/status")).json()
    assert status["overall_status"] == "DEGRADED"
    assert {s["name"]: s["status"] for s in status["services"]}["fraud-service"] == "DOWN"


async def test_all_services_down_reports_overall_down(system):
    for host in ("account-service", "transaction-service", "fraud-service"):
        system.network.stop(host)
    status = (await system.gateway.get("/api/system/status")).json()
    assert status["overall_status"] == "DOWN"
    assert all(service["error"] for service in status["services"])


async def test_upstream_timeout_returns_503(system):
    def slow_transactions(request: httpx.Request):
        return httpx.ReadTimeout("too slow", request=request) if request.url.host == "transaction-service" else None

    system.network.fault = slow_transactions
    response = await system.gateway.get("/api/transactions")
    system.network.fault = None
    assert response.status_code == 503 and response.json()["error_code"] == "UPSTREAM_TIMEOUT"


async def test_downstream_errors_are_passed_through_unchanged(system):
    response = await system.gateway.get("/api/accounts/999")
    assert response.status_code == 404
    assert response.json()["error_code"] == "ACCOUNT_NOT_FOUND" and response.json()["service"] == "account-service"


async def test_unknown_route_returns_404_envelope(system):
    response = await system.gateway.get("/api/loans")
    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND" and response.json()["service"] == "api-gateway"


async def test_cors_preflight_is_answered(system):
    response = await system.gateway.options(
        "/api/transactions/transfer",
        headers={
            "Origin": "https://group1.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-request-id,x-simulate-failure",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] in ("*", "https://group1.github.io")
