"""Shared fixtures of the API tests (mocked session)."""

from __future__ import annotations

from typing import Any

import pytest

from app.api.routes import cart as cart_routes
from app.features.product.services.pack_discounts import PackDiscounts


@pytest.fixture(autouse=True)
def _no_pack_discount(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checkout looks for whole configurations (lot D2) with a query a
    mocked session cannot answer: none here. The real computation is covered
    on a real database (integration/test_pack_discounts.py)."""

    async def none(*_args: Any, **_kwargs: Any) -> PackDiscounts:
        return PackDiscounts()

    monkeypatch.setattr(cart_routes, "cart_pack_discounts", none)
