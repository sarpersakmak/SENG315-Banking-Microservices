"""HTTP API of the Fraud-Checking Service (interactive docs: Swagger UI at /docs)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from . import SERVICE_NAME, __version__, service
from .models import Decision
from .rules import FraudRuleEngine
from .schemas import FraudAuditLogOut, FraudEvaluationRequest, FraudRuleOut, FraudRulesOut


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_rule_engine(request: Request) -> FraudRuleEngine:
    return request.app.state.rule_engine


SessionDep = Annotated[Session, Depends(get_session)]
EngineDep = Annotated[FraudRuleEngine, Depends(get_rule_engine)]

health_router = APIRouter(tags=["Health"])
router = APIRouter(prefix="/api/fraud", tags=["Fraud checks"])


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


@router.post(
    "/evaluate",
    response_model=FraudAuditLogOut,
    summary="Evaluate a transfer against all fraud rules",
    description=(
        "Runs every rule, stores the decision in the audit log (fraud_db) and returns it. "
        "A REJECTED decision is still HTTP 200: the evaluation itself succeeded."
    ),
)
def evaluate(payload: FraudEvaluationRequest, request: Request, session: SessionDep, engine: EngineDep):
    window = request.app.state.settings.velocity_window_seconds
    return service.evaluate_transfer(session, engine, payload, window)


@router.get("/logs", response_model=list[FraudAuditLogOut], summary="Recent fraud decisions (newest first)")
def logs(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    decision: Annotated[Decision | None, Query(description="Only APPROVED or only REJECTED")] = None,
    account_id: Annotated[int | None, Query(gt=0, description="Source or destination account")] = None,
):
    return service.list_audit_logs(session, limit, decision, account_id)


@router.get("/rules", response_model=FraudRulesOut, summary="Active rules and thresholds")
def rules(request: Request, engine: EngineDep) -> FraudRulesOut:
    settings = request.app.state.settings
    return FraudRulesOut(
        amount_limit=settings.amount_limit,
        velocity_max_transfers=settings.velocity_max_transfers,
        velocity_window_seconds=settings.velocity_window_seconds,
        rules=[FraudRuleOut(code=r.code, risk_score=r.risk_score, description=r.description) for r in engine.rules],
    )
