"""Reverse-proxy core of the API Gateway.

Fault isolation: when a downstream service is stopped, slow or unreachable, the
gateway answers with a clean 503 JSON payload naming the failing service. It
never crashes, and the routes of the other services keep working.
"""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import Request, Response
from fastapi.responses import JSONResponse

from . import SERVICE_NAME
from .errors import ServiceError, error_body
from .upstreams import Upstream

logger = logging.getLogger(SERVICE_NAME)

HOP_BY_HOP = frozenset(
    {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
     "transfer-encoding", "upgrade"}
)
DROP_REQUEST_HEADERS = HOP_BY_HOP | {"host", "content-length", "accept-encoding"}
DROP_RESPONSE_HEADERS = HOP_BY_HOP | {"content-length", "content-encoding", "date", "server"}


def is_internal_path(path: str) -> bool:
    """Service-to-service endpoints (e.g. internal-transfer-adjust) are never exposed publicly."""
    return any(segment.lower().startswith("internal") for segment in path.split("/"))


async def forward(request: Request, upstream: Upstream, subpath: str) -> Response:
    settings = request.app.state.settings
    if is_internal_path(subpath):
        raise ServiceError(
            404,
            "ROUTE_NOT_EXPOSED",
            "Internal service-to-service endpoints are not exposed through the API Gateway",
            {"path": request.url.path},
        )

    body = await request.body()
    if len(body) > settings.max_body_bytes:
        raise ServiceError(413, "PAYLOAD_TOO_LARGE", f"Request body exceeds {settings.max_body_bytes} bytes")

    target = f"{upstream.base_url}{upstream.route_prefix}" + (f"/{subpath}" if subpath else "")
    headers = {key: value for key, value in request.headers.items() if key.lower() not in DROP_REQUEST_HEADERS}
    headers.update(
        {
            "x-request-id": request.state.request_id,  # correlation id shared by every hop
            "x-forwarded-by": SERVICE_NAME,
            "x-forwarded-for": request.client.host if request.client else "unknown",
            "x-forwarded-proto": request.url.scheme,
        }
    )

    started = time.perf_counter()
    try:
        upstream_response = await request.app.state.http.request(
            request.method,
            target,
            params=list(request.query_params.multi_items()),
            content=body,
            headers=headers,
            timeout=settings.proxy_timeout_seconds,
        )
    except httpx.TimeoutException:
        return service_unavailable(
            request, upstream, "UPSTREAM_TIMEOUT",
            f"{upstream.display_name} did not answer within {settings.proxy_timeout_seconds:g} s", started,
        )
    except httpx.RequestError as exc:
        return service_unavailable(
            request, upstream, "SERVICE_UNAVAILABLE",
            f"{upstream.display_name} is unreachable: it may be stopped or still starting", started,
            type(exc).__name__,
        )

    latency_ms = (time.perf_counter() - started) * 1000
    response_headers = {
        key: value for key, value in upstream_response.headers.items() if key.lower() not in DROP_RESPONSE_HEADERS
    }
    response_headers["X-Upstream-Service"] = upstream.name
    response_headers["X-Upstream-Latency-Ms"] = f"{latency_ms:.1f}"
    return Response(content=upstream_response.content, status_code=upstream_response.status_code, headers=response_headers)


def service_unavailable(
    request: Request, upstream: Upstream, error_code: str, message: str, started: float, reason: str | None = None
) -> JSONResponse:
    elapsed_ms = (time.perf_counter() - started) * 1000
    logger.warning("%s %s -> 503 %s (%s)", request.method, request.url.path, error_code, upstream.name)
    details = {
        "service": upstream.name,
        "display_name": upstream.display_name,
        "upstream_url": upstream.base_url,
        "reason": reason or error_code,
        "hint": "Start the service (or wait for a sleeping free-tier instance to wake up) and retry.",
    }
    return JSONResponse(
        status_code=503,
        content=error_body(request, SERVICE_NAME, error_code, message, details),
        headers={
            "Retry-After": "5",
            "X-Upstream-Service": upstream.name,
            "X-Upstream-Latency-Ms": f"{elapsed_ms:.1f}",
        },
    )
