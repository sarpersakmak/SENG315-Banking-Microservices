"""Runtime configuration of the Account Service.

Every value comes from an environment variable (12-factor style), so the same
container image runs unchanged locally, in Docker Compose and on Render.
"""

from __future__ import annotations

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_DATABASE_URL = "sqlite:///./.data/account.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, extra="ignore")

    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        validation_alias="ACCOUNT_DATABASE_URL",
        description="Connection string of this service's private database (account_db).",
    )
    internal_api_key: str = Field(
        default="dev-internal-key",
        validation_alias="INTERNAL_API_KEY",
        description="Shared secret that service-to-service endpoints require.",
    )
    seed_demo_data: bool = Field(default=True, validation_alias="SEED_DEMO_DATA")
    bank_code: str = Field(default="00315", validation_alias="BANK_CODE", pattern=r"^\d{5}$")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator("database_url")
    @classmethod
    def _blank_means_default(cls, value: str) -> str:
        # An empty variable (e.g. an unset Render secret) falls back to the local SQLite file.
        return value.strip() or DEFAULT_DATABASE_URL
