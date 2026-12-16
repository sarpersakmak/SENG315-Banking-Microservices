"""Routing table of the gateway: which path prefix belongs to which microservice."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from .config import Settings


@dataclass(frozen=True)
class Upstream:
    key: str  # short id used in route names
    name: str  # service name used in logs and headers
    display_name: str  # human-readable name used in the UI
    route_prefix: str  # public path prefix owned by this service
    base_url: str  # where the gateway forwards traffic
    public_url: str  # where a browser can reach the service (Swagger UI link)

    @property
    def docs_url(self) -> str:
        return f"{self.public_url}/docs"

    @property
    def port(self) -> int:
        parts = urlsplit(self.public_url)
        return parts.port or (443 if parts.scheme == "https" else 80)


def build_upstreams(settings: Settings) -> tuple[Upstream, ...]:
    return (
        Upstream(
            "account", "account-service", "Account Service", "/api/accounts",
            settings.account_service_url, settings.account_service_public_url or settings.account_service_url,
        ),
        Upstream(
            "transaction", "transaction-service", "Transaction Service", "/api/transactions",
            settings.transaction_service_url,
            settings.transaction_service_public_url or settings.transaction_service_url,
        ),
        Upstream(
            "fraud", "fraud-service", "Fraud-Checking Service", "/api/fraud",
            settings.fraud_service_url, settings.fraud_service_public_url or settings.fraud_service_url,
        ),
    )
