"""Application factory of the Transaction Service (uvicorn entry point: transaction_service.main:app)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from . import SERVICE_NAME, __version__
from .api import health_router, router
from .config import Settings
from .database import create_db_engine, create_session_factory, describe_database, prepare_storage
from .errors import install_error_handlers
from .observability import configure_logging, install_request_context
from .repository import TransactionRepository

DESCRIPTION = """
**Orchestrator** of the Group 1 microservices banking system.

A transfer is an orchestration-based **saga** over REST:
`Account Service (GET x2) → Fraud Service (evaluate) → Account Service (DEBIT) → Account Service (CREDIT)`,
with a compensating **REFUND** if the credit step fails. If the Fraud Service is unreachable the
transfer is refused (fail-closed).

* **Database-per-service:** only this service can access `transaction_db`; account and fraud data
  are obtained exclusively through the owning services' APIs.
* Every response includes a `service_trace` with each hop's HTTP status and latency.
"""

TAGS = [
    {"name": "Transactions", "description": "Transfers, deposits, withdrawals and history."},
    {"name": "Health", "description": "Probed by the API Gateway's /api/system/status endpoint."},
]


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """`transport` lets tests route the outbound HTTP calls to in-process apps instead of the network."""
    settings = settings or Settings()
    logger = configure_logging(SERVICE_NAME, settings.log_level)
    engine = create_db_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(prepare_storage, engine)
        timeout = httpx.Timeout(settings.http_timeout_seconds, connect=min(5.0, settings.http_timeout_seconds))
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            app.state.http = client  # one pooled client for all outbound calls
            logger.info(
                "Transaction Service ready - %s | account-service: %s | fraud-service: %s",
                describe_database(engine), settings.account_service_url, settings.fraud_service_url,
            )
            yield
        engine.dispose()

    app = FastAPI(
        title="Transaction Service",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.repository = TransactionRepository(create_session_factory(engine))

    install_request_context(app, SERVICE_NAME)
    install_error_handlers(app, SERVICE_NAME)
    app.include_router(health_router)
    app.include_router(router)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"service": SERVICE_NAME, "version": __version__, "docs": "/docs", "health": "/health"}

    return app


app = create_app()
