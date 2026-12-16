"""Orchestration-based Saga for transfers, plus deposits and withdrawals.

    Step 1  local    validate the request (source != destination)
    Step 2  Account  GET source and destination in parallel (exist? enough balance?)
    Step 3  Fraud    POST /api/fraud/evaluate (fail-closed: no fraud check, no transfer)
    Step 4  Account  DEBIT the source account
    Step 5  Account  CREDIT the destination account
                     if step 5 fails, REFUND the source (compensating transaction)

The Transaction Service never touches account_db or fraud_db. It only talks to
the services that own that data, over REST, and stores its own record in transaction_db.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .clients import AccountServiceClient, DownstreamResult, DownstreamUnavailableError, FraudServiceClient
from .models import Transaction, TransactionStatus, TransactionType
from .repository import TransactionRepository
from .schemas import CashRequest, TransferRequest
from .tracing import ServiceTrace

logger = logging.getLogger("transaction-service")


@dataclass
class Outcome:
    http_status: int
    transaction: Transaction
    message: str
    error_code: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.error_code is None


class TransactionOrchestrator:
    def __init__(
        self,
        repository: TransactionRepository,
        accounts: AccountServiceClient,
        fraud: FraudServiceClient,
        trace: ServiceTrace,
    ) -> None:
        self._repository = repository
        self._accounts = accounts
        self._fraud = fraud
        self._trace = trace

    # ------------------------------------------------------------------ transfer saga
    async def transfer(self, request: TransferRequest, *, simulate_credit_failure: bool = False) -> Outcome:
        tx = await self._repository.create_pending(
            tx_type=TransactionType.TRANSFER,
            from_account_id=request.from_account_id,
            to_account_id=request.to_account_id,
            amount=request.amount,
            description=request.description,
        )

        # Step 1: local validation
        if request.from_account_id == request.to_account_id:
            return await self._finish(
                tx, 422, TransactionStatus.FAILED_VALIDATION, "SAME_ACCOUNT_TRANSFER",
                "Source and destination accounts must be different",
            )

        # Step 2: Account Service, both accounts loaded in parallel
        results = await asyncio.gather(
            self._accounts.get_account(request.from_account_id),
            self._accounts.get_account(request.to_account_id),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, DownstreamUnavailableError):
                return await self._unavailable(tx, result, "No money was moved.")
            if isinstance(result, BaseException):
                raise result
        source, destination = results
        missing = [
            account_id
            for account_id, account in ((request.from_account_id, source), (request.to_account_id, destination))
            if account is None
        ]
        if missing:
            return await self._finish(
                tx, 404, TransactionStatus.FAILED_VALIDATION, "ACCOUNT_NOT_FOUND",
                f"Account(s) not found: {', '.join(map(str, missing))}", {"missing_account_ids": missing},
            )
        if Decimal(source["balance"]) < request.amount:
            return await self._finish(
                tx, 422, TransactionStatus.FAILED_INSUFFICIENT_FUNDS, "INSUFFICIENT_FUNDS",
                f"Account {source['id']} has {source['balance']} TRY but {request.amount} TRY was requested",
                {"account_id": source["id"], "available_balance": source["balance"], "requested_amount": str(request.amount)},
            )

        # Step 3: Fraud-Checking Service (fail-closed)
        try:
            verdict = await self._fraud.evaluate(
                transaction_ref=tx.reference_code, source=source, destination=destination, amount=request.amount
            )
        except DownstreamUnavailableError as exc:
            return await self._unavailable(tx, exc, "Transfers are never executed without a fraud check.")
        if not verdict.ok:
            return await self._finish(
                tx, 503, TransactionStatus.FAILED_DOWNSTREAM, "FRAUD_SERVICE_ERROR",
                f"Fraud-Checking Service answered HTTP {verdict.status_code}: {verdict.message}",
            )
        if verdict.body.get("decision") != "APPROVED":
            return await self._finish(
                tx, 422, TransactionStatus.REJECTED_FRAUD, "FRAUD_REJECTED",
                f"Transfer rejected by the Fraud-Checking Service: {verdict.body.get('reason')}",
                {
                    "reason": verdict.body.get("reason"),
                    "risk_score": verdict.body.get("risk_score"),
                    "triggered_rules": verdict.body.get("triggered_rules", []),
                    "fraud_message": verdict.body.get("message"),
                    "fraud_audit_id": verdict.body.get("id"),
                },
            )

        # Step 4: DEBIT the source account
        try:
            debit = await self._accounts.adjust(request.from_account_id, "DEBIT", request.amount, tx.reference_code)
        except DownstreamUnavailableError as exc:
            return await self._unavailable(
                tx, exc, f"The debit outcome is unknown; reconcile reference {tx.reference_code} in the account ledger."
            )
        if not debit.ok:
            return await self._account_rejection(tx, debit)

        # Step 5: CREDIT the destination account, compensating on failure
        credit_failure = await self._credit(request, tx.reference_code, simulate_credit_failure)
        if credit_failure is not None:
            return await self._compensate(tx, request, credit_failure)

        return await self._finish(
            tx, 201, TransactionStatus.COMPLETED, None,
            f"Transferred {request.amount} TRY from account {request.from_account_id} to account {request.to_account_id}",
            {"source_balance_after": debit.body.get("balance_after")},
        )

    async def _credit(self, request: TransferRequest, reference: str, simulate_failure: bool) -> str | None:
        """Return None if the destination was credited, otherwise a short failure reason."""
        if simulate_failure:
            hop = self._trace.start("Account Service", f"POST /api/accounts/{request.to_account_id}/internal-transfer-adjust")
            hop.finish(None, "SIMULATED_FAILURE", f"CREDIT {request.amount} TRY dropped by fault injection")
            return "simulated credit failure (fault injection)"
        try:
            credit = await self._accounts.adjust(request.to_account_id, "CREDIT", request.amount, reference)
        except DownstreamUnavailableError as exc:
            return f"{exc.service} {exc.reason}"
        return None if credit.ok else f"{credit.error_code}: {credit.message}"

    async def _compensate(self, tx: Transaction, request: TransferRequest, credit_failure: str) -> Outcome:
        """Compensating transaction: give the debited money back to the source account."""
        try:
            refund = await self._accounts.adjust(request.from_account_id, "REFUND", request.amount, tx.reference_code)
            refunded = refund.ok
        except DownstreamUnavailableError:
            refunded = False
        if refunded:
            return await self._finish(
                tx, 503, TransactionStatus.FAILED_DOWNSTREAM, "CREDIT_FAILED_COMPENSATED",
                f"Crediting account {request.to_account_id} failed ({credit_failure}); "
                "the debit was reversed by a compensating refund",
                {"compensation": "REFUND_COMPLETED", "credit_failure": credit_failure},
            )
        logger.error("Saga %s: credit AND refund failed, manual reconciliation required", tx.reference_code)
        return await self._finish(
            tx, 500, TransactionStatus.FAILED_DOWNSTREAM, "COMPENSATION_FAILED",
            "Crediting failed and the compensating refund could not be applied; manual reconciliation required",
            {"compensation": "REFUND_FAILED", "credit_failure": credit_failure},
        )

    # ------------------------------------------------------------------ deposit / withdrawal
    async def deposit(self, request: CashRequest) -> Outcome:
        return await self._cash_operation(TransactionType.DEPOSIT, request)

    async def withdraw(self, request: CashRequest) -> Outcome:
        return await self._cash_operation(TransactionType.WITHDRAWAL, request)

    async def _cash_operation(self, tx_type: TransactionType, request: CashRequest) -> Outcome:
        is_deposit = tx_type is TransactionType.DEPOSIT
        tx = await self._repository.create_pending(
            tx_type=tx_type,
            from_account_id=None if is_deposit else request.account_id,
            to_account_id=request.account_id if is_deposit else None,
            amount=request.amount,
            description=request.description,
        )
        call = self._accounts.deposit if is_deposit else self._accounts.withdraw
        try:
            result = await call(request.account_id, request.amount, tx.reference_code)
        except DownstreamUnavailableError as exc:
            return await self._unavailable(tx, exc, "The operation was not confirmed by the Account Service.")
        if not result.ok:
            return await self._account_rejection(tx, result)
        verb, preposition = ("Deposited", "into") if is_deposit else ("Withdrew", "from")
        return await self._finish(
            tx, 201, TransactionStatus.COMPLETED, None,
            f"{verb} {request.amount} TRY {preposition} account {request.account_id}",
            {"balance_after": result.body.get("balance_after")},
        )

    # ------------------------------------------------------------------ outcomes
    async def _account_rejection(self, tx: Transaction, result: DownstreamResult) -> Outcome:
        status = (
            TransactionStatus.FAILED_INSUFFICIENT_FUNDS
            if result.error_code == "INSUFFICIENT_FUNDS"
            else TransactionStatus.FAILED_VALIDATION
        )
        http_status = 404 if result.status_code == 404 else 422
        details = result.body.get("details") if isinstance(result.body.get("details"), dict) else {}
        return await self._finish(
            tx, http_status, status, result.error_code, result.message or "Rejected by the Account Service", details
        )

    async def _unavailable(self, tx: Transaction, exc: DownstreamUnavailableError, note: str) -> Outcome:
        error_code = exc.service.upper().replace(" ", "_") + "_UNAVAILABLE"  # e.g. FRAUD_SERVICE_UNAVAILABLE
        return await self._finish(
            tx, 503, TransactionStatus.FAILED_DOWNSTREAM, error_code,
            f"{exc.service} is unavailable ({exc.reason}). {note}",
            {"service": exc.service, "reason": exc.reason},
        )

    async def _finish(
        self,
        tx: Transaction,
        http_status: int,
        status: TransactionStatus,
        error_code: str | None,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> Outcome:
        self._trace.entry.finish(http_status, str(status), message)
        trace = self._trace.to_list()
        saved = await self._repository.finalize(
            tx.id,
            status=status,
            error_code=error_code,
            failure_reason=message if error_code else None,
            trace_log=trace,
        )
        if error_code:
            logger.warning("%s %s -> %s (%s)", saved.tx_type, saved.reference_code, status, error_code)
        else:
            logger.info("%s %s -> %s", saved.tx_type, saved.reference_code, status)
        return Outcome(http_status, saved, message, error_code, details or {}, trace)
