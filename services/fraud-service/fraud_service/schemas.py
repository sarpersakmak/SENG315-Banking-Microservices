"""Request/response contracts of the Fraud-Checking Service.

Note: this service defines its own view of account statuses instead of importing
the Account Service's code. Services share HTTP contracts, never source code.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import Decision

AccountStatusName = Literal["ACTIVE", "FROZEN", "BLACKLISTED"]


class FraudEvaluationRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "transaction_ref": "TX-20261216-3F9A1C",
                    "from_account_id": 3,
                    "to_account_id": 2,
                    "amount": "60000.00",
                    "from_account_status": "ACTIVE",
                    "to_account_status": "ACTIVE",
                }
            ]
        }
    )

    transaction_ref: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9:_-]+$")
    from_account_id: int = Field(gt=0)
    to_account_id: int = Field(gt=0)
    amount: Decimal = Field(
        max_digits=14,
        decimal_places=2,
        description="Deliberately not range-checked here: rule INVALID_AMOUNT rejects values <= 0 and audits them.",
    )
    currency: Literal["TRY"] = "TRY"
    from_account_status: AccountStatusName | None = Field(
        default=None, description="Status of the source account as reported by the Account Service."
    )
    to_account_status: AccountStatusName | None = Field(
        default=None, description="Status of the destination account as reported by the Account Service."
    )


class FraudAuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_ref: str
    from_account_id: int
    to_account_id: int
    amount: Decimal
    decision: Decision
    risk_score: int
    reason: str
    message: str
    triggered_rules: list[str]
    recent_transfer_count: int
    checked_at: datetime


class FraudRuleOut(BaseModel):
    code: str
    risk_score: int
    description: str


class FraudRulesOut(BaseModel):
    amount_limit: Decimal
    velocity_max_transfers: int
    velocity_window_seconds: int
    rules: list[FraudRuleOut]
