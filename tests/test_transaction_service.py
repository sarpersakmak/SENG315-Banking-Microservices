"""Transaction Service: the end-to-end saga across the real Account and Fraud services."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest

pytestmark = pytest.mark.anyio

ADJUST_SUFFIX = "/internal-transfer-adjust"


async def test_successful_transfer_moves_money_and_records_every_hop(system):
    response = await system.transfer(1, 2, "1250.00")
    assert response.status_code == 201
    body = response.json()
    reference = body["transaction"]["reference_code"]
    assert body["transaction"]["status"] == "COMPLETED" and reference.startswith("TX-")
    assert await system.balance(1) == Decimal("23750.00")
    assert await system.balance(2) == Decimal("11250.00")

    hops = body["service_trace"]
    assert [hop["target"] for hop in hops] == [
        "Transaction Service", "Account Service", "Account Service", "Fraud Service", "Account Service", "Account Service",
    ]
    assert hops[0]["source"] == "Client" and hops[0]["status_code"] == 201
    assert hops[3]["outcome"] == "APPROVED"
    assert "DEBIT" in hops[4]["detail"] and "CREDIT" in hops[5]["detail"]
    assert all(hop["latency_ms"] is not None for hop in hops)

    stored = (await system.transactions.get(f"/api/transactions/{reference}")).json()
    assert stored["status"] == "COMPLETED" and len(stored["trace_log"]) == len(hops)


async def test_high_amount_transfer_is_rejected_by_fraud_service_and_persisted(system):
    response = await system.transfer(3, 2, "60000.00")
    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "FRAUD_REJECTED" and body["transaction"]["status"] == "REJECTED_FRAUD"
    assert body["details"]["reason"] == "AMOUNT_EXCEEDS_50000_LIMIT" and body["details"]["risk_score"] == 90
    assert body["service_trace"][-1]["target"] == "Fraud Service"
    assert body["service_trace"][-1]["outcome"] == "REJECTED"
    assert await system.balance(3) == Decimal("150000.00")  # no money moved
    assert await system.balance(2) == Decimal("10000.00")

    reference = body["transaction"]["reference_code"]
    history = (await system.transactions.get("/api/transactions", params={"status": "REJECTED_FRAUD"})).json()
    assert [t["reference_code"] for t in history] == [reference]
    fraud_logs = (await system.fraud.get("/api/fraud/logs")).json()
    assert fraud_logs[0]["transaction_ref"] == reference and fraud_logs[0]["decision"] == "REJECTED"


async def test_transfer_to_blacklisted_account_is_rejected(system):
    response = await system.transfer(1, 4, "500")
    assert response.status_code == 422
    assert response.json()["details"]["reason"] == "BLACKLISTED_OR_FROZEN_ACCOUNT"
    assert await system.balance(1) == Decimal("25000.00")


async def test_velocity_burst_end_to_end(system):
    statuses = [(await system.transfer(1, 2, "10")).json()["transaction"]["status"] for _ in range(4)]
    assert statuses == ["COMPLETED", "COMPLETED", "COMPLETED", "REJECTED_FRAUD"]
    assert await system.balance(2) == Decimal("10030.00")


async def test_insufficient_funds_fails_before_the_fraud_check(system):
    response = await system.transfer(2, 1, "20000")
    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "INSUFFICIENT_FUNDS" and body["transaction"]["status"] == "FAILED_INSUFFICIENT_FUNDS"
    assert "Fraud Service" not in [hop["target"] for hop in body["service_trace"]]
    assert (await system.fraud.get("/api/fraud/logs")).json() == []


async def test_same_account_transfer_fails_validation(system):
    response = await system.transfer(1, 1, "10")
    assert response.status_code == 422
    assert response.json()["error_code"] == "SAME_ACCOUNT_TRANSFER"
    assert response.json()["transaction"]["status"] == "FAILED_VALIDATION"


async def test_unknown_account_is_reported_and_recorded(system):
    response = await system.transfer(1, 999, "10")
    assert response.status_code == 404
    body = response.json()
    assert body["error_code"] == "ACCOUNT_NOT_FOUND" and body["details"]["missing_account_ids"] == [999]
    assert body["transaction"]["status"] == "FAILED_VALIDATION"


@pytest.mark.parametrize("amount", ["0", "-10", "abc", "1.234", "1000000.01"])
async def test_malformed_amounts_are_rejected_and_not_persisted(system, amount):
    response = await system.transfer(1, 2, amount)
    assert response.status_code == 422 and response.json()["error_code"] == "VALIDATION_ERROR"
    assert (await system.transactions.get("/api/transactions")).json() == []


async def test_simulated_credit_failure_triggers_compensating_refund(system):
    response = await system.transfer(1, 2, "1000", headers={"X-Simulate-Failure": "credit"})
    assert response.status_code == 503
    body = response.json()
    assert body["error_code"] == "CREDIT_FAILED_COMPENSATED" and body["transaction"]["status"] == "FAILED_DOWNSTREAM"
    assert [hop["outcome"] for hop in body["service_trace"]][-2:] == ["SIMULATED_FAILURE", "OK"]
    assert "REFUND" in body["service_trace"][-1]["detail"]
    assert await system.balance(1) == Decimal("25000.00")  # debited, then refunded
    assert await system.balance(2) == Decimal("10000.00")


async def test_real_credit_failure_is_compensated(system):
    def fail_credit(request: httpx.Request):
        if request.url.path == f"/api/accounts/2{ADJUST_SUFFIX}":
            return httpx.Response(500, json={"error_code": "INTERNAL_ERROR", "message": "disk full"})
        return None

    system.network.fault = fail_credit
    response = await system.transfer(1, 2, "300")
    system.network.fault = None
    assert response.status_code == 503 and response.json()["error_code"] == "CREDIT_FAILED_COMPENSATED"
    assert await system.balance(1) == Decimal("25000.00")
    assert await system.balance(2) == Decimal("10000.00")


async def test_failed_compensation_is_flagged_for_manual_reconciliation(system):
    def fail_credit_and_refund(request: httpx.Request):
        if request.url.path.endswith(ADJUST_SUFFIX):
            operation = json.loads(request.content or b"{}").get("operation")
            if operation in ("CREDIT", "REFUND"):
                return httpx.ConnectError("account-service went away", request=request)
        return None

    system.network.fault = fail_credit_and_refund
    response = await system.transfer(1, 2, "1000")
    system.network.fault = None
    assert response.status_code == 500
    assert response.json()["error_code"] == "COMPENSATION_FAILED"
    assert response.json()["details"]["compensation"] == "REFUND_FAILED"
    assert await system.balance(1) == Decimal("24000.00")  # the ledger shows the open debit


async def test_fraud_service_down_means_no_transfer(system):
    system.network.stop("fraud-service")
    response = await system.transfer(1, 2, "100")
    assert response.status_code == 503
    body = response.json()
    assert body["error_code"] == "FRAUD_SERVICE_UNAVAILABLE" and body["transaction"]["status"] == "FAILED_DOWNSTREAM"
    assert body["service_trace"][-1]["outcome"] == "UNREACHABLE"
    assert await system.balance(1) == Decimal("25000.00")  # fail-closed


async def test_account_service_down_returns_503_and_is_recorded(system):
    system.network.stop("account-service")
    response = await system.transfer(1, 2, "100")
    system.network.start("account-service")
    assert response.status_code == 503 and response.json()["error_code"] == "ACCOUNT_SERVICE_UNAVAILABLE"
    history = (await system.transactions.get("/api/transactions")).json()
    assert history[0]["status"] == "FAILED_DOWNSTREAM"


async def test_unknown_fault_value_is_rejected(system):
    response = await system.transfer(1, 2, "10", headers={"X-Simulate-Failure": "everything"})
    assert response.status_code == 422 and response.json()["error_code"] == "UNKNOWN_FAULT"


async def test_deposit_and_withdrawal_are_recorded(system):
    deposit = await system.transactions.post("/api/transactions/deposit", json={"account_id": 2, "amount": "500"})
    assert deposit.status_code == 201 and deposit.json()["details"]["balance_after"] == "10500.00"
    withdrawal = await system.transactions.post("/api/transactions/withdraw", json={"account_id": 2, "amount": "20000"})
    assert withdrawal.status_code == 422
    assert withdrawal.json()["transaction"]["status"] == "FAILED_INSUFFICIENT_FUNDS"
    history = (await system.transactions.get("/api/transactions")).json()
    assert [(t["tx_type"], t["status"]) for t in history] == [
        ("WITHDRAWAL", "FAILED_INSUFFICIENT_FUNDS"), ("DEPOSIT", "COMPLETED"),
    ]


async def test_deposit_into_blacklisted_account_fails_validation(system):
    response = await system.transactions.post("/api/transactions/deposit", json={"account_id": 4, "amount": "5"})
    assert response.status_code == 422
    assert response.json()["error_code"] == "ACCOUNT_NOT_ACTIVE"
    assert response.json()["transaction"]["status"] == "FAILED_VALIDATION"


async def test_history_can_be_filtered_by_account(system):
    await system.transfer(1, 2, "10")
    await system.transfer(3, 1, "20")
    await system.transactions.post("/api/transactions/deposit", json={"account_id": 3, "amount": "5"})
    involving_two = (await system.transactions.get("/api/transactions", params={"account_id": 2})).json()
    assert len(involving_two) == 1 and involving_two[0]["to_account_id"] == 2
    assert len((await system.transactions.get("/api/transactions")).json()) == 3
