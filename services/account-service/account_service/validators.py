"""Pure validation helpers (no I/O), so they are trivial to unit test."""

from __future__ import annotations

import secrets


def _iban_to_integer(text: str) -> int:
    # ISO 13616: letters become numbers (A=10 ... Z=35), digits stay as they are.
    return int("".join(str(int(char, 36)) for char in text))


def build_tr_iban(bank_code: str, account_digits: str) -> str:
    """Build a Turkish IBAN: TR + 2 check digits + 5-digit bank code + '0' + 16-digit account no."""
    bban = f"{bank_code}0{account_digits}"
    check_digits = 98 - _iban_to_integer(bban + "TR00") % 97
    return f"TR{check_digits:02d}{bban}"


def is_valid_iban(iban: str) -> bool:
    iban = iban.replace(" ", "").upper()
    if len(iban) < 15 or not iban.isalnum():
        return False
    return _iban_to_integer(iban[4:] + iban[:4]) % 97 == 1


def random_account_digits() -> str:
    return f"{secrets.randbelow(10**16):016d}"


def is_valid_tckn(value: str) -> bool:
    """Validate a Turkish national identity number (T.C. Kimlik No) including both check digits."""
    if len(value) != 11 or not value.isdigit() or value[0] == "0":
        return False
    d = [int(char) for char in value]
    tenth = ((d[0] + d[2] + d[4] + d[6] + d[8]) * 7 - (d[1] + d[3] + d[5] + d[7])) % 10
    eleventh = sum(d[:10]) % 10
    return d[9] == tenth and d[10] == eleventh


def mask_national_id(value: str) -> str:
    """Never expose a full national ID over the API (privacy by design)."""
    return value[:2] + "*" * (len(value) - 4) + value[-2:]
