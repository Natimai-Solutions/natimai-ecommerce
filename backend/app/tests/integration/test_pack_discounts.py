"""Integration (real DB): a configuration bought whole (lot D2 of the brand
and quote chantier) — its discount when the cart holds every required
component in its quantity, options left at their price, a missing component
dropping it, two configurations sharing a unit, a promo code on the same line
(the larger applies), and the order carrying it line by line — split
between the code and the configurations, named, down to the invoice
(verification of 01/12/2026)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Response
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import packs as pack_routes
from app.api.routes.admin_orders import _pack_discounts
from app.api.routes.cart import (
    checkout_my_cart,
    get_checkout_quote,
    replace_my_cart_items,
)
from app.api.routes.orders_me import MyOrderPublic
from app.api.routes.packs import (
    CartCheckLine,
    CartCheckRequest,
)
from app.core.i18n import reset_request_locale, set_request_locale
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.discount.models import Discount, DiscountTarget, DiscountType
from app.features.inventory.models.inventory import Inventory
from app.features.invoice.models.invoice import Invoice
from app.features.invoice.services.invoice_service import build_invoice_snapshot
from app.features.invoice.services.pdf import render_invoice_html
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.pack_discounts import (
    AppliedPack,
    PackDiscounts,
    cart_pack_discounts,
    combine_line_discounts,
    settle_line_discounts,
)
from app.features.product.services.pack_update import PackItemWrite, PackWrite
from app.features.user.models.user import User


@pytest.fixture(autouse=True)
def _no_supplier_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", nothing
    )


class _Request:
    headers: dict[str, str] = {}

    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


def _product(name: str, price: str) -> Product:
    return Product(
        name=name,
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal(price),
        supplier_name="shop",
        supplier_sku=f"s-{uuid.uuid4().hex[:6]}",
    )


async def _seed(session: AsyncSession) -> SimpleNamespace:
    user = User(
        email=f"c+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    nas = _product("NAS 4 baies", "98000")
    disk = _product("Disque 8 To", "32000")
    ups = _product("Onduleur", "45000")
    session.add_all([user, nas, disk, ups])
    await session.flush()
    for product in (nas, disk, ups):
        session.add(
            Inventory(
                product_id=product.id,
                quantity=Decimal("20.00"),
                compute_from_movements=False,
            )
        )
    seed = SimpleNamespace(user=user.id, nas=nas.id, disk=disk.id, ups=ups.id)
    await session.commit()
    return seed


ADMIN: Any = None  # the route takes the superuser only as a guard


async def _pack(session: AsyncSession, *, name: str, pct: str, items: Any) -> Any:
    return await pack_routes.admin_create_pack(
        PackWrite(name=name, is_published=True, discount_pct=Decimal(pct), items=items),
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN,
    )


def _standard(seed: SimpleNamespace) -> list[PackItemWrite]:
    return [
        PackItemWrite(product_id=seed.nas, quantity=1),
        PackItemWrite(product_id=seed.disk, quantity=2),
        PackItemWrite(product_id=seed.ups, quantity=1, is_optional=True),
    ]


def _lines(**quantities: Any) -> list[SimpleNamespace]:
    prices = {
        "nas": Decimal("98000"),
        "disk": Decimal("32000"),
        "ups": Decimal("45000"),
    }
    return [
        SimpleNamespace(
            id=uuid.uuid4(), product_id=pid, quantity=qty, unit_price=prices[key]
        )
        for key, (pid, qty) in quantities.items()
    ]


@pytest.mark.asyncio
async def test_the_whole_configuration_is_discounted_options_apart(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))

    lines = _lines(nas=(seed.nas, 1), disk=(seed.disk, 2), ups=(seed.ups, 1))
    found = await cart_pack_discounts(db_session, lines, "XPF")
    # 10 % of 98 000 + 2 × 32 000; the optional UPS keeps its price.
    assert found.amount == Decimal("16200")
    assert [(p.name, p.times) for p in found.packs] == [("NAS PME", 1)]
    by_product = {line.product_id: found.lines.get(line.id) for line in lines}
    assert by_product == {
        seed.nas: Decimal("9800"),
        seed.disk: Decimal("6400"),
        seed.ups: None,
    }

    # One disk only: the configuration is not whole, no discount.
    partial = await cart_pack_discounts(
        db_session, _lines(nas=(seed.nas, 1), disk=(seed.disk, 1)), "XPF"
    )
    assert partial.amount == Decimal("0") and partial.packs == []

    # Twice the quantities: twice the configuration.
    double = await cart_pack_discounts(
        db_session, _lines(nas=(seed.nas, 2), disk=(seed.disk, 5)), "XPF"
    )
    assert [p.times for p in double.packs] == [2]
    assert double.amount == Decimal("32400")


@pytest.mark.asyncio
async def test_a_unit_counts_for_one_configuration_the_best_first(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    await _pack(
        db_session,
        name="NAS + onduleur",
        pct="5",
        items=[
            PackItemWrite(product_id=seed.nas, quantity=1),
            PackItemWrite(product_id=seed.ups, quantity=1),
        ],
    )
    found = await cart_pack_discounts(
        db_session,
        _lines(nas=(seed.nas, 1), disk=(seed.disk, 2), ups=(seed.ups, 1)),
        "XPF",
    )
    # One NAS: it goes to the configuration worth the most.
    assert [p.name for p in found.packs] == ["NAS PME"]

    # An unpublished configuration grants nothing.
    for pack in (await db_session.exec(select(Pack))).all():
        pack.is_published = False
        db_session.add(pack)
    await db_session.commit()
    none = await cart_pack_discounts(
        db_session, _lines(nas=(seed.nas, 1), disk=(seed.disk, 2)), "XPF"
    )
    assert none.packs == []


def test_a_promo_code_and_a_configuration_never_stack() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    combined = combine_line_discounts(
        {a: Decimal("5000"), b: Decimal("100")}, {a: Decimal("9800"), b: Decimal("50")}
    )
    assert combined == {a: Decimal("9800"), b: Decimal("100")}


@pytest.mark.asyncio
async def test_the_order_carries_the_discount_line_by_line(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    # A code worth more on the disks than the configuration: it wins there.
    db_session.add(
        Discount(
            name="Disques",
            code="DISQUES",
            discount_type=DiscountType.COUPON,
            percentage=Decimal("25"),
            target=DiscountTarget.PRODUCT,
            product_id=seed.disk,
        )
    )
    await db_session.commit()
    user = await db_session.get(User, seed.user)
    assert user is not None
    await replace_my_cart_items(
        db_session,
        user,
        CartReplaceRequest.model_validate(
            {
                "items": [
                    {"product_id": str(seed.nas), "quantity": 1},
                    {"product_id": str(seed.disk), "quantity": 2},
                ]
            }
        ),
    )
    user = await db_session.get(User, seed.user)
    assert user is not None
    response = await checkout_my_cart(
        db_session,
        user,
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            discount_code="DISQUES",
        ),
    )
    lines = {
        row.product_id: row.discount_amount
        for row in (
            await db_session.exec(
                select(OrderLine).where(col(OrderLine.order_id) == response.order_id)
            )
        ).all()
    }
    # NAS: the configuration's 10 %; disks: the code's 25 % (16 000 > 6 400).
    assert lines == {seed.nas: Decimal("9800.00"), seed.disk: Decimal("16000.00")}
    order = await db_session.get(Order, response.order_id)
    assert order is not None
    assert order.discount_amount == Decimal("25800.00")
    assert order.discount_code == "DISQUES"
    assert order.total_amount == Decimal("136200.00")
    # The two parts: the code took 16 000 (the disks), the configuration
    # 9 800 (the NAS only: the code won the disks), and it is named.
    assert order.pack_discount_amount == Decimal("9800.00")
    assert [
        (e["name"], e["times"], e["amount"]) for e in order.pack_discounts or []
    ] == [("NAS PME", 1, "9800.00")]
    html = await _invoice_html(db_session, order, user)
    assert "Remise — code DISQUES" in html
    assert "-16\u202f000\u00a0XPF" in html
    assert "Remise configuration — NAS PME" in html
    assert "-9\u202f800\u00a0XPF" in html


@pytest.mark.asyncio
async def test_the_cart_page_estimate_matches(db_session: AsyncSession) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    estimate = await pack_routes.check_cart_packs(
        CartCheckRequest(
            items=[
                CartCheckLine(product_id=seed.nas, quantity=1),
                CartCheckLine(product_id=seed.disk, quantity=2),
                CartCheckLine(product_id=uuid.uuid4(), quantity=1),
            ]
        ),
        db_session,
        None,
    )
    assert estimate.amount == Decimal("16200")
    assert [p.name for p in estimate.packs] == ["NAS PME"]
    page = await pack_routes.list_packs(
        _Request(),  # type: ignore[arg-type]
        Response(),
        db_session,
        None,
    )
    assert page[0].discount_pct == Decimal("10")


async def _cart(session: AsyncSession, seed: SimpleNamespace, **qty: int) -> User:
    user = await session.get(User, seed.user)
    assert user is not None
    ids = {"nas": seed.nas, "disk": seed.disk, "ups": seed.ups}
    await replace_my_cart_items(
        session,
        user,
        CartReplaceRequest.model_validate(
            {
                "items": [
                    {"product_id": str(ids[key]), "quantity": n}
                    for key, n in qty.items()
                ]
            }
        ),
    )
    user = await session.get(User, seed.user)
    assert user is not None
    return user


async def _quote(session: AsyncSession, user: User, code: str | None) -> Any:
    return await get_checkout_quote(
        session=session,
        current_user=user,
        address_id=None,
        delivery_type=None,
        payment_method_id=None,
        discount_code=code,
    )


async def _invoice_html(session: AsyncSession, order: Order, user: User) -> str:
    """The invoice as it would be printed for this order (not issued)."""
    await session.refresh(order)
    await session.refresh(user)
    snapshot = await build_invoice_snapshot(session, order=order, user=user)
    return render_invoice_html(
        Invoice(
            invoice_number="FAC-TEST",
            fiscal_year=2026,
            sequence_number=1,
            issued_at=datetime(2026, 12, 1, tzinfo=UTC),
            order_id=order.id,
            user_id=order.user_id,
            currency=order.currency or "XPF",
            total_excl_tax=Decimal("0"),
            total_tax=Decimal("0"),
            total_incl_tax=order.total_amount,
            snapshot=snapshot,
        )
    )


def test_each_line_goes_to_the_discount_that_wins_it() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    packs = PackDiscounts(
        lines={a: Decimal("20"), b: Decimal("20")},
        packs=[
            AppliedPack(
                pack_id=uuid.uuid4(),
                name="P",
                slug="p",
                times=1,
                discount_pct=Decimal("10"),
                amount=Decimal("40"),
                lines={a: Decimal("20"), b: Decimal("20")},
            )
        ],
    )
    # The code wins line b (30 > 20), the configuration keeps line a; a tie
    # goes to the configuration.
    code, settled = settle_line_discounts({a: Decimal("20"), b: Decimal("30")}, packs)
    assert code == {b: Decimal("30")}
    assert settled is not None
    assert settled.lines == {a: Decimal("20")}
    # What the configuration really takes off, not its potential 40 (#3).
    assert [p.amount for p in settled.packs] == [Decimal("20")]
    # The code wins every line: the configuration is no longer listed.
    code, settled = settle_line_discounts({a: Decimal("21"), b: Decimal("30")}, packs)
    assert settled is not None and settled.packs == [] and settled.amount == 0


@pytest.mark.asyncio
async def test_a_code_beaten_on_every_line_is_neither_recorded_nor_consumed(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    # 5 % on the whole order, one use: the configuration's 10 % beats it on
    # every line it covers.
    db_session.add(
        Discount(
            name="Bienvenue",
            code="BIENVENUE",
            discount_type=DiscountType.COUPON,
            percentage=Decimal("5"),
            target=DiscountTarget.ORDER,
            max_uses=1,
        )
    )
    await db_session.commit()
    user = await _cart(db_session, seed, nas=1, disk=2)

    quote = await _quote(db_session, user, "BIENVENUE")
    assert quote.discount_code is None
    assert quote.discount_label is None
    assert quote.discount_error is None
    assert quote.discount_notice_code == "overridden_by_configuration"
    assert quote.discount_amount == Decimal("16200")
    assert quote.pack_discount_amount == Decimal("16200")
    assert [(p.name, p.amount) for p in quote.packs] == [("NAS PME", Decimal("16200"))]

    # An API client sends the code anyway: the order is placed without it.
    response = await checkout_my_cart(
        db_session,
        user,
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            discount_code="BIENVENUE",
        ),
    )
    assert response.discount_code is None
    order = await db_session.get(Order, response.order_id)
    assert order is not None
    assert order.discount_code is None and order.discount_id is None
    assert order.discount_amount == Decimal("16200.00")
    assert order.pack_discount_amount == Decimal("16200.00")
    discount = (
        await db_session.exec(select(Discount).where(col(Discount.code) == "BIENVENUE"))
    ).one()
    await db_session.refresh(discount)
    assert discount.current_uses == 0

    html = await _invoice_html(db_session, order, user)
    assert "Remise configuration — NAS PME" in html
    assert "Remise — code" not in html


@pytest.mark.asyncio
async def test_a_code_winning_some_lines_is_credited_with_those_only(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    db_session.add(
        Discount(
            name="Disques",
            code="DISQUES",
            discount_type=DiscountType.COUPON,
            percentage=Decimal("25"),
            target=DiscountTarget.PRODUCT,
            product_id=seed.disk,
        )
    )
    await db_session.commit()
    user = await _cart(db_session, seed, nas=1, disk=2)
    quote = await _quote(db_session, user, "DISQUES")
    assert quote.discount_code == "DISQUES"
    assert quote.discount_notice_code is None
    assert quote.discount_amount == Decimal("25800")
    assert quote.pack_discount_amount == Decimal("9800")
    # The configuration's 6 400 on the disks went to the code: not counted.
    assert [p.amount for p in quote.packs] == [Decimal("9800")]


@pytest.mark.asyncio
async def test_a_gift_card_completes_a_configuration_at_its_face_value(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    card = _product("Carte cadeau 10 000", "10000")
    card.gift_card_amount = Decimal("10000")
    db_session.add(card)
    await db_session.commit()
    await db_session.refresh(card)
    card_id = card.id
    # Saving refuses a gift card now (``pack.item_gift_card``); one saved
    # before stays out of the discount all the same.
    created = await _pack(
        db_session,
        name="NAS offert",
        pct="10",
        items=[PackItemWrite(product_id=seed.nas, quantity=1)],
    )
    db_session.add(
        PackItem(pack_id=created.id, product_id=card_id, quantity=1, position=1)
    )
    await db_session.commit()
    lines = [
        SimpleNamespace(
            id=uuid.uuid4(),
            product_id=seed.nas,
            quantity=1,
            unit_price=Decimal("98000"),
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            product_id=card_id,
            quantity=1,
            unit_price=Decimal("10000"),
        ),
    ]
    found = await cart_pack_discounts(db_session, lines, "XPF")
    # Complete, but only the NAS is discounted.
    assert found.lines == {lines[0].id: Decimal("9800")}
    assert [p.amount for p in found.packs] == [Decimal("9800")]


@pytest.mark.asyncio
async def test_configuration_names_follow_the_language(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await _pack(db_session, name="NAS PME", pct="10", items=_standard(seed))
    pack = await db_session.get(Pack, created.id)
    assert pack is not None
    pack.translations = {"en": {"name": "SMB NAS"}}
    db_session.add(pack)
    await db_session.commit()
    user = await _cart(db_session, seed, nas=1, disk=2)

    token = set_request_locale("en")
    try:
        estimate = await pack_routes.check_cart_packs(
            CartCheckRequest(
                items=[
                    CartCheckLine(product_id=seed.nas, quantity=1),
                    CartCheckLine(product_id=seed.disk, quantity=2),
                ]
            ),
            db_session,
            None,
        )
        assert [p.name for p in estimate.packs] == ["SMB NAS"]
        quote = await _quote(db_session, user, None)
        assert [p.name for p in quote.packs] == ["SMB NAS"]
        response = await checkout_my_cart(
            db_session,
            user,
            CheckoutRequest(
                shipping_address="1 rue du Test, Papeete", cgv_accepted=True
            ),
        )
        order = await db_session.get(Order, response.order_id)
        assert order is not None
        # The customer reads it in their language, the snapshot keeps both.
        view = MyOrderPublic.model_validate(order)
        assert [e["name"] for e in view.pack_discounts or []] == ["SMB NAS"]
        assert [p.name for p in _pack_discounts(order)] == ["SMB NAS"]
    finally:
        reset_request_locale(token)
    assert (order.pack_discounts or [])[0]["name"] == "NAS PME"
    assert [p.name for p in _pack_discounts(order)] == ["NAS PME"]
    # The invoice is French: the source name.
    html = await _invoice_html(db_session, order, user)
    assert "Remise configuration — NAS PME" in html
