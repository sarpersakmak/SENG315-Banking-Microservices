"""Test infrastructure: the four real FastAPI apps wired together over an in-process network.

`ServiceNetwork` is an httpx transport that routes every request to the ASGI app
registered for its host name. The services therefore talk to each other with real
HTTP semantics (status codes, headers, JSON bodies) without opening sockets.
`stop(host)` simulates a crashed microservice; `fault` can inject failures.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from account_service.config import Settings as AccountSettings
from account_service.main import create_app as create_account_app
from api_gateway.config import Settings as GatewaySettings
from api_gateway.main import create_app as create_gateway_app
from fraud_service.config import Settings as FraudSettings
from fraud_service.main import create_app as create_fraud_app
from transaction_service.config import Settings as TransactionSettings
from transaction_service.main import create_app as create_transaction_app

INTERNAL_KEY = "test-internal-key"
ACCOUNT_HOST = "account-service"
TRANSACTION_HOST = "transaction-service"
FRAUD_HOST = "fraud-service"
GATEWAY_HOST = "api-gateway"

FaultHook = Callable[[httpx.Request], "httpx.Response | Exception | None"]


class ServiceNetwork(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self._apps: dict[str, FastAPI] = {}
        self._routes: dict[str, httpx.ASGITransport] = {}
        self.fault: FaultHook | None = None
        self.calls: list[tuple[str, str, str, str | None]] = []  # (method, host, path, request id)

    def register(self, host: str, app: FastAPI) -> None:
        self._apps[host] = app
        self.start(host)

    def start(self, host: str) -> None:
        self._routes[host] = httpx.ASGITransport(app=self._apps[host], raise_app_exceptions=False)

    def stop(self, host: str) -> None:
        """Simulate a stopped microservice: every connection to it is refused."""
        self._routes.pop(host, None)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.host, request.url.path, request.headers.get("x-request-id")))
        if self.fault is not None:
            injected = self.fault(request)
            if isinstance(injected, Exception):
                raise injected
            if injected is not None:
                return injected
        route = self._routes.get(request.url.host)
        if route is None:
            raise httpx.ConnectError(f"Connection refused by {request.url.host}", request=request)
        return await route.handle_async_request(request)


@dataclass
class BankingSystem:
    network: ServiceNetwork
    account_app: FastAPI
    fraud_app: FastAPI
    transaction_app: FastAPI
    gateway_app: FastAPI
    clients: dict[str, httpx.AsyncClient] = field(default_factory=dict)

    @property
    def accounts(self) -> httpx.AsyncClient:
        return self.clients[ACCOUNT_HOST]

    @property
    def fraud(self) -> httpx.AsyncClient:
        return self.clients[FRAUD_HOST]

    @property
    def transactions(self) -> httpx.AsyncClient:
        return self.clients[TRANSACTION_HOST]

    @property
    def gateway(self) -> httpx.AsyncClient:
        return self.clients[GATEWAY_HOST]

    async def balance(self, account_id: int) -> Decimal:
        response = await self.accounts.get(f"/api/accounts/{account_id}")
        assert response.status_code == 200, response.text
        return Decimal(response.json()["balance"])

    async def transfer(
        self, from_id: int, to_id: int, amount: Any, *, client: httpx.AsyncClient | None = None, **kwargs: Any
    ) -> httpx.Response:
        payload = {"from_account_id": from_id, "to_account_id": to_id, "amount": str(amount)}
        return await (client or self.transactions).post("/api/transactions/transfer", json=payload, **kwargs)


def sqlite_url(directory: Path, name: str) -> str:
    return f"sqlite:///{(directory / f'{name}.db').as_posix()}"


@contextlib.asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[FastAPI]:
    """Run the app's lifespan (startup/shutdown) exactly as uvicorn would."""
    async with app.router.lifespan_context(app):
        yield app


@contextlib.asynccontextmanager
async def banking_system(tmp_path: Path) -> AsyncIterator[BankingSystem]:
    network = ServiceNetwork()
    account_app = create_account_app(
        AccountSettings(database_url=sqlite_url(tmp_path, "account"), internal_api_key=INTERNAL_KEY)
    )
    fraud_app = create_fraud_app(FraudSettings(database_url=sqlite_url(tmp_path, "fraud")))
    transaction_app = create_transaction_app(
        TransactionSettings(
            database_url=sqlite_url(tmp_path, "transaction"),
            account_service_url=f"http://{ACCOUNT_HOST}",
            fraud_service_url=f"http://{FRAUD_HOST}",
            internal_api_key=INTERNAL_KEY,
            http_timeout_seconds=5,
        ),
        transport=network,
    )
    gateway_app = create_gateway_app(
        GatewaySettings(
            account_service_url=f"http://{ACCOUNT_HOST}",
            transaction_service_url=f"http://{TRANSACTION_HOST}",
            fraud_service_url=f"http://{FRAUD_HOST}",
            health_timeout_seconds=2,
        ),
        transport=network,
    )
    apps = {ACCOUNT_HOST: account_app, FRAUD_HOST: fraud_app, TRANSACTION_HOST: transaction_app, GATEWAY_HOST: gateway_app}
    for host, app in apps.items():
        network.register(host, app)

    async with contextlib.AsyncExitStack() as stack:
        for app in apps.values():
            await stack.enter_async_context(running(app))
        system = BankingSystem(network, account_app, fraud_app, transaction_app, gateway_app)
        for host in apps:
            system.clients[host] = await stack.enter_async_context(
                httpx.AsyncClient(transport=network, base_url=f"http://{host}")
            )
        yield system
