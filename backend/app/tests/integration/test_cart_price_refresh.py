"""Integration (real DB): the cart re-prices its lines when it is read.

A cart line keeps the price of the day it was added (``CartItem.unit_price``);
a customer coming back after a price change saw the old price until the
checkout refused it (``cart.price.changed``) at the last step. Reading the
cart now prices each line again, with the checkout's rule, updates the line
and reports the move once (``price_changes``). A line of an issued quote
keeps its quoted price; the checkout still refuses a drift that happens
between the read and the payment.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import issue_quote_request
from app.api.routes.cart import (
    checkout_my_cart,
    get_guest_cart,
    get_my_cart,
    replace_guest_cart_items,
    replace_my_cart_items,
)
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart
from app.features.cart.models.cart import (
    CartDetailPublic,
    CartReplaceRequest,
    CheckoutRequest,
)
from app.features.cart.models.quote_request import QuoteContext
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.models.inventory import Inventory
from app.features.product.models.product import PricingMode, Product
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio

GUEST_TOKEN_PREFIX = "g-price-refresh-"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _deliver(**_: Any) -> bool:
        return True

    async def _nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(quote_direct, "_send_quote_support_email", _deliver)
    monkeypatch.setattr(cart_routes, "_send_quote_support_email", _deliver)
    monkeypatch.setattr(cart_routes, "refresh_supplier_availability", _nothing)


def _request() -> Request:
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.9"))
    )


async def _seed(session: AsyncSession) -> SimpleNamespace:
    def product(name: str, price: str) -> Product:
        return Product(
            name=name,
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal(price),
            is_supplier_managed=False,
            supplier_name="shop",
            supplier_sku=f"s-{uuid.uuid4().hex[:6]}",
        )

    disk = product("Disque 8 To", "12300")
    screen = product("Écran 27 pouces", "45000")
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([disk, screen, buyer, admin])
    await session.flush()
    for item in (disk, screen):
        session.add(
            Inventory(
                product_id=item.id,
                quantity=Decimal("10.00"),
                compute_from_movements=False,
            )
        )
    seed = SimpleNamespace(
        disk=disk.id,
        screen=screen.id,
        buyer=buyer.id,
        admin=cast(
            User, SimpleNamespace(id=admin.id, email=admin.email, full_name="Admin")
        ),
    )
    await session.commit()
    return seed


async def _buyer(session: AsyncSession, seed: SimpleNamespace) -> User:
    user = await session.get(User, seed.buyer)
    assert user is not None
    return user


async def _set_price(session: AsyncSession, product_id: uuid.UUID, price: str) -> None:
    """The catalogue moves (a new price typed, a supplier sync, FX…)."""
    product = await session.get(Product, product_id)
    assert product is not None
    # A cart read keeps the customer's price on the instance without marking
    # it dirty; the stored reference price is what moves here.
    await session.refresh(product)
    product.base_price = Decimal(price)
    session.add(product)
    await session.commit()
    # The reference prices cached for this session's requests are stale now.
    session.info.pop("cart_reference_prices", None)


def _cart(*lines: tuple[uuid.UUID, int]) -> CartReplaceRequest:
    return CartReplaceRequest.model_validate(
        {"items": [{"product_id": str(pid), "quantity": qty} for pid, qty in lines]}
    )


def _changes(detail: CartDetailPublic) -> list[tuple[uuid.UUID, str, Decimal, Decimal]]:
    return [
        (
            change.product_id,
            change.product_name,
            change.previous_unit_price,
            change.current_unit_price,
        )
        for change in detail.price_changes
    ]


def _prices(detail: CartDetailPublic) -> dict[uuid.UUID, Decimal]:
    return {line.product_id: line.unit_price for line in detail.items}


async def test_a_price_down_then_up_is_shown_on_the_next_read_once(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.disk, 2), (seed.screen, 1)),
    )

    await _set_price(db_session, seed.disk, "11900")
    first = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert _changes(first) == [
        (seed.disk, "Disque 8 To", Decimal("12300"), Decimal("11900"))
    ]
    assert _prices(first) == {
        seed.disk: Decimal("11900"),
        seed.screen: Decimal("45000"),
    }
    assert first.total_amount == Decimal("68800")

    # Told once: the next read finds the line up to date.
    again = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert again.price_changes == []
    assert _prices(again)[seed.disk] == Decimal("11900")

    await _set_price(db_session, seed.disk, "12500")
    up = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert _changes(up) == [
        (seed.disk, "Disque 8 To", Decimal("11900"), Decimal("12500"))
    ]
    assert up.total_amount == Decimal("70000")
    stored = await crud_cart.get_active_cart_by_user(
        session=db_session, user_id=seed.buyer
    )
    assert stored is not None
    assert stored.total_amount == Decimal("70000")


async def test_the_mirror_reports_a_move_on_the_same_mode(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    await _set_price(db_session, seed.disk, "11900")

    mirrored = await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.disk, 3), (seed.screen, 1)),
    )
    # The new line is not a move; the line already there is.
    assert _changes(mirrored) == [
        (seed.disk, "Disque 8 To", Decimal("12300"), Decimal("11900"))
    ]
    again = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert again.price_changes == []


async def test_two_tabs_reading_at_once_report_the_move_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    await _set_price(db_session, seed.disk, "11900")

    # Both reads have loaded the stale line before either writes.
    both_read = asyncio.Barrier(2)
    quoted_prices = cart_routes._quoted_unit_prices

    async def _in_step(*args: Any, **kwargs: Any) -> Any:
        await both_read.wait()
        return await quoted_prices(*args, **kwargs)

    monkeypatch.setattr(cart_routes, "_quoted_unit_prices", _in_step)

    async def read() -> CartDetailPublic:
        async with AsyncSession(db_session.bind, expire_on_commit=False) as session:
            user = await session.get(User, seed.buyer)
            return await get_my_cart(session, cast(User, user))

    left, right = await asyncio.gather(read(), read())
    reported = left.price_changes + right.price_changes
    assert [(c.previous_unit_price, c.current_unit_price) for c in reported] == [
        (Decimal("12300"), Decimal("11900"))
    ]
    assert _prices(left)[seed.disk] == _prices(right)[seed.disk] == Decimal("11900")


async def test_a_line_of_an_issued_quote_keeps_its_quoted_price(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.screen,
            items=[DirectQuoteItem(product_id=seed.screen, quantity=4)],
        ),
        _request(),
        db_session,
        await _buyer(db_session, seed),
    )
    quote_id = response.quote_request_id
    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.screen,
                    product_name="Écran 27 pouces",
                    quantity=4,
                    unit_price=Decimal("40000"),
                )
            ],
            shipping_fee_amount=Decimal("0"),
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    buyer = await _buyer(db_session, seed)
    stand_in = cast(
        User,
        SimpleNamespace(
            id=buyer.id,
            email=buyer.email,
            full_name=None,
            phone=None,
            price_group_id=None,
            is_superuser=False,
        ),
    )
    await cart_routes.accept_my_quote(quote_id, db_session, stand_in)

    read = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert read.price_changes == []
    assert _prices(read) == {seed.screen: Decimal("40000")}

    # Even after the catalogue moves.
    await _set_price(db_session, seed.screen, "47000")
    again = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert again.price_changes == []
    assert _prices(again) == {seed.screen: Decimal("40000")}


async def test_the_checkout_still_refuses_a_move_after_the_read(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    read = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert read.price_changes == []

    # The price moves between the cart page and the payment.
    await _set_price(db_session, seed.disk, "13000")
    with pytest.raises(AppError) as refused:
        await checkout_my_cart(
            db_session,
            await _buyer(db_session, seed),
            CheckoutRequest(
                shipping_address="1 rue du Test, Papeete", cgv_accepted=True
            ),
        )
    assert refused.value.code == "cart.price.changed"
    assert refused.value.details["items"] == [
        {
            "product_id": str(seed.disk),
            "product_name": "Disque 8 To",
            "previous_unit_price": "12300",
            "current_unit_price": "13000",
        }
    ]
    # The checkout updated the line: the next read has nothing to report.
    after = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert after.price_changes == []
    assert _prices(after)[seed.disk] == Decimal("13000")


async def test_a_visitor_cart_is_repriced_on_read(db_session: AsyncSession) -> None:
    seed = await _seed(db_session)
    token = f"{GUEST_TOKEN_PREFIX}{uuid.uuid4().hex}"
    mirrored = await replace_guest_cart_items(db_session, token, _cart((seed.disk, 2)))
    assert mirrored.price_changes == []
    assert _prices(mirrored) == {seed.disk: Decimal("12300")}

    await _set_price(db_session, seed.disk, "11900")
    first = await get_guest_cart(db_session, token)
    assert _changes(first) == [
        (seed.disk, "Disque 8 To", Decimal("12300"), Decimal("11900"))
    ]
    assert first.total_amount == Decimal("23800")
    again = await get_guest_cart(db_session, token)
    assert again.price_changes == []
    assert _prices(again) == {seed.disk: Decimal("11900")}


async def test_an_unchanged_cart_is_read_without_a_write(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    stored = await crud_cart.get_active_cart_by_user(
        session=db_session, user_id=seed.buyer
    )
    assert stored is not None
    stamp = stored.modify_at

    read = await get_my_cart(db_session, await _buyer(db_session, seed))

    assert read.price_changes == []
    await db_session.refresh(stored)
    assert stored.modify_at == stamp
