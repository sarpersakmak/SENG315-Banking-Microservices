"""Runtime configuration of the Fraud-Checking Service (all values from environment variables)."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_DATABASE_URL = "sqlite:///./.data/fraud.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, extra="ignore")

    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        validation_alias="FRAUD_DATABASE_URL",
        description="Connection string of this service's private database (fraud_db).",
    )
    amount_limit: Decimal = Field(default=Decimal("50000"), gt=0, validation_alias="FRAUD_AMOUNT_LIMIT")
    velocity_max_transfers: int = Field(default=3, ge=1, validation_alias="FRAUD_VELOCITY_MAX_TRANSFERS")
    velocity_window_seconds: int = Field(default=60, ge=1, validation_alias="FRAUD_VELOCITY_WINDOW_SECONDS")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator("database_url")
    @classmethod
    def _blank_means_default(cls, value: str) -> str:
        # An empty variable (e.g. an unset Render secret) falls back to the local SQLite file.
        return value.strip() or DEFAULT_DATABASE_URL
