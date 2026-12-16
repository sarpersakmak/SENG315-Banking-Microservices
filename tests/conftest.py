"""Pytest fixtures. Every test gets a brand-new system with four fresh SQLite databases."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from support import BankingSystem, banking_system


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def system(tmp_path) -> AsyncIterator[BankingSystem]:
    async with banking_system(tmp_path) as running_system:
        yield running_system
