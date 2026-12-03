from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.api.routes.cart import (
    _format_guest_quote_support_email,
    create_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.crud.quote_request import crud_quote_request
from app.features.cart.models.quote_request import QuoteRequestSubmit
from app.features.user.models.user import User


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_quote_request_requires_support_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncMock()
    current_user = cast(
        User,
        SimpleNamespace(
            id=uuid4(),
            email="user@example.com",
            full_name="User",
            phone="123456",
        ),
    )

    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "")

    with pytest.raises(AppError) as exc_info:
        await create_quote_request(
            session=session,
            current_user=current_user,
            payload=QuoteRequestSubmit(),
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "cart.quote.unavailable"
    assert exc_info.value.details == {"setting": "EMAIL_SUPPORT"}


@pytest.mark.anyio
async def test_quote_request_persists_and_notifies_support(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid4()
    cart_id = uuid4()
    item_id = uuid4()
    product_id = uuid4()

    session = AsyncMock()
    current_user = cast(
        User,
        SimpleNamespace(
            id=user_id,
            email="user@example.com",
            full_name="User",
            phone="123456",
        ),
    )
    cart = SimpleNamespace(id=cart_id, user_id=user_id, currency="XPF")
    item = SimpleNamespace(
        id=item_id,
        cart_id=cart_id,
        product_id=product_id,
        quantity=2,
        unit_price=Decimal("10.00"),
    )
    product = SimpleNamespace(id=product_id, name="Laptop")
    quote_request = SimpleNamespace(id=uuid4(), status="requested")

    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.com")
    monkeypatch.setattr(
        crud_cart,
        "get_active_cart_by_user",
        AsyncMock(return_value=cart),
    )
    monkeypatch.setattr(
        crud_cart_item,
        "get_by_cart_id",
        AsyncMock(return_value=[item]),
    )
    monkeypatch.setattr(
        "app.api.routes.cart._resolve_product",
        AsyncMock(return_value=(product, False)),
    )
    monkeypatch.setattr(
        crud_quote_request,
        "create_draft",
        AsyncMock(return_value=quote_request),
    )
    monkeypatch.setattr(
        "app.api.routes.cart._send_quote_support_email",
        AsyncMock(return_value=True),
    )
    # The request's conversation (messaging) is covered by the integration
    # tests (test_messaging_links.py): out of this mocked session's reach.
    open_conversation = AsyncMock(return_value=None)
    monkeypatch.setattr("app.api.routes.cart.open_for_quote", open_conversation)

    response = await create_quote_request(
        session=session,
        current_user=current_user,
        payload=QuoteRequestSubmit(
            shipping_address="Papeete",
            notes="Merci",
        ),
    )

    assert response.quote_request_id == quote_request.id
    assert response.email_delivered is True
    assert "support notified" in response.message


def test_guest_quote_email_html_contains_image_line_items() -> None:
    subject, text_body, html_body = _format_guest_quote_support_email(
        customer_email="client@example.com",
        customer_name="Client Test",
        customer_phone="000000",
        currency="XPF",
        item_snapshots=[
            {
                "product_id": "prod_1",
                "product_name": "Laptop Test",
                "image_url": "https://cdn.example.com/laptop.png",
                "quantity": "2",
                "unit_price": "1000.00",
                "line_total": "2000.00",
            }
        ],
        subtotal_amount=Decimal("2000.00"),
        shipping_address="Papeete",
        notes="Urgent",
    )

    assert "Demande de devis" in subject
    assert "client@example.com" in subject
    assert "Laptop Test" in text_body
    assert "<img" in html_body
    assert "Laptop Test" in html_body
    assert "2\u202f000 XPF" in html_body
