"""Request/response contracts of the Account Service (what the UI and other services see)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import AccountStatus, LedgerEntryType
from .validators import is_valid_tckn

MAX_AMOUNT = Decimal("1000000.00")

PositiveAmount = Annotated[
    Decimal,
    Field(
        gt=0,
        le=MAX_AMOUNT,
        max_digits=12,
        decimal_places=2,
        description="Amount in TRY: greater than 0, at most 1,000,000, max. 2 decimals.",
        examples=["1250.00"],
    ),
]
Reference = Annotated[str, Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9:_-]+$")]


class AccountCreate(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={
            "examples": [{"owner_name": "Zeynep Arslan", "national_id": "47261983000", "initial_deposit": "5000.00"}]
        },
    )

    owner_name: str = Field(min_length=3, max_length=100, description="Full name of the account holder.")
    national_id: str = Field(
        min_length=11,
        max_length=11,
        description="11-digit T.C. Kimlik No. Both check digits are validated.",
    )
    initial_deposit: Decimal = Field(default=Decimal("0.00"), ge=0, le=MAX_AMOUNT, max_digits=12, decimal_places=2)
    currency: Literal["TRY"] = "TRY"

    @field_validator("owner_name")
    @classmethod
    def _owner_name_is_a_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not all(char.isalpha() or char in " '.-" for char in value) or sum(c.isalpha() for c in value) < 2:
            raise ValueError("may only contain letters, spaces, apostrophes, dots and hyphens")
        return value

    @field_validator("national_id")
    @classmethod
    def _national_id_is_valid(cls, value: str) -> str:
        if not value.isdigit() or value.startswith("0"):
            raise ValueError("must contain exactly 11 digits and cannot start with 0")
        if not is_valid_tckn(value):
            raise ValueError("is not a valid T.C. Kimlik No (check digits do not match)")
        return value


class AmountRequest(BaseModel):
    amount: PositiveAmount
    reference: Reference | None = Field(
        default=None, description="Optional idempotency key, e.g. the Transaction Service reference code."
    )


class StatusChangeRequest(BaseModel):
    status: AccountStatus
    reason: str | None = Field(default=None, max_length=200, examples=["Suspicious activity reported"])


class TransferAdjustRequest(BaseModel):
    """Body of the internal endpoint the Transaction Service calls during a transfer saga."""

    operation: Literal["DEBIT", "CREDIT", "REFUND"]
    amount: PositiveAmount
    transaction_ref: Reference


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_number: str
    owner_name: str
    national_id_masked: str
    balance: Decimal
    currency: str
    status: AccountStatus
    created_at: datetime
    updated_at: datetime


class BalanceChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    account: AccountOut
    entry_type: LedgerEntryType
    amount: Decimal
    balance_before: Decimal
    balance_after: Decimal
    reference: str
    idempotent_replay: bool = False
