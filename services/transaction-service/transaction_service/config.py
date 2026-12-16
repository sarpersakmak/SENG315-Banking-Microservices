"""Runtime configuration of the Transaction Service (all values from environment variables)."""

from __future__ import annotations

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_DATABASE_URL = "sqlite:///./.data/transaction.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, extra="ignore")

    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        validation_alias="TRANSACTION_DATABASE_URL",
        description="Connection string of this service's private database (transaction_db).",
    )
    account_service_url: str = Field(default="http://localhost:8001", validation_alias="ACCOUNT_SERVICE_URL")
    fraud_service_url: str = Field(default="http://localhost:8003", validation_alias="FRAUD_SERVICE_URL")
    internal_api_key: str = Field(default="dev-internal-key", validation_alias="INTERNAL_API_KEY")
    http_timeout_seconds: float = Field(default=10.0, gt=0, le=120, validation_alias="HTTP_TIMEOUT_SECONDS")
    fault_injection_enabled: bool = Field(
        default=True,
        validation_alias="FAULT_INJECTION_ENABLED",
        description="Allow the demo header 'X-Simulate-Failure: credit' (shows the saga compensation).",
    )
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator("database_url")
    @classmethod
    def _blank_means_default(cls, value: str) -> str:
        # An empty variable (e.g. an unset Render secret) falls back to the local SQLite file.
        return value.strip() or DEFAULT_DATABASE_URL

    @field_validator("account_service_url", "fraud_service_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")
