"""Request/response contracts of the Transaction Service."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from .models import TransactionStatus, TransactionType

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
AccountRef = Annotated[int, Field(gt=0, description="Account identifier owned by the Account Service")]
Memo = Annotated[str | None, Field(max_length=140, description="Optional note shown in the history")]


class TransferRequest(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={
            "examples": [{"from_account_id": 1, "to_account_id": 2, "amount": "1250.00", "description": "Rent"}]
        },
    )

    from_account_id: AccountRef
    to_account_id: AccountRef
    amount: PositiveAmount
    description: Memo = None


class CashRequest(BaseModel):
    """Deposit into or withdraw from a single account."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={"examples": [{"account_id": 1, "amount": "500.00", "description": "ATM"}]},
    )

    account_id: AccountRef
    amount: PositiveAmount
    description: Memo = None


class TraceHopOut(BaseModel):
    step: int
    source: str
    target: str
    action: str
    status_code: int | None
    latency_ms: float | None
    offset_ms: float
    outcome: str
    detail: str | None = None


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_code: str
    tx_type: TransactionType
    from_account_id: int | None
    to_account_id: int | None
    amount: Decimal
    currency: str
    description: str | None
    status: TransactionStatus
    error_code: str | None
    failure_reason: str | None
    created_at: datetime
    completed_at: datetime | None


class TransactionDetailOut(TransactionOut):
    trace_log: list[TraceHopOut] = []


class TransactionResult(BaseModel):
    """Successful operation: the stored transaction plus every inter-service hop."""

    message: str
    transaction: TransactionOut
    details: dict[str, Any] = {}
    service_trace: list[TraceHopOut]


class TransactionFailure(BaseModel):
    """Failed operation: the error envelope, the stored (failed) transaction and the hops."""

    error_code: str
    message: str
    service: str
    request_id: str | None
    details: dict[str, Any]
    transaction: TransactionOut | None = None
    service_trace: list[TraceHopOut] = []
    timestamp: datetime
