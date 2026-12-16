"""Business rules of the Account Service.

Framework-free: every function receives a SQLAlchemy Session, which keeps the
rules easy to test and independent of FastAPI.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .errors import ServiceError
from .models import Account, AccountStatus, LedgerEntry, LedgerEntryType
from .schemas import AccountCreate
from .validators import build_tr_iban, random_account_digits

logger = logging.getLogger("account-service")

TRANSFER_OPERATIONS = {
    "DEBIT": LedgerEntryType.TRANSFER_DEBIT,
    "CREDIT": LedgerEntryType.TRANSFER_CREDIT,
    "REFUND": LedgerEntryType.TRANSFER_REFUND,
}


@dataclass(frozen=True)
class BalanceChange:
    account: Account
    entry_type: LedgerEntryType
    amount: Decimal
    balance_before: Decimal
    balance_after: Decimal
    reference: str
    idempotent_replay: bool = False


# --------------------------------------------------------------------------- queries
def get_account(session: Session, account_id: int) -> Account:
    account = session.get(Account, account_id)
    if account is None:
        raise _not_found(account_id)
    return account


def list_accounts(session: Session, status: AccountStatus | None = None) -> list[Account]:
    query = select(Account).order_by(Account.id)
    if status is not None:
        query = query.where(Account.status == status)
    return list(session.scalars(query))


# --------------------------------------------------------------------------- commands
def open_account(session: Session, payload: AccountCreate, bank_code: str) -> Account:
    account = Account(
        account_number=_allocate_account_number(session, bank_code),
        owner_name=payload.owner_name,
        national_id=payload.national_id,
        balance=Decimal("0.00"),
        currency=payload.currency,
        status=AccountStatus.ACTIVE,
    )
    session.add(account)
    session.flush()  # assigns account.id
    if payload.initial_deposit > 0:
        apply_entry(session, account, LedgerEntryType.OPENING_DEPOSIT, payload.initial_deposit, f"OPEN-{account.id}")
    session.commit()
    logger.info("Opened account %s (%s) for %s", account.id, account.account_number, account.owner_name)
    return account


def change_status(session: Session, account_id: int, status: AccountStatus, reason: str | None = None) -> Account:
    account = _lock(session, account_id)
    previous = account.status
    account.status = status
    session.commit()
    logger.info("Account %s status %s -> %s (%s)", account_id, previous, status, reason or "no reason given")
    return account


def deposit(session: Session, account_id: int, amount: Decimal, reference: str | None = None) -> BalanceChange:
    return change_balance(session, account_id, LedgerEntryType.DEPOSIT, amount, reference or _new_reference("DEP"))


def withdraw(session: Session, account_id: int, amount: Decimal, reference: str | None = None) -> BalanceChange:
    return change_balance(session, account_id, LedgerEntryType.WITHDRAWAL, amount, reference or _new_reference("WDR"))


def adjust_for_transfer(
    session: Session, account_id: int, operation: str, amount: Decimal, transaction_ref: str
) -> BalanceChange:
    return change_balance(session, account_id, TRANSFER_OPERATIONS[operation], amount, transaction_ref)


def change_balance(
    session: Session, account_id: int, entry_type: LedgerEntryType, amount: Decimal, reference: str
) -> BalanceChange:
    """Apply one ledger entry atomically: lock row -> idempotency check -> rules -> update."""
    account = _lock(session, account_id)

    replay = _find_entry(session, account_id, reference, entry_type)
    if replay is not None:
        session.commit()  # release the lock: an operation is never applied twice
        delta = -replay.amount if entry_type.is_debit else replay.amount
        return BalanceChange(
            account, entry_type, replay.amount, replay.balance_after - delta, replay.balance_after, reference, True
        )

    _check_business_rules(session, account, entry_type, amount, reference)
    change = apply_entry(session, account, entry_type, amount, reference)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ServiceError(
            409,
            "DUPLICATE_OPERATION",
            f"{entry_type} with reference {reference} was applied by a concurrent request",
            {"reference": reference},
        ) from None
    return change


def apply_entry(
    session: Session, account: Account, entry_type: LedgerEntryType, amount: Decimal, reference: str
) -> BalanceChange:
    """Change the balance and append the matching ledger entry (caller commits)."""
    before = account.balance
    after = before - amount if entry_type.is_debit else before + amount
    account.balance = after
    session.add(
        LedgerEntry(account_id=account.id, reference=reference, entry_type=entry_type, amount=amount, balance_after=after)
    )
    session.flush()
    return BalanceChange(account, entry_type, amount, before, after, reference)


# --------------------------------------------------------------------------- helpers
def _check_business_rules(
    session: Session, account: Account, entry_type: LedgerEntryType, amount: Decimal, reference: str
) -> None:
    if entry_type is LedgerEntryType.TRANSFER_REFUND:
        debit = _find_entry(session, account.id, reference, LedgerEntryType.TRANSFER_DEBIT)
        if debit is None or debit.amount != amount:
            raise ServiceError(
                422,
                "REFUND_WITHOUT_MATCHING_DEBIT",
                "A refund can only reverse an earlier debit with the same reference and amount",
                {"account_id": account.id, "reference": reference},
            )
        return  # a compensating refund must succeed even if the account was frozen meanwhile

    if account.status != AccountStatus.ACTIVE:
        raise ServiceError(
            422,
            "ACCOUNT_NOT_ACTIVE",
            f"Account {account.id} is {account.status} and cannot be used for {entry_type}",
            {"account_id": account.id, "status": str(account.status)},
        )
    if entry_type.is_debit and account.balance < amount:
        raise ServiceError(
            422,
            "INSUFFICIENT_FUNDS",
            f"Account {account.id} has insufficient funds",
            {"account_id": account.id, "available_balance": str(account.balance), "requested_amount": str(amount)},
        )


def _lock(session: Session, account_id: int) -> Account:
    # SELECT ... FOR UPDATE on PostgreSQL; SQLite is serialized by BEGIN IMMEDIATE instead.
    account = session.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if account is None:
        raise _not_found(account_id)
    return account


def _find_entry(session: Session, account_id: int, reference: str, entry_type: LedgerEntryType) -> LedgerEntry | None:
    return session.scalar(
        select(LedgerEntry).where(
            LedgerEntry.account_id == account_id,
            LedgerEntry.reference == reference,
            LedgerEntry.entry_type == entry_type,
        )
    )


def _allocate_account_number(session: Session, bank_code: str) -> str:
    for _ in range(10):
        candidate = build_tr_iban(bank_code, random_account_digits())
        if session.scalar(select(Account.id).where(Account.account_number == candidate)) is None:
            return candidate
    raise ServiceError(500, "ACCOUNT_NUMBER_ALLOCATION_FAILED", "Could not allocate a unique account number")


def _new_reference(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


def _not_found(account_id: int) -> ServiceError:
    return ServiceError(404, "ACCOUNT_NOT_FOUND", f"Account {account_id} does not exist", {"account_id": account_id})
