"""Application factory of the Fraud-Checking Service (uvicorn entry point: fraud_service.main:app)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from . import SERVICE_NAME, __version__
from .api import health_router, router
from .config import Settings
from .database import create_db_engine, create_session_factory, describe_database, prepare_storage
from .errors import install_error_handlers
from .observability import configure_logging, install_request_context
from .rules import build_rule_engine

DESCRIPTION = """
Independent **fraud rule engine** of the Group 1 microservices banking system.

| Rule | Risk | Rejects when |
|---|---|---|
| `INVALID_AMOUNT` | 100 | amount <= 0 |
| `BLACKLISTED_OR_FROZEN_ACCOUNT` | 95 | source or destination is BLACKLISTED / FROZEN |
| `AMOUNT_EXCEEDS_50000_LIMIT` | 90 | amount > 50,000 TRY |
| `VELOCITY_LIMIT_EXCEEDED` | 85 | >= 3 approved transfers from the same account in 60 s |

Every decision is written to `fraud_db`, which only this service can access (database-per-service).
"""

TAGS = [
    {"name": "Fraud checks", "description": "Evaluate transfers and inspect the audit log."},
    {"name": "Health", "description": "Probed by the API Gateway's /api/system/status endpoint."},
]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logger = configure_logging(SERVICE_NAME, settings.log_level)
    engine = create_db_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(prepare_storage, engine)
        logger.info("Fraud-Checking Service ready - %s", describe_database(engine))
        yield
        engine.dispose()

    app = FastAPI(
        title="Fraud-Checking Service",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.rule_engine = build_rule_engine(
        settings.amount_limit, settings.velocity_max_transfers, settings.velocity_window_seconds
    )

    install_request_context(app, SERVICE_NAME)
    install_error_handlers(app, SERVICE_NAME)
    app.include_router(health_router)
    app.include_router(router)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"service": SERVICE_NAME, "version": __version__, "docs": "/docs", "health": "/health"}

    return app


app = create_app()
