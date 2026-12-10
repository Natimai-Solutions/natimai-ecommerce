from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.api.routes.cart import checkout_my_cart
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.models.cart import CheckoutRequest
from app.features.order.crud.order_crud import crud_order
from app.features.order.crud.order_line_crud import crud_order_line
from app.features.payment.crud.payment import crud_payment
from app.features.user.models.user import User


@pytest.fixture(autouse=True)
def _no_delivery_mode_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """These mock sessions serve no shipping route: no mode to require."""
    monkeypatch.setattr(
        "app.features.order.services.checkout.delivery_modes_offered",
        AsyncMock(return_value=False),
    )
    # …nor any import route: the mode recorded on the order line is none.
    monkeypatch.setattr(
        "app.features.order.services.checkout.line_level", AsyncMock(return_value=None)
    )


@pytest.fixture(autouse=True)
def _stub_order_number(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checkout draws its order number from a PostgreSQL sequence (M5).

    These tests run on a mocked session, so the allocation is stubbed here;
    the numbering itself is covered by test_invoice_numbering_and_pdf.py and
    the integration suite.
    """
    monkeypatch.setattr(
        "app.features.order.services.checkout.allocate_order_number",
        AsyncMock(return_value="CMD-2026-00001"),
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_checkout_creates_order_payment_and_marks_cart_checked_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid4()
    cart_id = uuid4()
    order_id = uuid4()
    payment_id = uuid4()
    product_id = uuid4()

    current_user = cast(User, SimpleNamespace(id=user_id))
    session = AsyncMock()
    session.add = Mock()

    cart = SimpleNamespace(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=2,
        unit_price=Decimal("10.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("10.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
    )

    order_status = SimpleNamespace(id=uuid4())
    payment_status = SimpleNamespace(id=uuid4())
    order = SimpleNamespace(id=order_id, total_amount=Decimal("0.00"))
    payment = SimpleNamespace(id=payment_id, payment_status_id=None)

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
        "app.features.order.services.checkout._get_or_create_order_pending_status",
        AsyncMock(return_value=order_status),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout",
        AsyncMock(return_value=None),
    )
    create_order_mock = AsyncMock(return_value=order)
    monkeypatch.setattr(
        crud_order,
        "create_draft",
        create_order_mock,
    )
    monkeypatch.setattr(
        crud_order_line,
        "create_draft",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_payment_pending_status",
        AsyncMock(return_value=payment_status),
    )
    monkeypatch.setattr(
        crud_payment,
        "create_draft",
        AsyncMock(return_value=payment),
    )
    # resolve_default_price_group queries through the raw session, which an
    # AsyncMock cannot serve (result.first() would be a stray coroutine).
    monkeypatch.setattr(
        "app.features.order.services.checkout.resolve_default_price_group",
        AsyncMock(return_value=None),
    )
    # Same for the grouped-departure attachment (real queries live in
    # tests/integration/test_grouped_departures.py).
    monkeypatch.setattr(
        "app.features.order.services.checkout.crud_grouped_departure.get_next_open",
        AsyncMock(return_value=None),
    )
    # Same for the per-declaration customs fees (F3) — covered on their own in
    # test_checkout_customs_declaration_fee.py.
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )

    response = await checkout_my_cart(
        session=session,
        current_user=current_user,
        payload=CheckoutRequest(
            shipping_address="Papeete", notes="RAS", cgv_accepted=True
        ),
    )

    assert response.order_id == order_id
    assert response.payment_id == payment_id
    assert response.cart_id == cart_id
    assert response.item_count == 1
    assert response.total_amount == Decimal("20")

    assert create_order_mock.await_args is not None
    order_create = create_order_mock.await_args.kwargs["data"]

    assert payment.payment_status_id == payment_status.id
    assert order_create.subtotal_amount == Decimal("20")
    assert order_create.total_fees_amount == Decimal("0")
    assert order_create.total_amount == Decimal("20")
    # Proof of acceptance is snapshotted on the order, not just in the SPA.
    assert order_create.cgv_accepted_at is not None
    assert order_create.cgv_version == settings.CGV_VERSION
    assert cart.is_checked_out is True
    assert item.is_active is False

    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


@pytest.mark.anyio
async def test_checkout_refuses_without_cgv_acceptance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checkbox in the SPA is not the guard — the API is.

    Nothing must be written: no order, no payment, no stock reservation. The
    refusal happens before the transaction opens.
    """
    user_id = uuid4()
    cart_id = uuid4()
    product_id = uuid4()

    session = AsyncMock()
    session.add = Mock()
    current_user = cast(User, SimpleNamespace(id=user_id))

    cart = SimpleNamespace(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=2,
        unit_price=Decimal("10.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("10.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
    )

    monkeypatch.setattr(
        crud_cart, "get_active_cart_by_user", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        crud_cart_item, "get_by_cart_id", AsyncMock(return_value=[item])
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    create_order_mock = AsyncMock()
    monkeypatch.setattr(crud_order, "create_draft", create_order_mock)
    reserve_stock = AsyncMock(return_value=[])
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout", reserve_stock
    )
    # Priced before the CGV check; queries the raw session, which an AsyncMock
    # cannot serve (see test_checkout_customs_declaration_fee.py for its tests).
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )

    with pytest.raises(AppError) as exc_info:
        await checkout_my_cart(
            session=session,
            current_user=current_user,
            payload=CheckoutRequest(shipping_address="Papeete"),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "cart.cgv.not_accepted"
    create_order_mock.assert_not_awaited()
    reserve_stock.assert_not_awaited()
    session.commit.assert_not_awaited()
    assert cart.is_checked_out is False


@pytest.mark.anyio
async def test_checkout_with_payment_method_runs_single_payment_initiation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When payment_method_id is supplied, checkout creates the order AND runs the
    provider initiation in one transaction (no pending placeholder payment)."""
    user_id = uuid4()
    cart_id = uuid4()
    order_id = uuid4()
    payment_id = uuid4()
    product_id = uuid4()
    method_id = uuid4()

    current_user = cast(User, SimpleNamespace(id=user_id, price_group_id=None))
    session = AsyncMock()
    session.add = Mock()

    cart = SimpleNamespace(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=1,
        unit_price=Decimal("100.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("100.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
    )
    order = SimpleNamespace(id=order_id, total_amount=Decimal("0.00"))
    payment = SimpleNamespace(id=payment_id, payment_status_id=uuid4())

    monkeypatch.setattr(
        crud_cart, "get_active_cart_by_user", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        crud_cart_item, "get_by_cart_id", AsyncMock(return_value=[item])
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_order_pending_status",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(crud_order, "create_draft", AsyncMock(return_value=order))
    monkeypatch.setattr(
        crud_order_line,
        "create_draft",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )

    # The placeholder path must NOT be taken.
    placeholder_status = AsyncMock()
    placeholder_payment = AsyncMock()
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_payment_pending_status",
        placeholder_status,
    )
    monkeypatch.setattr(crud_payment, "create_draft", placeholder_payment)

    init_mock = AsyncMock(
        return_value=SimpleNamespace(
            payment=payment,
            provider_code="manual_check",
            provider_reference="REF-1",
            form_token=None,
            server_url=None,
            public_key=None,
            redirect_url=None,
            instructions="Réglez par chèque à l'ordre de…",
        )
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.initiate_payment_for_method", init_mock
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.resolve_default_price_group",
        AsyncMock(return_value=None),
    )
    # Same for the grouped-departure attachment (real queries live in
    # tests/integration/test_grouped_departures.py).
    monkeypatch.setattr(
        "app.features.order.services.checkout.crud_grouped_departure.get_next_open",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )

    # The fee is now read from the PaymentMethod row; a mocked session cannot
    # serve that lookup, and the resolution itself is covered by
    # test_checkout_payment_fee.py.
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing._resolve_payment_fee",
        AsyncMock(return_value=Decimal("0.00")),
    )

    response = await checkout_my_cart(
        session=session,
        current_user=current_user,
        payload=CheckoutRequest(
            shipping_address="Papeete",
            payment_method_id=method_id,
            cgv_accepted=True,
        ),
    )

    assert response.order_id == order_id
    assert response.payment_id == payment_id
    assert response.provider_code == "manual_check"
    assert response.instructions == "Réglez par chèque à l'ordre de…"

    # Single payment: the provider initiation ran, the placeholder did not.
    init_mock.assert_awaited_once()
    assert init_mock.await_args is not None
    assert init_mock.await_args.kwargs["payment_method_id"] == method_id
    assert init_mock.await_args.kwargs["order_id"] == order_id
    placeholder_status.assert_not_awaited()
    placeholder_payment.assert_not_awaited()
    session.commit.assert_awaited_once()


class _ExpiringRow(SimpleNamespace):
    """A row that behaves like an ORM instance under asyncio: once the session
    commits or rolls back it is expired, and reading it raises (a lazy load is
    a MissingGreenlet) until it is refreshed."""

    def __getattribute__(self, name: str) -> object:
        state = object.__getattribute__(self, "__dict__")
        if state.get("expired") and not name.startswith("__"):
            raise RuntimeError(f"lazy load of {name!r} on an expired row")
        return object.__getattribute__(self, name)


@pytest.mark.anyio
@pytest.mark.parametrize("provider_fails", [False, True])
async def test_the_card_provider_is_called_after_the_order_commits(
    monkeypatch: pytest.MonkeyPatch, provider_fails: bool
) -> None:
    """Functional audit, D5: the card provider (up to 30 s) was called inside
    the transaction that holds the stock rows locked. It is now called after
    the order commits; a provider that fails leaves the order placed, to be
    paid from its page.

    The rows expire at each commit and rollback, as they do on a real session:
    the response of a committed order was built from expired rows, a 500
    (relecture du 17/11/2026)."""
    user_id = uuid4()
    cart_id = uuid4()
    order_id = uuid4()
    payment_id = uuid4()
    product_id = uuid4()
    method_id = uuid4()

    current_user = cast(User, SimpleNamespace(id=user_id, price_group_id=None))
    session = AsyncMock()
    session.add = Mock()

    cart = _ExpiringRow(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=1,
        unit_price=Decimal("100.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("100.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
    )
    order = _ExpiringRow(
        id=order_id,
        order_number="CMD-2026-00001",
        grouped_departure_id=None,
        total_amount=Decimal("0.00"),
    )
    payment = _ExpiringRow(id=payment_id, payment_status_id=uuid4())
    rows = (cart, order, payment)

    async def expire_all(*_args: object, **_kwargs: object) -> None:
        for row in rows:
            object.__getattribute__(row, "__dict__")["expired"] = True

    async def refresh(row: object, *_args: object, **_kwargs: object) -> None:
        object.__getattribute__(row, "__dict__")["expired"] = False

    session.commit.side_effect = expire_all
    session.rollback.side_effect = expire_all
    session.refresh.side_effect = refresh

    monkeypatch.setattr(
        crud_cart, "get_active_cart_by_user", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        crud_cart_item, "get_by_cart_id", AsyncMock(return_value=[item])
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_order_pending_status",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(crud_order, "create_draft", AsyncMock(return_value=order))
    monkeypatch.setattr(
        crud_order_line,
        "create_draft",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )

    # The placeholder path must NOT be taken.
    placeholder_status = AsyncMock()
    placeholder_payment = AsyncMock()
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_payment_pending_status",
        placeholder_status,
    )
    monkeypatch.setattr(crud_payment, "create_draft", placeholder_payment)

    init_mock = AsyncMock(
        return_value=SimpleNamespace(
            payment=payment,
            provider_code="payzen",
            provider_reference="REF-1",
            form_token=None,
            server_url=None,
            public_key=None,
            redirect_url=None,
            instructions=None,
            pending_api_request=object(),
        )
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.initiate_payment_for_method", init_mock
    )
    calls: list[int] = []

    async def complete(_session: object, _result: object) -> object:
        # The order is already committed when the provider is called.
        calls.append(session.commit.await_count)
        if provider_fails:
            raise RuntimeError("PayZen timeout")
        return SimpleNamespace(
            payment=payment,
            provider_code="payzen",
            provider_reference="TX-1",
            form_token="FORM",
            server_url="https://pz",
            public_key="pk",
            redirect_url=None,
            instructions=None,
        )

    monkeypatch.setattr(
        "app.features.order.services.checkout.complete_api_initiation", complete
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.resolve_default_price_group",
        AsyncMock(return_value=None),
    )
    # Same for the grouped-departure attachment (real queries live in
    # tests/integration/test_grouped_departures.py).
    monkeypatch.setattr(
        "app.features.order.services.checkout.crud_grouped_departure.get_next_open",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )

    # The fee is now read from the PaymentMethod row; a mocked session cannot
    # serve that lookup, and the resolution itself is covered by
    # test_checkout_payment_fee.py.
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing._resolve_payment_fee",
        AsyncMock(return_value=Decimal("0.00")),
    )

    response = await checkout_my_cart(
        session=session,
        current_user=current_user,
        payload=CheckoutRequest(
            shipping_address="Papeete",
            payment_method_id=method_id,
            cgv_accepted=True,
        ),
    )

    assert response.order_id == order_id
    assert response.payment_id == payment_id
    assert response.cart_id == cart_id
    assert init_mock.await_args is not None
    assert init_mock.await_args.kwargs["defer_api_call"] is True
    assert calls == [1]  # called once, after the order's commit
    if provider_fails:
        assert response.payment_start_failed is True
        assert response.form_token is None
        session.rollback.assert_awaited_once()
    else:
        assert response.payment_start_failed is False
        assert response.form_token == "FORM"
        assert session.commit.await_count == 2


@pytest.mark.anyio
async def test_checkout_rejects_missing_active_cart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncMock()
    session.add = Mock()
    current_user = cast(User, SimpleNamespace(id=uuid4()))

    monkeypatch.setattr(
        crud_cart,
        "get_active_cart_by_user",
        AsyncMock(return_value=None),
    )

    with pytest.raises(AppError) as exc_info:
        await checkout_my_cart(
            session=session,
            current_user=current_user,
            payload=CheckoutRequest(),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "cart.active.not_found"
    assert exc_info.value.details == {"user_id": str(current_user.id)}


@pytest.mark.anyio
async def test_checkout_rejects_empty_cart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid4()
    session = AsyncMock()
    session.add = Mock()
    current_user = cast(User, SimpleNamespace(id=user_id))
    cart = SimpleNamespace(
        id=uuid4(),
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )

    monkeypatch.setattr(
        crud_cart,
        "get_active_cart_by_user",
        AsyncMock(return_value=cart),
    )
    monkeypatch.setattr(
        crud_cart_item,
        "get_by_cart_id",
        AsyncMock(return_value=[]),
    )

    with pytest.raises(AppError) as exc_info:
        await checkout_my_cart(
            session=session,
            current_user=current_user,
            payload=CheckoutRequest(),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "cart.empty"
    assert exc_info.value.details == {"cart_id": str(cart.id)}


@pytest.mark.anyio
async def test_checkout_rolls_back_when_stock_reservation_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid4()
    cart_id = uuid4()
    product_id = uuid4()

    session = AsyncMock()
    session.add = Mock()
    current_user = cast(User, SimpleNamespace(id=user_id))

    cart = SimpleNamespace(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=1,
        unit_price=Decimal("9.99"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("9.99"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
    )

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
        "app.features.order.services.checkout._get_or_create_order_pending_status",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        crud_order,
        "create_draft",
        AsyncMock(
            return_value=SimpleNamespace(id=uuid4(), total_amount=Decimal("0.00"))
        ),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout",
        AsyncMock(
            side_effect=AppError(
                code="cart.stock.insufficient",
                status_code=409,
                message="Insufficient stock",
                details={"product_id": str(product_id)},
            )
        ),
    )
    # Reached before the stock reservation raises; queries the raw session,
    # which an AsyncMock cannot serve (result.first() would be a stray coroutine).
    monkeypatch.setattr(
        "app.features.order.services.checkout.resolve_default_price_group",
        AsyncMock(return_value=None),
    )
    # Same for the grouped-departure attachment (real queries live in
    # tests/integration/test_grouped_departures.py).
    monkeypatch.setattr(
        "app.features.order.services.checkout.crud_grouped_departure.get_next_open",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )

    with pytest.raises(AppError) as exc_info:
        await checkout_my_cart(
            session=session,
            current_user=current_user,
            payload=CheckoutRequest(cgv_accepted=True),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "cart.stock.insufficient"
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_checkout_applies_a_promo_code_and_consumes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The code lowers the total, lands on the order and the lines, and takes a use."""
    from app.features.discount.services.checkout_discount import AppliedDiscount

    user_id = uuid4()
    cart_id = uuid4()
    product_id = uuid4()
    discount_id = uuid4()
    current_user = cast(User, SimpleNamespace(id=user_id))
    session = AsyncMock()
    session.add = Mock()
    cart = SimpleNamespace(
        id=cart_id,
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart_id,
        product_id=product_id,
        quantity=2,
        unit_price=Decimal("1000.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=product_id,
        base_price=Decimal("1000.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0.00"),
        category_id=None,
    )
    order = SimpleNamespace(id=uuid4(), total_amount=Decimal("0.00"))
    payment = SimpleNamespace(id=uuid4(), payment_status_id=None)

    monkeypatch.setattr(
        crud_cart, "get_active_cart_by_user", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        crud_cart_item, "get_by_cart_id", AsyncMock(return_value=[item])
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_order_pending_status",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.reserve_stock_for_checkout",
        AsyncMock(return_value=None),
    )
    create_order_mock = AsyncMock(return_value=order)
    monkeypatch.setattr(crud_order, "create_draft", create_order_mock)
    create_line_mock = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(crud_order_line, "create_draft", create_line_mock)
    monkeypatch.setattr(
        "app.features.order.services.checkout._get_or_create_payment_pending_status",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(crud_payment, "create_draft", AsyncMock(return_value=payment))
    monkeypatch.setattr(
        "app.features.order.services.checkout.resolve_default_price_group",
        AsyncMock(return_value=None),
    )
    # The grouped-departure attachment queries the raw session too.
    monkeypatch.setattr(
        "app.features.order.services.checkout.crud_grouped_departure.get_next_open",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.customs_declaration_fees",
        AsyncMock(return_value=[]),
    )
    applied = AppliedDiscount(
        discount_id=discount_id,
        code="RENTREE10",
        label="Rentrée",
        amount=Decimal("200"),
        line_amounts={item.id: Decimal("200")},
    )
    resolve_mock = AsyncMock(return_value=applied)
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.resolve_coupon", resolve_mock
    )
    consume_mock = AsyncMock()
    monkeypatch.setattr(
        "app.features.order.services.checkout.consume_coupon", consume_mock
    )

    response = await checkout_my_cart(
        session=session,
        current_user=current_user,
        payload=CheckoutRequest(
            shipping_address="Papeete", cgv_accepted=True, discount_code="rentree10"
        ),
    )

    assert response.subtotal_amount == Decimal("2000")
    assert response.discount_amount == Decimal("200")
    assert response.discount_code == "RENTREE10"
    assert response.total_amount == Decimal("1800")
    assert create_order_mock.await_args is not None
    order_create = create_order_mock.await_args.kwargs["data"]
    assert order_create.discount_id == discount_id
    assert order_create.discount_code == "RENTREE10"
    assert order_create.discount_amount == Decimal("200")
    assert order_create.total_amount == Decimal("1800")
    assert create_line_mock.await_args is not None
    line_create = create_line_mock.await_args.kwargs["data"]
    assert line_create.discount_amount == Decimal("200")
    consume_mock.assert_awaited_once_with(session, discount_id=discount_id)
    assert resolve_mock.await_args is not None
    assert resolve_mock.await_args.kwargs["code"] == "rentree10"


@pytest.mark.anyio
async def test_checkout_refuses_a_bad_promo_code_before_touching_anything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.features.discount.services.checkout_discount import DiscountRefused

    user_id = uuid4()
    cart = SimpleNamespace(
        id=uuid4(),
        user_id=user_id,
        currency="XPF",
        total_amount=Decimal("0.00"),
        is_checked_out=False,
    )
    item = SimpleNamespace(
        id=uuid4(),
        cart_id=cart.id,
        product_id=uuid4(),
        quantity=1,
        unit_price=Decimal("1000.00"),
        is_active=True,
    )
    product = SimpleNamespace(
        id=item.product_id,
        base_price=Decimal("1000.00"),
        is_active=True,
        is_admin_active=True,
        is_supplier_managed=False,
        supplier_quantity=Decimal("0"),
    )
    session = AsyncMock()
    session.add = Mock()
    monkeypatch.setattr(
        crud_cart, "get_active_cart_by_user", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        crud_cart_item, "get_by_cart_id", AsyncMock(return_value=[item])
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout.get_active_product_or_404",
        AsyncMock(return_value=product),
    )
    monkeypatch.setattr(
        "app.features.order.services.checkout_pricing.resolve_coupon",
        AsyncMock(side_effect=DiscountRefused("expired", "Ce code a expiré")),
    )
    create_order_mock = AsyncMock()
    monkeypatch.setattr(crud_order, "create_draft", create_order_mock)

    with pytest.raises(AppError) as raised:
        await checkout_my_cart(
            session=session,
            current_user=cast(User, SimpleNamespace(id=user_id)),
            payload=CheckoutRequest(
                shipping_address="Papeete", cgv_accepted=True, discount_code="OLD"
            ),
        )
    assert raised.value.code == "checkout.discount.refused"
    assert raised.value.status_code == 400
    assert "expiré" in raised.value.message
    create_order_mock.assert_not_awaited()
