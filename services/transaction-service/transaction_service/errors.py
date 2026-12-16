"""One JSON error envelope for every failure the Transaction Service reports."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("transaction-service")


class ServiceError(Exception):
    """A business-rule or lookup failure with a well-defined HTTP status and error code."""

    def __init__(self, status_code: int, error_code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.details = details or {}


def error_body(request: Request, service: str, error_code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {
        "error_code": error_code,
        "message": message,
        "service": service,
        "request_id": getattr(request.state, "request_id", None),
        "details": details or {},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _simplify_validation_errors(exc: RequestValidationError) -> list[dict[str, str]]:
    simplified = []
    for error in exc.errors():
        location = [str(part) for part in error.get("loc", ()) if part != "body"]
        simplified.append(
            {
                "field": ".".join(location) or "body",
                "message": str(error.get("msg", "")).removeprefix("Value error, "),
                "type": str(error.get("type", "")),
            }
        )
    return simplified


def install_error_handlers(app: FastAPI, service: str) -> None:
    @app.exception_handler(ServiceError)
    async def handle_service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(request, service, exc.error_code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = _simplify_validation_errors(exc)
        summary = "; ".join(f"{e['field']}: {e['message']}" for e in errors)
        return JSONResponse(
            status_code=422,
            content=error_body(request, service, "VALIDATION_ERROR", f"Invalid request - {summary}", {"errors": errors}),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(request, service, code, str(exc.detail)),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error while processing %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content=error_body(request, service, "INTERNAL_ERROR", "Unexpected internal error"),
        )
