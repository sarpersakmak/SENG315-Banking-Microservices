"""Runtime configuration of the API Gateway (all values from environment variables)."""

from __future__ import annotations

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, extra="ignore")

    # Where the gateway sends traffic (inside Docker these are private host names).
    account_service_url: str = Field(default="http://localhost:8001", validation_alias="ACCOUNT_SERVICE_URL")
    transaction_service_url: str = Field(default="http://localhost:8002", validation_alias="TRANSACTION_SERVICE_URL")
    fraud_service_url: str = Field(default="http://localhost:8003", validation_alias="FRAUD_SERVICE_URL")
    # What a browser can open (Swagger UI links in the frontend). Empty means "same as above".
    account_service_public_url: str = Field(default="", validation_alias="ACCOUNT_SERVICE_PUBLIC_URL")
    transaction_service_public_url: str = Field(default="", validation_alias="TRANSACTION_SERVICE_PUBLIC_URL")
    fraud_service_public_url: str = Field(default="", validation_alias="FRAUD_SERVICE_PUBLIC_URL")

    proxy_timeout_seconds: float = Field(default=30.0, gt=0, le=300, validation_alias="GATEWAY_TIMEOUT_SECONDS")
    health_timeout_seconds: float = Field(default=4.0, gt=0, le=60, validation_alias="HEALTH_TIMEOUT_SECONDS")
    max_body_bytes: int = Field(default=1_048_576, ge=1024, validation_alias="GATEWAY_MAX_BODY_BYTES")
    cors_allow_origins: str = Field(
        default="*",
        validation_alias="CORS_ALLOW_ORIGINS",
        description="Comma-separated list, e.g. https://<user>.github.io,http://localhost:5501",
    )
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator(
        "account_service_url",
        "transaction_service_url",
        "fraud_service_url",
        "account_service_public_url",
        "transaction_service_public_url",
        "fraud_service_public_url",
    )
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.cors_allow_origins.split(",") if origin.strip()]
