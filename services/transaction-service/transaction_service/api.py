"""HTTP API of the Transaction Service (interactive docs: Swagger UI at /docs)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from . import SERVICE_NAME, __version__
from .clients import AccountServiceClient, FraudServiceClient
from .errors import ServiceError, error_body
from .models import TransactionStatus
from .orchestrator import Outcome, TransactionOrchestrator
from .schemas import (
    CashRequest,
    TransactionDetailOut,
    TransactionFailure,
    TransactionOut,
    TransactionResult,
    TransferRequest,
)
from .tracing import ServiceTrace

FAILURES = {
    404: {"model": TransactionFailure, "description": "An account does not exist (stored as FAILED_VALIDATION)"},
    422: {"model": TransactionFailure, "description": "Fraud rejection, insufficient funds or invalid request"},
    503: {"model": TransactionFailure, "description": "A downstream microservice is unavailable (FAILED_DOWNSTREAM)"},
}

health_router = APIRouter(tags=["Health"])
router = APIRouter(prefix="/api/transactions", tags=["Transactions"])


# --------------------------------------------------------------------------- dependencies
def get_orchestrator(request: Request) -> TransactionOrchestrator:
    """Build the per-request orchestrator: one trace, one request id, shared HTTP connection pool."""
    state = request.app.state
    settings = state.settings
    caller = "API Gateway" if request.headers.get("x-forwarded-by") == "api-gateway" else "Client"
    trace = ServiceTrace(entry_source=caller, entry_action=f"{request.method} {request.url.path}")
    request_id = request.state.request_id
    accounts = AccountServiceClient(
        state.http, settings.account_service_url, trace, request_id,
        extra_headers={"X-Internal-Api-Key": settings.internal_api_key},
    )
    fraud = FraudServiceClient(state.http, settings.fraud_service_url, trace, request_id)
    return TransactionOrchestrator(state.repository, accounts, fraud, trace)


OrchestratorDep = Annotated[TransactionOrchestrator, Depends(get_orchestrator)]
SimulateFailureHeader = Annotated[
    str | None,
    Header(
        description=(
            "Demo-only fault injection. `credit` drops the CREDIT step so the saga's compensating "
            "refund can be observed. Honoured only when FAULT_INJECTION_ENABLED=true."
        )
    ),
]


def _wants_credit_failure(request: Request, header_value: str | None) -> bool:
    if not header_value:
        return False
    if header_value.strip().lower() != "credit":
        raise ServiceError(422, "UNKNOWN_FAULT", "X-Simulate-Failure only supports the value 'credit'")
    if not request.app.state.settings.fault_injection_enabled:
        raise ServiceError(403, "FAULT_INJECTION_DISABLED", "Fault injection is disabled on this deployment")
    return True


def to_response(outcome: Outcome, request: Request) -> JSONResponse:
    transaction = TransactionOut.model_validate(outcome.transaction).model_dump(mode="json")
    if outcome.succeeded:
        body = {"message": outcome.message, "transaction": transaction, "details": outcome.details}
    else:
        body = error_body(request, SERVICE_NAME, outcome.error_code or "UNKNOWN_ERROR", outcome.message, outcome.details)
        body["transaction"] = transaction
    body["service_trace"] = outcome.trace
    return JSONResponse(status_code=outcome.http_status, content=jsonable_encoder(body))


# --------------------------------------------------------------------------- health
@health_router.get("/health", summary="Liveness and database connectivity")
def health(request: Request) -> JSONResponse:
    engine: Engine = request.app.state.engine
    settings = request.app.state.settings
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database_up = True
    except Exception:  # noqa: BLE001 - any failure means the database is unusable
        database_up = False
    return JSONResponse(
        status_code=200 if database_up else 503,
        content={
            "status": "UP" if database_up else "DOWN",
            "service": SERVICE_NAME,
            "version": __version__,
            "database": {
                "status": "UP" if database_up else "DOWN",
                "engine": engine.url.get_backend_name(),
                "name": PurePath(engine.url.database or "").name,
            },
            "dependencies": {"account_service": settings.account_service_url, "fraud_service": settings.fraud_service_url},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )


# --------------------------------------------------------------------------- operations
@router.post(
    "/transfer",
    status_code=201,
    response_model=TransactionResult,
    responses=FAILURES,
    summary="Transfer money between two accounts (saga across Account + Fraud services)",
    description=(
        "Hops: **Gateway → Transaction Service → Account Service (GET ×2) → Fraud Service → "
        "Account Service (DEBIT, CREDIT)**. Every outcome is stored in transaction_db and the "
        "response contains the full `service_trace`."
    ),
)
async def transfer(
    payload: TransferRequest,
    request: Request,
    orchestrator: OrchestratorDep,
    x_simulate_failure: SimulateFailureHeader = None,
) -> JSONResponse:
    simulate = _wants_credit_failure(request, x_simulate_failure)
    return to_response(await orchestrator.transfer(payload, simulate_credit_failure=simulate), request)


@router.post(
    "/deposit", status_code=201, response_model=TransactionResult, responses=FAILURES,
    summary="Deposit money into an account (via the Account Service)",
)
async def deposit(payload: CashRequest, request: Request, orchestrator: OrchestratorDep) -> JSONResponse:
    return to_response(await orchestrator.deposit(payload), request)


@router.post(
    "/withdraw", status_code=201, response_model=TransactionResult, responses=FAILURES,
    summary="Withdraw money from an account (via the Account Service)",
)
async def withdraw(payload: CashRequest, request: Request, orchestrator: OrchestratorDep) -> JSONResponse:
    return to_response(await orchestrator.withdraw(payload), request)


# --------------------------------------------------------------------------- queries
@router.get("", response_model=list[TransactionDetailOut], summary="Transaction history, newest first")
async def list_transactions(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    status: Annotated[TransactionStatus | None, Query(description="Filter by status")] = None,
    account_id: Annotated[int | None, Query(gt=0, description="Source or destination account")] = None,
):
    return await request.app.state.repository.list_recent(limit, status, account_id)


@router.get(
    "/{reference_code}",
    response_model=TransactionDetailOut,
    responses={404: {"description": "Unknown reference"}},
    summary="One transaction including its stored service trace",
)
async def get_transaction(
    reference_code: Annotated[str, Path(pattern=r"^TX-\d{8}-[0-9A-F]{6}$", examples=["TX-20261216-3F9A1C"])],
    request: Request,
):
    transaction = await request.app.state.repository.get_by_reference(reference_code)
    if transaction is None:
        raise ServiceError(404, "TRANSACTION_NOT_FOUND", f"Transaction {reference_code} does not exist")
    return transaction
