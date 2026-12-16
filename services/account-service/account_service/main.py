"""Application factory of the Account Service (uvicorn entry point: account_service.main:app)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from . import SERVICE_NAME, __version__
from .api import health_router, internal_router, router
from .config import Settings
from .database import create_db_engine, create_session_factory, describe_database, prepare_storage
from .errors import install_error_handlers
from .observability import configure_logging, install_request_context
from .seed import seed_demo_accounts

DESCRIPTION = """
Owns **bank accounts, balances and the balance ledger** of the Group 1 microservices banking system.

* **Database-per-service:** the only component that can access `account_db`.
* **Called by:** the API Gateway (public routes) and the Transaction Service (internal debit/credit step).
* **Money** is exchanged as decimal strings (for example `"25000.00"`) to avoid floating-point rounding.
"""

TAGS = [
    {"name": "Accounts", "description": "Open accounts, read balances, deposit, withdraw, change status."},
    {"name": "Internal (service-to-service)", "description": "Endpoints reserved for other microservices."},
    {"name": "Health", "description": "Probed by the API Gateway's /api/system/status endpoint."},
]


def _initialize_storage(app: FastAPI) -> None:
    prepare_storage(app.state.engine)
    if app.state.settings.seed_demo_data:
        with app.state.session_factory() as session:
            created = seed_demo_accounts(session, app.state.settings.bank_code)
        if created:
            app.state.logger.info("Seeded %d demo accounts", created)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logger = configure_logging(SERVICE_NAME, settings.log_level)
    engine = create_db_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(_initialize_storage, app)
        logger.info("Account Service ready - %s", describe_database(engine))
        yield
        engine.dispose()

    app = FastAPI(
        title="Account Service",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.logger = logger

    install_request_context(app, SERVICE_NAME)
    install_error_handlers(app, SERVICE_NAME)
    app.include_router(health_router)
    app.include_router(router)
    app.include_router(internal_router)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"service": SERVICE_NAME, "version": __version__, "docs": "/docs", "health": "/health"}

    return app


app = create_app()
