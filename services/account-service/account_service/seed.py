"""Demo accounts, so a fresh deployment can be demonstrated immediately."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Account, AccountStatus, LedgerEntryType
from .service import apply_entry
from .validators import build_tr_iban


@dataclass(frozen=True)
class DemoAccount:
    account_digits: str
    owner_name: str
    national_id: str  # synthetic numbers that merely satisfy the checksum
    opening_balance: Decimal
    status: AccountStatus


DEMO_ACCOUNTS = (
    DemoAccount("1000000000000001", "Deniz Cantürk", "10000000146", Decimal("25000.00"), AccountStatus.ACTIVE),
    DemoAccount("1000000000000002", "Alperen Sarıerikli", "21504087366", Decimal("10000.00"), AccountStatus.ACTIVE),
    # High-value customer: lets the demo trigger the "> 50,000 TRY" fraud rule.
    DemoAccount("1000000000000003", "Elif Kurtaran Özbudak", "34820176584", Decimal("150000.00"), AccountStatus.ACTIVE),
    # Blacklisted customer: any transfer touching this account is rejected by the Fraud Service.
    DemoAccount("1000000000000004", "Elif Ünal Çayır", "58371029410", Decimal("7500.00"), AccountStatus.BLACKLISTED),
)


def seed_demo_accounts(session: Session, bank_code: str) -> int:
    """Insert the demo accounts once, and only into an empty database."""
    if session.scalar(select(func.count()).select_from(Account)):
        return 0
    for demo in DEMO_ACCOUNTS:
        account = Account(
            account_number=build_tr_iban(bank_code, demo.account_digits),
            owner_name=demo.owner_name,
            national_id=demo.national_id,
            balance=Decimal("0.00"),
            currency="TRY",
            status=AccountStatus.ACTIVE,
        )
        session.add(account)
        session.flush()
        apply_entry(session, account, LedgerEntryType.OPENING_DEPOSIT, demo.opening_balance, f"SEED-{account.id}")
        account.status = demo.status
    session.commit()
    return len(DEMO_ACCOUNTS)
