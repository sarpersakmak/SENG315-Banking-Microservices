"""Persistence of transactions in transaction_db, the only database this service may touch.

The public methods are async: the blocking SQLAlchemy work runs in a worker
thread so the event loop keeps serving other requests during a saga.
"""

from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from .database import utc_now
from .models import Transaction, TransactionStatus


def new_reference_code() -> str:
    return f"TX-{utc_now():%Y%m%d}-{secrets.token_hex(3).upper()}"  # e.g. TX-20261216-3F9A1C


class TransactionRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    async def create_pending(self, **fields: Any) -> Transaction:
        return await run_in_threadpool(self._create_pending, fields)

    async def finalize(
        self,
        transaction_id: int,
        *,
        status: TransactionStatus,
        error_code: str | None,
        failure_reason: str | None,
        trace_log: list[dict[str, Any]],
    ) -> Transaction:
        return await run_in_threadpool(self._finalize, transaction_id, status, error_code, failure_reason, trace_log)

    async def list_recent(
        self, limit: int = 50, status: TransactionStatus | None = None, account_id: int | None = None
    ) -> list[Transaction]:
        return await run_in_threadpool(self._list_recent, limit, status, account_id)

    async def get_by_reference(self, reference_code: str) -> Transaction | None:
        return await run_in_threadpool(self._get_by_reference, reference_code)

    # ------------------------------------------------------------------ blocking implementations
    def _create_pending(self, fields: dict[str, Any]) -> Transaction:
        with self._session_factory() as session:
            for _ in range(5):
                transaction = Transaction(reference_code=new_reference_code(), status=TransactionStatus.PENDING, **fields)
                session.add(transaction)
                try:
                    session.commit()
                    return transaction
                except IntegrityError:  # reference collision: extremely unlikely, just retry
                    session.rollback()
        raise RuntimeError("Could not allocate a unique transaction reference")

    def _finalize(
        self,
        transaction_id: int,
        status: TransactionStatus,
        error_code: str | None,
        failure_reason: str | None,
        trace_log: list[dict[str, Any]],
    ) -> Transaction:
        with self._session_factory() as session:
            transaction = session.get_one(Transaction, transaction_id)
            transaction.status = status
            transaction.error_code = error_code
            transaction.failure_reason = failure_reason[:500] if failure_reason else None
            transaction.trace_log = trace_log
            transaction.completed_at = utc_now()
            session.commit()
            return transaction

    def _list_recent(self, limit: int, status: TransactionStatus | None, account_id: int | None) -> list[Transaction]:
        query = select(Transaction).order_by(Transaction.created_at.desc(), Transaction.id.desc()).limit(limit)
        if status is not None:
            query = query.where(Transaction.status == status)
        if account_id is not None:
            query = query.where(or_(Transaction.from_account_id == account_id, Transaction.to_account_id == account_id))
        with self._session_factory() as session:
            return list(session.scalars(query))

    def _get_by_reference(self, reference_code: str) -> Transaction | None:
        with self._session_factory() as session:
            return session.scalar(select(Transaction).where(Transaction.reference_code == reference_code))
