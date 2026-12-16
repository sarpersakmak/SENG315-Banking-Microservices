"""Application factory of the API Gateway (uvicorn entry point: api_gateway.main:app)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import SERVICE_NAME, __version__
from .api import health_router, register_proxy_routes, system_router
from .config import Settings
from .errors import install_error_handlers
from .observability import configure_logging, install_request_context
from .upstreams import build_upstreams

DESCRIPTION = """
**Single public entry point** of the Group 1 microservices banking system.

| Public path | Routed to |
|---|---|
| `/api/accounts*` | Account Service |
| `/api/transactions*` | Transaction Service |
| `/api/fraud*` | Fraud-Checking Service |
| `/api/system/status` | answered by the gateway (concurrent `/health` probes) |

* Adds an `X-Request-ID` correlation id that every service logs and forwards.
* **Fault isolation:** an unreachable service yields a clean `503` naming that service; other routes keep working.
* Internal service-to-service endpoints (`*/internal-*`) are never exposed.

Each microservice also has its **own Swagger UI** at `<service-url>/docs`.
"""

TAGS = [
    {"name": "System", "description": "Aggregated health of all microservices."},
    {"name": "Health", "description": "Gateway liveness."},
]

EXPOSED_HEADERS = ["X-Request-ID", "X-Upstream-Service", "X-Upstream-Latency-Ms", "X-Response-Time-Ms", "Retry-After"]


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """`transport` lets tests route proxied calls to in-process apps instead of the network."""
    settings = settings or Settings()
    logger = configure_logging(SERVICE_NAME, settings.log_level)
    upstreams = build_upstreams(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
        async with httpx.AsyncClient(transport=transport, timeout=settings.proxy_timeout_seconds, limits=limits) as client:
            app.state.http = client
            logger.info(
                "API Gateway ready - %s",
                " | ".join(f"{u.route_prefix}* -> {u.base_url}" for u in upstreams),
            )
            yield

    app = FastAPI(
        title="API Gateway",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.upstreams = upstreams

    install_request_context(app, SERVICE_NAME)
    install_error_handlers(app, SERVICE_NAME)
    # Added last, so it is the outermost middleware and answers CORS preflights first.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=EXPOSED_HEADERS,
        allow_private_network=True,  # lets a GitHub Pages UI talk to a gateway on localhost
        max_age=600,
    )

    app.include_router(health_router)
    app.include_router(system_router)
    register_proxy_routes(app, upstreams)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, object]:
        return {
            "service": SERVICE_NAME,
            "version": __version__,
            "docs": "/docs",
            "system_status": "/api/system/status",
            "routes": {u.route_prefix: u.name for u in upstreams},
        }

    return app


app = create_app()
