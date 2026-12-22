"""Account Service: CRUD, input validation, balance rules, locking and idempotency."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest

from account_service.validators import build_tr_iban, is_valid_iban, is_valid_tckn, mask_national_id
from support import INTERNAL_KEY, AccountSettings, create_account_app, running, sqlite_url

pytestmark = pytest.mark.anyio

INTERNAL_HEADERS = {"X-Internal-Api-Key": INTERNAL_KEY}
ADJUST = "/api/accounts/1/internal-transfer-adjust"


async def test_health_reports_database_up(system):
    response = await system.accounts.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "UP" and body["service"] == "account-service"
    assert body["database"] == {"status": "UP", "engine": "sqlite", "name": "account.db"}


async def test_demo_accounts_are_seeded_on_first_startup(system):
    accounts = (await system.accounts.get("/api/accounts")).json()
    assert [a["owner_name"] for a in accounts] == ["Deniz Cantürk", "Alperen Sarıerikli", "Elif Kurtaran Özbudak", "Elif Ünal Çayır"]
    assert [a["balance"] for a in accounts] == ["25000.00", "10000.00", "150000.00", "7500.00"]
    assert [a["status"] for a in accounts] == ["ACTIVE", "ACTIVE", "ACTIVE", "BLACKLISTED"]
    assert all(is_valid_iban(a["account_number"]) for a in accounts)


async def test_seeding_happens_only_once(tmp_path):
    settings = AccountSettings(database_url=sqlite_url(tmp_path, "account"))
    for _ in range(3):  # three restarts of the same service against the same database
        app = create_account_app(settings)
        async with running(app):
            pass
    async with running(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://a") as client:
        assert len((await client.get("/api/accounts")).json()) == 4


async def test_open_account_with_initial_deposit(system):
    response = await system.accounts.post(
        "/api/accounts", json={"owner_name": "  Zeynep   Arslan ", "national_id": "47261983000", "initial_deposit": "5000.50"}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["owner_name"] == "Zeynep Arslan"
    assert body["balance"] == "5000.50" and body["currency"] == "TRY" and body["status"] == "ACTIVE"
    assert body["account_number"].startswith("TR") and len(body["account_number"]) == 26
    assert is_valid_iban(body["account_number"])
    assert body["national_id_masked"] == "47*******00"
    assert "national_id" not in body  # the full national ID never leaves the service


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"owner_name": "Zeynep Arslan", "national_id": "12345678901"}, "national_id"),  # wrong check digits
        ({"owner_name": "Zeynep Arslan", "national_id": "0123456789"}, "national_id"),  # 10 digits
        ({"owner_name": "R2-D2", "national_id": "47261983000"}, "owner_name"),  # digits in a name
        ({"owner_name": "Zeynep Arslan", "national_id": "47261983000", "initial_deposit": "-1"}, "initial_deposit"),
        ({"owner_name": "Zeynep Arslan", "national_id": "47261983000", "initial_deposit": "9.999"}, "initial_deposit"),
    ],
)
async def test_open_account_rejects_invalid_input(system, payload, field):
    response = await system.accounts.post("/api/accounts", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert field in [error["field"] for error in body["details"]["errors"]]


async def test_unknown_account_returns_404_error_envelope(system):
    response = await system.accounts.get("/api/accounts/999")
    assert response.status_code == 404
    body = response.json()
    assert body["error_code"] == "ACCOUNT_NOT_FOUND" and body["service"] == "account-service"
    assert body["request_id"] == response.headers["x-request-id"]


async def test_list_accounts_can_filter_by_status(system):
    response = await system.accounts.get("/api/accounts", params={"status": "BLACKLISTED"})
    assert [a["id"] for a in response.json()] == [4]


async def test_deposit_and_withdraw_update_the_balance(system):
    deposit = await system.accounts.post("/api/accounts/2/deposit", json={"amount": "250.25"})
    assert deposit.status_code == 200
    assert (deposit.json()["balance_before"], deposit.json()["balance_after"]) == ("10000.00", "10250.25")
    withdrawal = await system.accounts.post("/api/accounts/2/withdraw", json={"amount": 250.25})
    assert withdrawal.status_code == 200 and withdrawal.json()["entry_type"] == "WITHDRAWAL"
    assert await system.balance(2) == Decimal("10000.00")


async def test_withdrawal_above_balance_is_rejected_and_balance_unchanged(system):
    response = await system.accounts.post("/api/accounts/2/withdraw", json={"amount": "10000.01"})
    assert response.status_code == 422
    assert response.json()["error_code"] == "INSUFFICIENT_FUNDS"
    assert response.json()["details"]["available_balance"] == "10000.00"
    assert await system.balance(2) == Decimal("10000.00")


async def test_blacklisted_account_cannot_deposit_or_withdraw(system):
    for operation in ("deposit", "withdraw"):
        response = await system.accounts.post(f"/api/accounts/4/{operation}", json={"amount": "10"})
        assert response.status_code == 422 and response.json()["error_code"] == "ACCOUNT_NOT_ACTIVE"


@pytest.mark.parametrize("amount", ["0", "-5", "1000000.01", "1.001", "ten"])
async def test_invalid_amounts_are_rejected(system, amount):
    response = await system.accounts.post("/api/accounts/1/deposit", json={"amount": amount})
    assert response.status_code == 422 and response.json()["error_code"] == "VALIDATION_ERROR"


async def test_account_can_be_frozen_and_reactivated(system):
    frozen = await system.accounts.patch("/api/accounts/1/status", json={"status": "FROZEN", "reason": "test"})
    assert frozen.status_code == 200 and frozen.json()["status"] == "FROZEN"
    blocked = await system.accounts.post("/api/accounts/1/withdraw", json={"amount": "1"})
    assert blocked.json()["error_code"] == "ACCOUNT_NOT_ACTIVE"
    active = await system.accounts.patch("/api/accounts/1/status", json={"status": "ACTIVE"})
    assert active.json()["status"] == "ACTIVE"


async def test_unknown_status_value_is_rejected(system):
    response = await system.accounts.patch("/api/accounts/1/status", json={"status": "CLOSED"})
    assert response.status_code == 422


async def test_internal_adjust_requires_the_internal_api_key(system):
    payload = {"operation": "DEBIT", "amount": "100", "transaction_ref": "TX-TEST-1"}
    assert (await system.accounts.post(ADJUST, json=payload)).status_code == 401
    wrong = await system.accounts.post(ADJUST, json=payload, headers={"X-Internal-Api-Key": "guess"})
    assert wrong.status_code == 401 and wrong.json()["error_code"] == "INTERNAL_AUTH_REQUIRED"
    assert await system.balance(1) == Decimal("25000.00")


async def test_internal_adjust_is_idempotent_per_reference(system):
    payload = {"operation": "DEBIT", "amount": "100", "transaction_ref": "TX-TEST-2"}
    first = await system.accounts.post(ADJUST, json=payload, headers=INTERNAL_HEADERS)
    retry = await system.accounts.post(ADJUST, json=payload, headers=INTERNAL_HEADERS)
    assert first.json()["idempotent_replay"] is False and retry.json()["idempotent_replay"] is True
    assert first.json()["balance_after"] == retry.json()["balance_after"] == "24900.00"
    assert await system.balance(1) == Decimal("24900.00")  # debited exactly once


async def test_refund_must_match_an_earlier_debit(system):
    refund = {"operation": "REFUND", "amount": "100", "transaction_ref": "TX-TEST-3"}
    rejected = await system.accounts.post(ADJUST, json=refund, headers=INTERNAL_HEADERS)
    assert rejected.status_code == 422 and rejected.json()["error_code"] == "REFUND_WITHOUT_MATCHING_DEBIT"
    debit = {**refund, "operation": "DEBIT"}
    await system.accounts.post(ADJUST, json=debit, headers=INTERNAL_HEADERS)
    accepted = await system.accounts.post(ADJUST, json=refund, headers=INTERNAL_HEADERS)
    assert accepted.status_code == 200 and accepted.json()["balance_after"] == "25000.00"


async def test_concurrent_withdrawals_never_overdraw(system):
    async def withdraw() -> httpx.Response:
        return await system.accounts.post("/api/accounts/2/withdraw", json={"amount": "3000"})

    responses = await asyncio.gather(*(withdraw() for _ in range(8)))
    assert sum(r.status_code == 200 for r in responses) == 3  # 3 x 3000 fits into 10000, a 4th does not
    assert all(r.json()["error_code"] == "INSUFFICIENT_FUNDS" for r in responses if r.status_code != 200)
    assert await system.balance(2) == Decimal("1000.00")


def test_iban_and_national_id_helpers():
    iban = build_tr_iban("00315", "1000000000000001")
    assert iban == "TR800031501000000000000001"
    assert is_valid_iban(iban) and not is_valid_iban(iban[:-1] + "2")
    assert is_valid_tckn("10000000146") and not is_valid_tckn("10000000147") and not is_valid_tckn("01234567890")
    assert mask_national_id("10000000146") == "10*******46"
