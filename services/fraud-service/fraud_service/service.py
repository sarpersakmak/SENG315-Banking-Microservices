"""Use cases of the Fraud-Checking Service: evaluate a transfer, read the audit log."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .database import utc_now
from .models import Decision, FraudAuditLog
from .rules import FraudRuleEngine, TransferContext
from .schemas import FraudEvaluationRequest

logger = logging.getLogger("fraud-service")


def count_recent_approvals(session: Session, account_id: int, since: datetime) -> int:
    """Velocity input: approved transfers from `account_id` since `since` (read from fraud_db)."""
    return session.scalar(
        select(func.count(FraudAuditLog.id)).where(
            FraudAuditLog.from_account_id == account_id,
            FraudAuditLog.decision == Decision.APPROVED,
            FraudAuditLog.checked_at >= since,
        )
    ) or 0


def evaluate_transfer(
    session: Session,
    engine: FraudRuleEngine,
    request: FraudEvaluationRequest,
    window_seconds: int,
    now: datetime | None = None,
) -> FraudAuditLog:
    now = now or utc_now()
    recent = count_recent_approvals(session, request.from_account_id, now - timedelta(seconds=window_seconds))
    verdict = engine.evaluate(
        TransferContext(
            amount=request.amount,
            from_account_status=request.from_account_status,
            to_account_status=request.to_account_status,
            recent_transfer_count=recent,
        )
    )
    entry = FraudAuditLog(
        transaction_ref=request.transaction_ref,
        from_account_id=request.from_account_id,
        to_account_id=request.to_account_id,
        amount=request.amount,
        decision=Decision(verdict.decision),
        risk_score=verdict.risk_score,
        reason=verdict.reason,
        message=verdict.message[:255],
        triggered_rules=list(verdict.triggered_rules),
        recent_transfer_count=recent,
        checked_at=now,
    )
    session.add(entry)
    session.commit()
    logger.info(
        "Fraud check %s: %s (risk %d, %s)", request.transaction_ref, verdict.decision, verdict.risk_score, verdict.reason
    )
    return entry


def list_audit_logs(
    session: Session, limit: int = 50, decision: Decision | None = None, account_id: int | None = None
) -> list[FraudAuditLog]:
    query = select(FraudAuditLog).order_by(FraudAuditLog.checked_at.desc(), FraudAuditLog.id.desc()).limit(limit)
    if decision is not None:
        query = query.where(FraudAuditLog.decision == decision)
    if account_id is not None:
        query = query.where(or_(FraudAuditLog.from_account_id == account_id, FraudAuditLog.to_account_id == account_id))
    return list(session.scalars(query))
