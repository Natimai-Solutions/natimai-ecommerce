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
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import issue_quote_request
from app.api.routes.cart import (
    checkout_my_cart,
    get_guest_cart,
    get_my_cart,
    merge_guest_cart,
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
    Cart,
    CartDetailPublic,
    CartItem,
    CartReplaceRequest,
    CheckoutRequest,
)
from app.features.cart.models.quote_request import QuoteContext
from app.features.cart.services.line_pricing import resolve_product
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.models.inventory import Inventory
from app.features.place.models import Place
from app.features.product.models.price_group import PriceGroup
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.pricing import CurrencyRateMissing
from app.features.shipping.models.route import ShippingRoute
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
    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", _nothing
    )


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
    reporter = left if left.price_changes else right
    assert _prices(reporter)[seed.disk] == Decimal("11900")
    # The other read either saw the write or skipped the locked cart (it
    # never waits): either way the line is up to date for the next one.
    monkeypatch.setattr(cart_routes, "_quoted_unit_prices", quoted_prices)
    after = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert after.price_changes == []
    assert _prices(after)[seed.disk] == Decimal("11900")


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


async def _stored_price(session: AsyncSession, product_id: uuid.UUID) -> Decimal:
    async with AsyncSession(session.bind) as fresh:
        price = (
            await fresh.exec(
                select(col(CartItem.unit_price)).where(
                    col(CartItem.product_id) == product_id,
                    col(CartItem.is_active).is_(True),
                )
            )
        ).one()
    return Decimal(price)


async def test_a_read_never_waits_for_a_checkout_holding_the_cart(
    db_session: AsyncSession,
) -> None:
    """The checkout locks the cart row, calls the suppliers, then writes the
    drifted lines itself: a read meanwhile must neither wait (nor deadlock)
    nor write; it reports nothing and the next read catches up."""
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    await _set_price(db_session, seed.disk, "11900")
    cart = await crud_cart.get_active_cart_by_user(
        session=db_session, user_id=seed.buyer
    )
    assert cart is not None
    cart_id = cart.id

    async def read() -> CartDetailPublic:
        async with AsyncSession(db_session.bind, expire_on_commit=False) as session:
            user = await session.get(User, seed.buyer)
            return await get_my_cart(session, cast(User, user))

    async with AsyncSession(db_session.bind) as checkout:
        # What ``checkout_my_cart`` holds while it asks the suppliers.
        await checkout.exec(
            select(Cart).where(col(Cart.id) == cart_id).with_for_update()
        )
        during = await asyncio.wait_for(read(), timeout=10)
        assert during.price_changes == []
        assert _prices(during)[seed.disk] == Decimal("12300")
        assert await _stored_price(db_session, seed.disk) == Decimal("12300")
        await checkout.rollback()

    after = await read()
    assert [
        (c.previous_unit_price, c.current_unit_price) for c in after.price_changes
    ] == [(Decimal("12300"), Decimal("11900"))]


async def test_a_read_skips_a_line_another_write_holds(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.disk, 1), (seed.screen, 1)),
    )
    await _set_price(db_session, seed.disk, "11900")
    await _set_price(db_session, seed.screen, "44000")

    async with AsyncSession(db_session.bind) as writer:
        await writer.exec(
            select(CartItem)
            .where(col(CartItem.product_id) == seed.disk)
            .with_for_update()
        )
        async with AsyncSession(db_session.bind, expire_on_commit=False) as session:
            user = await session.get(User, seed.buyer)
            read = await asyncio.wait_for(get_my_cart(session, cast(User, user)), 10)
        await writer.rollback()

    # The held line is left for a later read; the other one moved.
    assert [c.product_id for c in read.price_changes] == [seed.screen]
    assert _prices(read) == {seed.disk: Decimal("12300"), seed.screen: Decimal("44000")}
    assert read.total_amount == Decimal("56300")


async def test_a_line_that_cannot_be_priced_does_not_fail_the_read(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.disk, 1), (seed.screen, 1)),
    )
    await _set_price(db_session, seed.disk, "11900")
    await _set_price(db_session, seed.screen, "44000")
    resolve = resolve_product

    async def _no_rate(session: Any, *, product_id: uuid.UUID, **kwargs: Any) -> Any:
        if product_id == seed.screen:
            raise CurrencyRateMissing("USD")
        return await resolve(session, product_id=product_id, **kwargs)

    monkeypatch.setattr(cart_routes, "resolve_product", _no_rate)

    read = await get_my_cart(db_session, await _buyer(db_session, seed))

    assert [c.product_id for c in read.price_changes] == [seed.disk]
    assert _prices(read) == {seed.disk: Decimal("11900"), seed.screen: Decimal("45000")}


async def test_the_sign_in_merge_reports_a_move_of_an_account_line(
    db_session: AsyncSession,
) -> None:
    """A line left on the account (another device) whose price moved is told
    at sign-in; a line of this device is not (the storefront compares it)."""
    seed = await _seed(db_session)
    await replace_my_cart_items(
        db_session, await _buyer(db_session, seed), _cart((seed.disk, 1))
    )
    token = f"{GUEST_TOKEN_PREFIX}{uuid.uuid4().hex}"
    await replace_guest_cart_items(db_session, token, _cart((seed.screen, 1)))
    await _set_price(db_session, seed.disk, "11900")
    await _set_price(db_session, seed.screen, "44000")

    merged = await merge_guest_cart(db_session, await _buyer(db_session, seed), token)

    assert _changes(merged) == [
        (seed.disk, "Disque 8 To", Decimal("12300"), Decimal("11900"))
    ]
    assert _prices(merged) == {
        seed.disk: Decimal("11900"),
        seed.screen: Decimal("44000"),
    }
    again = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert again.price_changes == []


async def _seed_group_import(session: AsyncSession) -> SimpleNamespace:
    """A buyer in a group with 10 % off, an imported article (2 kg) with air
    (default) and sea freight on offer."""
    group = PriceGroup(
        code=f"PRO-{uuid.uuid4().hex[:6]}",
        label="Professionnel",
        discount_pct=Decimal("10"),
    )
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    session.add_all([group, origin, papeete])
    await session.flush()
    buyer = User(
        email=f"pro+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
        price_group_id=group.id,
    )
    product = Product(
        name="Écran importé",
        base_price=Decimal("10000"),
        cost_amount=Decimal("10000"),
        cost_currency="XPF",
        weight=2.0,
        customs_rate_pct=Decimal("0"),
        margin_rate_pct=Decimal("0"),
        is_supplier_managed=False,
        supplier_name="shop",
        supplier_sku=f"s-{uuid.uuid4().hex[:6]}",
    )
    session.add_all([buyer, product])
    for level, per_kg, default in (
        ("rapide", "700", True),
        ("economique", "150", False),
    ):
        session.add(
            ShippingRoute(
                from_place_id=origin.id,
                to_place_id=papeete.id,
                name=f"Import {level}",
                mode="air" if default else "sea",
                service_level=level,
                customer_label=level,
                is_default_import=default,
                is_active=True,
                priority=1 if default else 2,
                price_per_kg=Decimal(per_kg),
                route_metadata={"billing_basis": "actual_weight"},
            )
        )
    await session.flush()
    session.add(
        Inventory(
            product_id=product.id,
            quantity=Decimal("10.00"),
            compute_from_movements=False,
        )
    )
    seed = SimpleNamespace(buyer=buyer.id, product=product.id)
    await session.commit()
    return seed


async def test_a_group_price_on_an_import_mode_is_kept_by_the_read_and_the_checkout(
    db_session: AsyncSession,
) -> None:
    seed = await _seed_group_import(db_session)
    buyer = await db_session.get(User, seed.buyer)
    assert buyer is not None
    sea = CartReplaceRequest.model_validate(
        {
            "items": [
                {
                    "product_id": str(seed.product),
                    "quantity": 1,
                    "import_service_level": "economique",
                }
            ]
        }
    )
    added = await replace_my_cart_items(db_session, buyer, sea)
    # Sea freight 2 kg × 150 on 10 000, less the group's 10 %.
    assert _prices(added) == {seed.product: Decimal("9270")}

    first = await get_my_cart(db_session, buyer)
    assert first.price_changes == []

    # The cost moves: the read prices the line on sea, for the group.
    product = await db_session.get(Product, seed.product)
    assert product is not None
    await db_session.refresh(product)
    product.cost_amount = Decimal("11000")
    db_session.add(product)
    await db_session.commit()
    db_session.info.pop("cart_reference_prices", None)

    buyer = await db_session.get(User, seed.buyer)
    assert buyer is not None
    moved = await get_my_cart(db_session, buyer)
    assert _changes(moved) == [
        (seed.product, "Écran importé", Decimal("9270"), Decimal("10170"))
    ]
    assert moved.items[0].import_service_level == "economique"

    # The checkout prices the line the same way: no price refusal.
    db_session.info.pop("cart_reference_prices", None)
    buyer = await db_session.get(User, seed.buyer)
    assert buyer is not None
    try:
        await checkout_my_cart(
            db_session,
            buyer,
            CheckoutRequest(
                shipping_address="1 rue du Test, Papeete", cgv_accepted=True
            ),
        )
    except AppError as refused:
        assert refused.code != "cart.price.changed", refused.details
