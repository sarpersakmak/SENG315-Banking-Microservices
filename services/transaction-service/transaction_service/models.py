"""ORM models of transaction_db, owned exclusively by the Transaction Service."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Enum, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base, Money, UTCDateTime, utc_now


class TransactionType(enum.StrEnum):
    TRANSFER = "TRANSFER"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"


class TransactionStatus(enum.StrEnum):
    PENDING = "PENDING"  # saga started, not finished yet
    COMPLETED = "COMPLETED"
    REJECTED_FRAUD = "REJECTED_FRAUD"
    FAILED_INSUFFICIENT_FUNDS = "FAILED_INSUFFICIENT_FUNDS"
    FAILED_VALIDATION = "FAILED_VALIDATION"
    FAILED_DOWNSTREAM = "FAILED_DOWNSTREAM"


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    tx_type: Mapped[TransactionType] = mapped_column(Enum(TransactionType, native_enum=False, length=16))
    # Plain integers, deliberately NOT foreign keys: accounts live in another service's database.
    from_account_id: Mapped[int | None] = mapped_column(Integer, index=True)
    to_account_id: Mapped[int | None] = mapped_column(Integer, index=True)
    amount: Mapped[Decimal] = mapped_column(Money())
    currency: Mapped[str] = mapped_column(String(3), default="TRY")
    description: Mapped[str | None] = mapped_column(String(140))
    status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus, native_enum=False, length=32), default=TransactionStatus.PENDING, index=True
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    trace_log: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
