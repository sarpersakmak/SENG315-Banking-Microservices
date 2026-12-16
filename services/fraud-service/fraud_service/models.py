"""ORM models of fraud_db, owned exclusively by the Fraud-Checking Service."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Enum, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base, Money, UTCDateTime, utc_now


class Decision(enum.StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class FraudAuditLog(Base):
    """One row per evaluation. The velocity rule queries this table for recent approvals."""

    __tablename__ = "fraud_audit_logs"
    __table_args__ = (Index("ix_fraud_velocity_lookup", "from_account_id", "decision", "checked_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_ref: Mapped[str] = mapped_column(String(64), index=True)
    from_account_id: Mapped[int] = mapped_column(Integer)
    to_account_id: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Money())
    decision: Mapped[Decision] = mapped_column(Enum(Decision, native_enum=False, length=16))
    risk_score: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(255))
    triggered_rules: Mapped[list[str]] = mapped_column(JSON, default=list)
    recent_transfer_count: Mapped[int] = mapped_column(Integer, default=0)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, index=True)
