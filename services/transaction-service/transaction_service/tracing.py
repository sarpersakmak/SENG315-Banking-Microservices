"""Per-request record of every hop between microservices, returned as `service_trace`.

Hop 1 is the call into the Transaction Service itself (from the API Gateway or a
direct client). Every outbound REST call adds one more hop with its HTTP status,
latency and start offset, so the UI can draw a waterfall of the saga.
"""

from __future__ import annotations

import time
from typing import Any

TRANSACTION_SERVICE = "Transaction Service"


class TraceHop:
    __slots__ = ("step", "source", "target", "action", "offset_ms", "status_code", "latency_ms", "outcome", "detail", "_started")

    def __init__(self, step: int, source: str, target: str, action: str, offset_ms: float) -> None:
        self.step = step
        self.source = source
        self.target = target
        self.action = action
        self.offset_ms = offset_ms
        self.status_code: int | None = None
        self.latency_ms: float | None = None
        self.outcome = "IN_PROGRESS"
        self.detail: str | None = None
        self._started = time.perf_counter()

    def finish(self, status_code: int | None, outcome: str, detail: str | None = None) -> None:
        self.latency_ms = round((time.perf_counter() - self._started) * 1000, 1)
        self.status_code = status_code
        self.outcome = outcome
        if detail is not None:
            self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "source": self.source,
            "target": self.target,
            "action": self.action,
            "status_code": self.status_code,
            "latency_ms": self.latency_ms,
            "offset_ms": self.offset_ms,
            "outcome": self.outcome,
            "detail": self.detail,
        }


class ServiceTrace:
    def __init__(self, entry_source: str, entry_action: str) -> None:
        self._origin = time.perf_counter()
        self._hops: list[TraceHop] = []
        self.entry = self.start(TRANSACTION_SERVICE, entry_action, source=entry_source)

    def start(self, target: str, action: str, *, source: str = TRANSACTION_SERVICE) -> TraceHop:
        offset_ms = round((time.perf_counter() - self._origin) * 1000, 1)
        hop = TraceHop(len(self._hops) + 1, source, target, action, offset_ms)
        self._hops.append(hop)
        return hop

    def to_list(self) -> list[dict[str, Any]]:
        return [hop.to_dict() for hop in self._hops]
