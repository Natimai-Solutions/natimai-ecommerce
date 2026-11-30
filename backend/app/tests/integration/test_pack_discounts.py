"""Integration (real DB): a configuration bought whole (lot D2 of the brand
and quote chantier) — its discount when the cart holds every required
component in its quantity, options left at their price, a missing component
dropping it, two configurations sharing a unit, a promo code on the same line
(the larger applies), and the order carrying it line by line."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Response
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import packs as pack_routes
from app.api.routes.cart import checkout_my_cart, replace_my_cart_items
from app.api.routes.packs import (
    CartCheckLine,
    CartCheckRequest,
    PackItemWrite,
    PackWrite,
)
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.discount.models import Discount, DiscountTarget, DiscountType
from app.features.inventory.models.inventory import Inventory
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.pack import Pack
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.pack_discounts import (
    cart_pack_discounts,
    combine_line_discounts,
)
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _no_supplier_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(cart_routes, "refresh_supplier_availability", nothing)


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
