"""Request-ID propagation and one access-log line per request.

The API Gateway generates an X-Request-ID and every service forwards it, so a
single transfer can be followed across all four console windows.
"""

from __future__ import annotations

import logging
import re
import sys
import time
import uuid

from fastapi import FastAPI, Request

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class _StderrHandler(logging.Handler):
    """Writes to whatever sys.stderr is *now* (safe with uvicorn reload and pytest capture)."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stderr.write(self.format(record) + "\n")
        except Exception:  # pragma: no cover - logging must never crash the service
            self.handleError(record)


def configure_logging(service: str, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(service)
    if not any(isinstance(handler, _StderrHandler) for handler in logger.handlers):
        handler = _StderrHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(level.upper())
    return logger


def install_request_context(app: FastAPI, service: str) -> None:
    logger = logging.getLogger(service)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID_PATTERN.match(incoming) else uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Service-Name"] = service
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        if request.url.path != "/health" or response.status_code != 200:
            logger.info(
                "%s %s -> %d in %.1f ms [request_id=%s]",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                request_id,
            )
        return response
