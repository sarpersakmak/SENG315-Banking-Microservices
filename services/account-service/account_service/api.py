"""HTTP API of the Account Service (interactive docs: Swagger UI at /docs)."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from . import SERVICE_NAME, __version__, service
from .config import Settings
from .errors import ServiceError
from .models import AccountStatus
from .schemas import (
    AccountCreate,
    AccountOut,
    AmountRequest,
    BalanceChangeOut,
    StatusChangeRequest,
    TransferAdjustRequest,
)


# --------------------------------------------------------------------------- dependencies
def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def require_internal_key(
    request: Request,
    x_internal_api_key: Annotated[str | None, Header(description="Service-to-service shared secret")] = None,
) -> None:
    expected = request.app.state.settings.internal_api_key
    if not x_internal_api_key or not secrets.compare_digest(x_internal_api_key, expected):
        raise ServiceError(401, "INTERNAL_AUTH_REQUIRED", "This endpoint is reserved for service-to-service calls")


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
AccountId = Annotated[int, Path(gt=0, description="Numeric account identifier")]

NOT_FOUND = {404: {"description": "Account not found"}}
UNPROCESSABLE = {422: {"description": "Validation error or business-rule violation"}}

health_router = APIRouter(tags=["Health"])
router = APIRouter(prefix="/api/accounts", tags=["Accounts"])
internal_router = APIRouter(prefix="/api/accounts", tags=["Internal (service-to-service)"])


# --------------------------------------------------------------------------- health
@health_router.get("/health", summary="Liveness and database connectivity")
def health(request: Request) -> JSONResponse:
    engine: Engine = request.app.state.engine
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
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )


# --------------------------------------------------------------------------- public API
@router.post("", response_model=AccountOut, status_code=201, summary="Open a new bank account", responses=UNPROCESSABLE)
def open_account(payload: AccountCreate, session: SessionDep, settings: SettingsDep):
    return service.open_account(session, payload, settings.bank_code)


@router.get("", response_model=list[AccountOut], summary="List all accounts")
def list_accounts(
    session: SessionDep,
    status: Annotated[AccountStatus | None, Query(description="Only return accounts with this status")] = None,
):
    return service.list_accounts(session, status)


@router.get("/{account_id}", response_model=AccountOut, summary="Get account details and balance", responses=NOT_FOUND)
def get_account(account_id: AccountId, session: SessionDep):
    return service.get_account(session, account_id)


@router.post(
    "/{account_id}/deposit",
    response_model=BalanceChangeOut,
    summary="Deposit funds into an ACTIVE account",
    responses={**NOT_FOUND, **UNPROCESSABLE},
)
def deposit(account_id: AccountId, payload: AmountRequest, session: SessionDep):
    return service.deposit(session, account_id, payload.amount, payload.reference)


@router.post(
    "/{account_id}/withdraw",
    response_model=BalanceChangeOut,
    summary="Withdraw funds (requires ACTIVE status and sufficient balance)",
    responses={**NOT_FOUND, **UNPROCESSABLE},
)
def withdraw(account_id: AccountId, payload: AmountRequest, session: SessionDep):
    return service.withdraw(session, account_id, payload.amount, payload.reference)


@router.patch(
    "/{account_id}/status",
    response_model=AccountOut,
    summary="Change the account status (ACTIVE / FROZEN / BLACKLISTED)",
    responses={**NOT_FOUND, **UNPROCESSABLE},
)
def change_status(account_id: AccountId, payload: StatusChangeRequest, session: SessionDep):
    return service.change_status(session, account_id, payload.status, payload.reason)


# --------------------------------------------------------------------------- internal API
@internal_router.post(
    "/{account_id}/internal-transfer-adjust",
    response_model=BalanceChangeOut,
    summary="Atomic DEBIT / CREDIT / REFUND step of a transfer (Transaction Service only)",
    description=(
        "Called by the Transaction Service while it orchestrates a transfer. Requires the "
        "`X-Internal-Api-Key` header and is **not** routed by the API Gateway. Idempotent per "
        "(account, transaction_ref, operation): retries never move money twice."
    ),
    dependencies=[Depends(require_internal_key)],
    responses={401: {"description": "Missing or wrong internal API key"}, **NOT_FOUND, **UNPROCESSABLE},
)
def internal_transfer_adjust(account_id: AccountId, payload: TransferAdjustRequest, session: SessionDep):
    return service.adjust_for_transfer(session, account_id, payload.operation, payload.amount, payload.transaction_ref)
