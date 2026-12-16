"""ORM models of account_db, owned exclusively by the Account Service."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Enum, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base, Money, UTCDateTime, utc_now
from .validators import mask_national_id


class AccountStatus(enum.StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    BLACKLISTED = "BLACKLISTED"


class LedgerEntryType(enum.StrEnum):
    OPENING_DEPOSIT = "OPENING_DEPOSIT"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    TRANSFER_DEBIT = "TRANSFER_DEBIT"
    TRANSFER_CREDIT = "TRANSFER_CREDIT"
    TRANSFER_REFUND = "TRANSFER_REFUND"  # compensating entry of the transfer saga

    @property
    def is_debit(self) -> bool:
        return self in (LedgerEntryType.WITHDRAWAL, LedgerEntryType.TRANSFER_DEBIT)


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_number: Mapped[str] = mapped_column(String(34), unique=True, index=True)
    owner_name: Mapped[str] = mapped_column(String(100))
    national_id: Mapped[str] = mapped_column(String(11), index=True)
    balance: Mapped[Decimal] = mapped_column(Money(), default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(3), default="TRY")
    status: Mapped[AccountStatus] = mapped_column(
        Enum(AccountStatus, native_enum=False, length=16), default=AccountStatus.ACTIVE, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    @property
    def national_id_masked(self) -> str:
        return mask_national_id(self.national_id)


class LedgerEntry(Base):
    """Append-only record of every balance change.

    The unique constraint doubles as an idempotency guard: the same
    (account, reference, entry type) can never be applied twice, even if the
    Transaction Service retries a call.
    """

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("account_id", "reference", "entry_type", name="uq_ledger_account_reference_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    reference: Mapped[str] = mapped_column(String(64), index=True)
    entry_type: Mapped[LedgerEntryType] = mapped_column(Enum(LedgerEntryType, native_enum=False, length=24))
    amount: Mapped[Decimal] = mapped_column(Money())
    balance_after: Mapped[Decimal] = mapped_column(Money())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
