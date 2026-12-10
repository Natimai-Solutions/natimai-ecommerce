"""Shared fixtures of the API tests (mocked session)."""

from __future__ import annotations

from typing import Any

import pytest

from app.api.routes import cart as cart_routes
from app.features.order.services import checkout, checkout_pricing
from app.features.product.services.pack_discounts import PackDiscounts


@pytest.fixture(autouse=True)
def _no_pack_discount(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checkout looks for whole configurations (lot D2) with a query a
    mocked session cannot answer: none here. The real computation is covered
    on a real database (integration/test_pack_discounts.py)."""

    async def none(*_args: Any, **_kwargs: Any) -> PackDiscounts:
        return PackDiscounts()

    monkeypatch.setattr(checkout, "cart_pack_discounts", none)
    monkeypatch.setattr(checkout_pricing, "cart_pack_discounts", none)


@pytest.fixture(autouse=True)
def _no_unavailable_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cart marks its lines gone on quote (lot C) with a query a mocked
    session cannot answer: none here. Covered on a real database
    (integration/test_quote_only_cart.py)."""

    async def none(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(cart_routes, "_unavailable_lines", none)
    # Nor the customer's open quotes (their quoted prices keep a line of an
    # accepted quote orderable): integration/test_quote_only_products.py.
    monkeypatch.setattr(cart_routes, "_quoted_unit_prices", none)
    # Nor whether each line follows the import mode (every line does, by
    # default): integration/test_import_freight_parity.py.
    monkeypatch.setattr(cart_routes, "_import_priced", none)
