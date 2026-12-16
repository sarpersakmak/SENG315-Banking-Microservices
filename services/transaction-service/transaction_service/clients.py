"""HTTP clients for the services the Transaction Service depends on.

Every outbound call is timed and recorded in the ServiceTrace. Network errors,
timeouts and 5xx answers raise DownstreamUnavailableError (reported as HTTP 503).
4xx answers are business outcomes (e.g. INSUFFICIENT_FUNDS) for the orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

from .tracing import ServiceTrace, TraceHop


class DownstreamUnavailableError(Exception):
    def __init__(self, service: str, reason: str) -> None:
        super().__init__(f"{service} unavailable: {reason}")
        self.service = service
        self.reason = reason


@dataclass(frozen=True)
class DownstreamResult:
    status_code: int
    body: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def error_code(self) -> str:
        return str(self.body.get("error_code", f"HTTP_{self.status_code}"))

    @property
    def message(self) -> str:
        return str(self.body.get("message", ""))


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {"message": response.text[:300]}
    return data if isinstance(data, dict) else {"data": data}


class ServiceClient:
    display_name = "Downstream Service"

    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        trace: ServiceTrace,
        request_id: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._trace = trace
        self._headers = {"X-Request-ID": request_id, "X-Caller-Service": "transaction-service", **(extra_headers or {})}

    async def _call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[DownstreamResult, TraceHop]:
        hop = self._trace.start(self.display_name, f"{method} {path}")
        try:
            response = await self._http.request(method, f"{self._base_url}{path}", json=payload, headers=self._headers)
        except httpx.TimeoutException as exc:
            hop.finish(None, "TIMEOUT", "No response before the timeout")
            raise DownstreamUnavailableError(self.display_name, "timeout") from exc
        except httpx.RequestError as exc:
            hop.finish(None, "UNREACHABLE", f"{type(exc).__name__}: connection failed")
            raise DownstreamUnavailableError(self.display_name, "connection failed") from exc

        result = DownstreamResult(response.status_code, _json_body(response))
        if response.status_code >= 500:
            hop.finish(response.status_code, "ERROR", result.error_code)
            raise DownstreamUnavailableError(self.display_name, f"HTTP {response.status_code}")
        hop.finish(response.status_code, "OK" if result.ok else result.error_code)
        return result, hop


class AccountServiceClient(ServiceClient):
    display_name = "Account Service"

    async def get_account(self, account_id: int) -> dict[str, Any] | None:
        result, hop = await self._call("GET", f"/api/accounts/{account_id}")
        if result.status_code == 404:
            return None
        if not result.ok:
            raise DownstreamUnavailableError(self.display_name, f"unexpected HTTP {result.status_code}")
        hop.detail = f"{result.body.get('status')} · balance {result.body.get('balance')} TRY"
        return result.body

    async def adjust(self, account_id: int, operation: str, amount: Decimal, transaction_ref: str) -> DownstreamResult:
        payload = {"operation": operation, "amount": str(amount), "transaction_ref": transaction_ref}
        result, hop = await self._call("POST", f"/api/accounts/{account_id}/internal-transfer-adjust", payload)
        hop.detail = self._describe(operation, amount, result)
        return result

    async def deposit(self, account_id: int, amount: Decimal, reference: str) -> DownstreamResult:
        result, hop = await self._call("POST", f"/api/accounts/{account_id}/deposit", {"amount": str(amount), "reference": reference})
        hop.detail = self._describe("DEPOSIT", amount, result)
        return result

    async def withdraw(self, account_id: int, amount: Decimal, reference: str) -> DownstreamResult:
        result, hop = await self._call("POST", f"/api/accounts/{account_id}/withdraw", {"amount": str(amount), "reference": reference})
        hop.detail = self._describe("WITHDRAWAL", amount, result)
        return result

    @staticmethod
    def _describe(operation: str, amount: Decimal, result: DownstreamResult) -> str:
        if result.ok:
            return f"{operation} {amount} TRY → balance {result.body.get('balance_after')} TRY"
        return f"{operation} {amount} TRY rejected: {result.message}"


class FraudServiceClient(ServiceClient):
    display_name = "Fraud Service"

    async def evaluate(
        self, *, transaction_ref: str, source: dict[str, Any], destination: dict[str, Any], amount: Decimal
    ) -> DownstreamResult:
        payload = {
            "transaction_ref": transaction_ref,
            "from_account_id": source["id"],
            "to_account_id": destination["id"],
            "amount": str(amount),
            "currency": "TRY",
            "from_account_status": source.get("status"),
            "to_account_status": destination.get("status"),
        }
        result, hop = await self._call("POST", "/api/fraud/evaluate", payload)
        if result.ok:
            hop.outcome = str(result.body.get("decision", "UNKNOWN"))
            hop.detail = f"risk {result.body.get('risk_score')} · {result.body.get('reason')}"
        return result
