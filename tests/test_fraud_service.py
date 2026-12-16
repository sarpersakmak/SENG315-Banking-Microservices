"""Fraud-Checking Service: every rule, rule combinations and the audit log in fraud_db."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from fraud_service.database import utc_now
from fraud_service.models import Decision, FraudAuditLog
from fraud_service.rules import TransferContext, build_rule_engine

pytestmark = pytest.mark.anyio


async def evaluate(system, **overrides):
    payload = {
        "transaction_ref": "TX-T-1",
        "from_account_id": 1,
        "to_account_id": 2,
        "amount": "1000.00",
        "from_account_status": "ACTIVE",
        "to_account_status": "ACTIVE",
    }
    payload.update(overrides)
    response = await system.fraud.post("/api/fraud/evaluate", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def test_normal_transfer_is_approved_and_audited(system):
    verdict = await evaluate(system)
    assert verdict["decision"] == "APPROVED" and verdict["reason"] == "ALL_CHECKS_PASSED"
    assert verdict["risk_score"] < 85 and verdict["triggered_rules"] == []
    logs = (await system.fraud.get("/api/fraud/logs")).json()
    assert logs[0]["transaction_ref"] == "TX-T-1" and logs[0]["decision"] == "APPROVED"


async def test_rule1_amount_above_50000_is_rejected(system):
    verdict = await evaluate(system, amount="50000.01")
    assert (verdict["decision"], verdict["reason"], verdict["risk_score"]) == ("REJECTED", "AMOUNT_EXCEEDS_50000_LIMIT", 90)


async def test_rule1_boundary_exactly_50000_is_approved(system):
    assert (await evaluate(system, amount="50000.00"))["decision"] == "APPROVED"


async def test_rule2_fourth_transfer_within_60_seconds_is_rejected(system):
    verdicts = [await evaluate(system, transaction_ref=f"TX-V-{i}") for i in range(4)]
    assert [v["decision"] for v in verdicts] == ["APPROVED", "APPROVED", "APPROVED", "REJECTED"]
    assert verdicts[-1]["reason"] == "VELOCITY_LIMIT_EXCEEDED" and verdicts[-1]["risk_score"] == 85
    assert verdicts[-1]["recent_transfer_count"] == 3


async def test_rule2_counts_only_the_same_source_account(system):
    for i in range(3):
        await evaluate(system, transaction_ref=f"TX-A-{i}")
    assert (await evaluate(system, transaction_ref="TX-B-1", from_account_id=2, to_account_id=1))["decision"] == "APPROVED"


async def test_rule2_ignores_transfers_older_than_the_window(system):
    two_minutes_ago = utc_now() - timedelta(seconds=120)
    with system.fraud_app.state.session_factory() as session:
        for i in range(3):
            session.add(
                FraudAuditLog(
                    transaction_ref=f"TX-OLD-{i}", from_account_id=1, to_account_id=2, amount=Decimal("10"),
                    decision=Decision.APPROVED, risk_score=5, reason="ALL_CHECKS_PASSED", message="old",
                    triggered_rules=[], recent_transfer_count=0, checked_at=two_minutes_ago,
                )
            )
        session.commit()
    verdict = await evaluate(system)
    assert verdict["decision"] == "APPROVED" and verdict["recent_transfer_count"] == 0


async def test_rule2_rejected_attempts_do_not_count_as_transfers(system):
    for i in range(3):
        await evaluate(system, transaction_ref=f"TX-R-{i}", amount="90000")
    assert (await evaluate(system, transaction_ref="TX-R-OK"))["decision"] == "APPROVED"


@pytest.mark.parametrize(
    ("source_status", "destination_status"),
    [("BLACKLISTED", "ACTIVE"), ("ACTIVE", "BLACKLISTED"), ("FROZEN", "ACTIVE"), ("ACTIVE", "FROZEN")],
)
async def test_rule3_blacklisted_or_frozen_accounts_are_rejected(system, source_status, destination_status):
    verdict = await evaluate(system, from_account_status=source_status, to_account_status=destination_status)
    assert (verdict["decision"], verdict["reason"], verdict["risk_score"]) == (
        "REJECTED", "BLACKLISTED_OR_FROZEN_ACCOUNT", 95,
    )


@pytest.mark.parametrize("amount", ["0", "-250.00"])
async def test_rule4_non_positive_amounts_are_rejected(system, amount):
    verdict = await evaluate(system, amount=amount)
    assert (verdict["decision"], verdict["reason"], verdict["risk_score"]) == ("REJECTED", "INVALID_AMOUNT", 100)


async def test_all_triggered_rules_are_reported_and_highest_risk_wins(system):
    verdict = await evaluate(system, amount="75000", to_account_status="BLACKLISTED")
    assert verdict["reason"] == "BLACKLISTED_OR_FROZEN_ACCOUNT"
    assert set(verdict["triggered_rules"]) == {"BLACKLISTED_OR_FROZEN_ACCOUNT", "AMOUNT_EXCEEDS_50000_LIMIT"}


async def test_logs_are_newest_first_and_filterable(system):
    await evaluate(system, transaction_ref="TX-L-OK")
    await evaluate(system, transaction_ref="TX-L-BAD", amount="60000")
    everything = (await system.fraud.get("/api/fraud/logs")).json()
    assert [log["transaction_ref"] for log in everything] == ["TX-L-BAD", "TX-L-OK"]
    rejected = (await system.fraud.get("/api/fraud/logs", params={"decision": "REJECTED"})).json()
    assert [log["transaction_ref"] for log in rejected] == ["TX-L-BAD"]


async def test_rules_endpoint_exposes_the_thresholds(system):
    body = (await system.fraud.get("/api/fraud/rules")).json()
    assert (body["amount_limit"], body["velocity_max_transfers"], body["velocity_window_seconds"]) == ("50000", 3, 60)
    assert [rule["code"] for rule in body["rules"]] == [
        "INVALID_AMOUNT", "BLACKLISTED_OR_FROZEN_ACCOUNT", "AMOUNT_EXCEEDS_50000_LIMIT", "VELOCITY_LIMIT_EXCEEDED",
    ]


async def test_malformed_request_is_a_validation_error_not_a_decision(system):
    response = await system.fraud.post("/api/fraud/evaluate", json={"transaction_ref": "TX-1", "amount": "abc"})
    assert response.status_code == 422 and response.json()["error_code"] == "VALIDATION_ERROR"
    assert (await system.fraud.get("/api/fraud/logs")).json() == []


def test_rule_engine_is_pure_and_deterministic():
    engine = build_rule_engine(Decimal("50000"), 3, 60)
    context = TransferContext(Decimal("100"), "ACTIVE", "ACTIVE", recent_transfer_count=0)
    assert engine.evaluate(context) == engine.evaluate(context)
    assert engine.evaluate(context).decision == "APPROVED"
    burst = TransferContext(Decimal("100"), "ACTIVE", "ACTIVE", recent_transfer_count=3)
    assert engine.evaluate(burst).reason == "VELOCITY_LIMIT_EXCEEDED"
