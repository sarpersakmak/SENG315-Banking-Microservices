"""Fraud rule engine: pure and deterministic, with no HTTP or database access.

Each rule inspects a TransferContext and either passes (None) or returns a
RuleViolation. The engine rejects a transfer if *any* rule fires and reports
the highest-risk violation as the primary reason.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

BLOCKED_STATUSES = frozenset({"BLACKLISTED", "FROZEN"})


@dataclass(frozen=True)
class TransferContext:
    amount: Decimal
    from_account_status: str | None
    to_account_status: str | None
    recent_transfer_count: int  # approved transfers from the source account inside the velocity window


@dataclass(frozen=True)
class RuleViolation:
    code: str
    risk_score: int
    message: str


@dataclass(frozen=True)
class FraudVerdict:
    decision: str  # "APPROVED" | "REJECTED"
    risk_score: int
    reason: str
    message: str
    triggered_rules: tuple[str, ...] = ()


class FraudRule(ABC):
    code: str
    risk_score: int
    description: str

    @abstractmethod
    def check(self, ctx: TransferContext) -> RuleViolation | None:
        """Return a violation if the transfer breaks this rule, otherwise None."""

    def violation(self, message: str) -> RuleViolation:
        return RuleViolation(self.code, self.risk_score, message)


class InvalidAmountRule(FraudRule):
    code = "INVALID_AMOUNT"
    risk_score = 100
    description = "Rejects transfers whose amount is zero or negative."

    def check(self, ctx: TransferContext) -> RuleViolation | None:
        if ctx.amount <= 0:
            return self.violation(f"Amount {ctx.amount} TRY is not a positive value")
        return None


class BlockedAccountRule(FraudRule):
    code = "BLACKLISTED_OR_FROZEN_ACCOUNT"
    risk_score = 95
    description = "Rejects transfers in which the source or destination account is BLACKLISTED or FROZEN."

    def check(self, ctx: TransferContext) -> RuleViolation | None:
        blocked = [
            f"{side} account is {status}"
            for side, status in (("source", ctx.from_account_status), ("destination", ctx.to_account_status))
            if status in BLOCKED_STATUSES
        ]
        return self.violation("; ".join(blocked).capitalize()) if blocked else None


class HighAmountRule(FraudRule):
    risk_score = 90

    def __init__(self, limit: Decimal) -> None:
        self.limit = limit
        self.code = f"AMOUNT_EXCEEDS_{limit:.0f}_LIMIT"  # AMOUNT_EXCEEDS_50000_LIMIT by default
        self.description = f"Rejects single transfers above {limit:,.0f} TRY."

    def check(self, ctx: TransferContext) -> RuleViolation | None:
        if ctx.amount > self.limit:
            return self.violation(f"Amount {ctx.amount:,.2f} TRY exceeds the {self.limit:,.0f} TRY single-transfer limit")
        return None


class VelocityRule(FraudRule):
    code = "VELOCITY_LIMIT_EXCEEDED"
    risk_score = 85

    def __init__(self, max_transfers: int, window_seconds: int) -> None:
        self.max_transfers = max_transfers
        self.window_seconds = window_seconds
        self.description = (
            f"Rejects a transfer when the source account already made {max_transfers} or more "
            f"approved transfers in the last {window_seconds} seconds (rapid burst)."
        )

    def check(self, ctx: TransferContext) -> RuleViolation | None:
        if ctx.recent_transfer_count >= self.max_transfers:
            return self.violation(
                f"{ctx.recent_transfer_count} transfers from this account were approved in the last "
                f"{self.window_seconds} s (limit: {self.max_transfers})"
            )
        return None


class FraudRuleEngine:
    def __init__(self, rules: Sequence[FraudRule], amount_limit: Decimal) -> None:
        self.rules = tuple(rules)
        self.amount_limit = amount_limit

    def evaluate(self, ctx: TransferContext) -> FraudVerdict:
        violations = [violation for rule in self.rules if (violation := rule.check(ctx)) is not None]
        if violations:
            primary = max(violations, key=lambda violation: violation.risk_score)
            return FraudVerdict(
                decision="REJECTED",
                risk_score=primary.risk_score,
                reason=primary.code,
                message=primary.message,
                triggered_rules=tuple(violation.code for violation in violations),
            )
        return FraudVerdict("APPROVED", self._baseline_risk(ctx), "ALL_CHECKS_PASSED", "No fraud rule was triggered")

    def _baseline_risk(self, ctx: TransferContext) -> int:
        # Informational score for approved transfers: grows with amount and recent activity, capped at 60.
        amount_share = min(Decimal(1), ctx.amount / self.amount_limit)
        return min(60, int(5 + 40 * amount_share + 10 * ctx.recent_transfer_count))


def build_rule_engine(amount_limit: Decimal, velocity_max_transfers: int, velocity_window_seconds: int) -> FraudRuleEngine:
    return FraudRuleEngine(
        rules=(
            InvalidAmountRule(),
            BlockedAccountRule(),
            HighAmountRule(amount_limit),
            VelocityRule(velocity_max_transfers, velocity_window_seconds),
        ),
        amount_limit=amount_limit,
    )
