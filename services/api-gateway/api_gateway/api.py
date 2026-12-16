"""Gateway-owned endpoints: health, system status and the proxy route table."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, FastAPI, Request, Response

from . import SERVICE_NAME, __version__
from .proxy import forward
from .upstreams import Upstream

health_router = APIRouter(tags=["Health"])
system_router = APIRouter(prefix="/api/system", tags=["System"])

PROXY_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
DOCUMENTED_METHODS = frozenset({"GET", "POST", "PATCH"})
JSON_BODY_DOC = {
    "requestBody": {"required": False, "content": {"application/json": {"schema": {"type": "object"}}}}
}


@health_router.get("/health", summary="Gateway liveness")
async def health() -> dict[str, Any]:
    return {
        "status": "UP",
        "service": SERVICE_NAME,
        "version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


async def probe(http: httpx.AsyncClient, upstream: Upstream, timeout: float) -> dict[str, Any]:
    """Call GET /health on one service and report UP/DOWN with latency."""
    info: dict[str, Any] = {
        "key": upstream.key,
        "name": upstream.name,
        "display_name": upstream.display_name,
        "route_prefix": upstream.route_prefix,
        "url": upstream.public_url,
        "docs_url": upstream.docs_url,
        "port": upstream.port,
    }
    started = time.perf_counter()
    try:
        response = await http.get(f"{upstream.base_url}/health", timeout=timeout)
    except httpx.TimeoutException:
        return {**info, "status": "DOWN", "latency_ms": None, "database": None, "error": f"No answer within {timeout:g} s"}
    except httpx.RequestError as exc:
        return {**info, "status": "DOWN", "latency_ms": None, "database": None, "error": f"Unreachable ({type(exc).__name__})"}

    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    is_up = response.status_code == 200 and payload.get("status") == "UP"
    return {
        **info,
        "status": "UP" if is_up else "DOWN",
        "latency_ms": latency_ms,
        "version": payload.get("version"),
        "database": payload.get("database"),
        "error": None if is_up else f"HTTP {response.status_code}",
    }


@system_router.get("/status", summary="Live status of every microservice (concurrent /health probes)")
async def system_status(request: Request) -> dict[str, Any]:
    state = request.app.state
    started = time.perf_counter()
    services = await asyncio.gather(
        *(probe(state.http, upstream, state.settings.health_timeout_seconds) for upstream in state.upstreams)
    )
    up = sum(service["status"] == "UP" for service in services)
    gateway_url = str(request.base_url).rstrip("/")
    parts = urlsplit(gateway_url)
    return {
        "overall_status": "UP" if up == len(services) else ("DEGRADED" if up else "DOWN"),
        "gateway": {
            "key": "gateway",
            "name": SERVICE_NAME,
            "display_name": "API Gateway",
            "status": "UP",
            "url": gateway_url,
            "docs_url": f"{gateway_url}/docs",
            "port": parts.port or (443 if parts.scheme == "https" else 80),
            "version": __version__,
        },
        "services": services,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "check_duration_ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _proxy_endpoint(upstream: Upstream, with_path: bool):
    if with_path:
        async def endpoint(request: Request, path: str) -> Response:
            return await forward(request, upstream, path)
    else:
        async def endpoint(request: Request) -> Response:
            return await forward(request, upstream, "")
    return endpoint


def register_proxy_routes(app: FastAPI, upstreams: Sequence[Upstream]) -> None:
    """/api/accounts* -> Account Service, /api/transactions* -> Transaction Service, /api/fraud* -> Fraud Service."""
    for upstream in upstreams:
        for method in PROXY_METHODS:
            for with_path in (False, True):
                path = upstream.route_prefix + ("/{path:path}" if with_path else "")
                app.add_api_route(
                    path,
                    _proxy_endpoint(upstream, with_path),
                    methods=[method],
                    name=f"proxy_{upstream.key}_{method.lower()}{'_path' if with_path else ''}",
                    tags=[f"Proxy: {upstream.display_name}"],
                    summary=f"Forward to {upstream.name}",
                    include_in_schema=method in DOCUMENTED_METHODS,
                    openapi_extra=JSON_BODY_DOC if method in {"POST", "PUT", "PATCH"} else None,
                )
