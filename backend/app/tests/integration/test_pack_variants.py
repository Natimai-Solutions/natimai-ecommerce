"""Integration tests (real DB): a product variant as a configuration's
component (decision of 01/12/2026 of the brand and quote chantier).

* a variant is shown when its parent is shown by the storefront and the
  variant itself is active and publishable; it keeps its own name and price
  (supplement included), its parent's image when it has none, and the sale
  rule its parent gives it (a hidden price hides the configuration's);
* it can be bought directly, the configuration's discount applies to it, the
  checkout orders it;
* a configuration holding a variant is listed by the parent's ``product_id``,
  naming the version;
* the admin may add a variant; a parent whose variant must be chosen stays
  refused as a required item.
"""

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
from app.api.routes.packs import CartCheckLine, CartCheckRequest
from app.core.errors import AppError
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.inventory.models.inventory import Inventory
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.product import Product, QuotePriceHint, SaleMode
from app.features.product.services.pack_update import PackItemWrite
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices
from app.tests.integration.test_packs import (
    ADMIN,
    _create,
    _page,
    _product,
    _Request,
    _seed,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _no_supplier_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(cart_routes, "refresh_supplier_availability", nothing)


async def _with_variant(session: AsyncSession) -> SimpleNamespace:
    """The configuration seed plus « PC bureau » (variants to choose) and its
    « 8 Go » variant: + 10 000 over the parent, no picture of its own."""
    seed = await _seed(session)
    parent = _product(
        "PC bureau",
        "100000",
        has_variants=True,
        variants_optional=False,
        image_url="https://img.test/pc.jpg",
    )
    session.add(parent)
    await session.flush()
    variant = _product(
        "PC bureau — 8 Go",
        "110000",
        parent_product_id=parent.id,
        variant_options={"Mémoire": "8 Go"},
        price_extra=Decimal("10000"),
        is_enriched=False,
        is_supplier_managed=False,
    )
    session.add(variant)
    await session.flush()
    seed.parent, seed.variant = parent.id, variant.id
    await session.commit()
    await refresh_sale_prices(session)
    return seed


def _items(seed: SimpleNamespace) -> list[PackItemWrite]:
    return [
        PackItemWrite(product_id=seed.nas, quantity=1),
        PackItemWrite(product_id=seed.variant, quantity=2),
    ]


async def _by_parent(session: AsyncSession, parent_id: uuid.UUID) -> list[Any]:
    return await pack_routes.list_packs(
        _Request(),  # type: ignore[arg-type]
        Response(),
        session,
        None,
        product_id=parent_id,
    )


async def _admin(session: AsyncSession, pack_id: uuid.UUID) -> Any:
    views = await pack_routes.admin_list_packs(
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN,
    )
    return next(view for view in views if view.id == pack_id)


async def _sitemap(session: AsyncSession) -> set[str]:
    return {entry.slug for entry in await pack_routes.pack_sitemap(session)}


async def test_a_variant_component_is_shown_priced_and_buyable(
    db_session: AsyncSession,
) -> None:
    seed = await _with_variant(db_session)
    created = await _create(db_session, seed, items=_items(seed))

    page = await _page(db_session, created.slug)
    assert page.complete is True and page.available is True
    # 98 000 + 2 × 110 000 (the variant's price, its supplement included).
    assert page.price_from == Decimal("318000")
    line = next(line for line in page.lines if line.product.id == seed.variant)
    assert line.product.name == "PC bureau — 8 Go"
    assert line.product.base_price == Decimal("110000")
    assert line.buyable is True
    assert (line.parent_id, line.parent_name) == (seed.parent, "PC bureau")
    # No picture of its own: its parent's.
    assert line.product.image_url == "https://img.test/pc.jpg"

    admin = await _admin(db_session, created.id)
    item = next(i for i in admin.items if i.product_id == seed.variant)
    assert item.visible is True and item.issue is None
    assert item.parent_name == "PC bureau"
    assert item.variant_options == {"Mémoire": "8 Go"}
    assert admin.hidden_count == admin.blocked_count == 0

    assert created.slug in await _sitemap(db_session)

    # « Fait partie de » on the parent's page, naming the version.
    listed = await _by_parent(db_session, seed.parent)
    assert [(p.slug, p.variant_id, p.variant_label) for p in listed] == [
        (created.slug, seed.variant, "8 Go")
    ]
    # Listed by the variant itself or another component: no version named.
    by_nas = await _by_parent(db_session, seed.nas)
    assert [(p.slug, p.variant_id) for p in by_nas] == [(created.slug, None)]

    # The admin's product search offers the variant, labelled by its parent.
    choices = await pack_routes.admin_pack_products(db_session, ADMIN, "PC bureau")
    assert [(c.id, c.parent_name, c.variant_options) for c in choices] == [
        (seed.parent, None, None),
        (seed.variant, "PC bureau", {"Mémoire": "8 Go"}),
    ]


async def test_a_variant_is_hidden_with_its_parent_or_when_inactive(
    db_session: AsyncSession,
) -> None:
    seed = await _with_variant(db_session)
    created = await _create(db_session, seed, items=_items(seed))

    parent = await db_session.get(Product, seed.parent)
    assert parent is not None
    parent.is_draft = True  # the parent is no longer published
    db_session.add(parent)
    await db_session.commit()
    page = await _page(db_session, created.slug)
    assert page.complete is False and page.available is False
    assert page.price_from is None
    assert seed.variant not in {line.product.id for line in page.lines}
    admin = await _admin(db_session, created.id)
    assert admin.hidden_count == 1
    assert next(i for i in admin.items if i.product_id == seed.variant).issue == (
        "hidden"
    )
    assert created.slug not in await _sitemap(db_session)
    assert await _by_parent(db_session, seed.parent) == []

    parent = await db_session.get(Product, seed.parent)
    variant = await db_session.get(Product, seed.variant)
    assert parent is not None and variant is not None
    parent.is_draft = False
    variant.is_active = False
    db_session.add_all([parent, variant])
    await db_session.commit()
    page = await _page(db_session, created.slug)
    assert page.complete is False
    assert (await _admin(db_session, created.id)).hidden_count == 1
    assert created.slug not in await _sitemap(db_session)


async def test_a_variant_inherits_its_parents_hidden_price(
    db_session: AsyncSession,
) -> None:
    seed = await _with_variant(db_session)
    created = await _create(db_session, seed, items=_items(seed))
    parent = await db_session.get(Product, seed.parent)
    assert parent is not None
    parent.sale_mode = SaleMode.QUOTE
    parent.quote_price_hint = QuotePriceHint.NONE
    db_session.add(parent)
    await db_session.commit()

    page = await _page(db_session, created.slug)
    assert page.complete is True
    assert page.on_quote is True and page.price_from is None
    line = next(line for line in page.lines if line.product.id == seed.variant)
    assert line.product.base_price == Decimal("0") and line.buyable is False
    admin = await _admin(db_session, created.id)
    assert next(i for i in admin.items if i.product_id == seed.variant).issue == (
        "on_quote"
    )


async def test_the_admin_accepts_a_variant_not_a_required_parent(
    db_session: AsyncSession,
) -> None:
    seed = await _with_variant(db_session)
    for optional in (False, True):
        created = await _create(
            db_session,
            seed,
            name=f"Poste {optional}",
            items=[
                PackItemWrite(product_id=seed.nas),
                PackItemWrite(product_id=seed.variant, is_optional=optional),
            ],
        )
        assert seed.variant in {i.product_id for i in created.items}

    with pytest.raises(AppError) as refused:
        await _create(
            db_session,
            seed,
            name="Poste parent",
            items=[
                PackItemWrite(product_id=seed.nas),
                PackItemWrite(product_id=seed.parent),
            ],
        )
    assert refused.value.code == "pack.item_has_variants"
    assert refused.value.details["name"] == "PC bureau"


async def test_a_variant_is_discounted_and_ordered_through_the_checkout(
    db_session: AsyncSession,
) -> None:
    seed = await _with_variant(db_session)
    user = User(
        email=f"c+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    db_session.add(user)
    for product_id in (seed.nas, seed.variant):
        db_session.add(
            Inventory(
                product_id=product_id,
                quantity=Decimal("20.00"),
                compute_from_movements=False,
            )
        )
    await db_session.flush()
    user_id = user.id
    await db_session.commit()
    await _create(
        db_session, seed, name="Poste complet", discount_pct="10", items=_items(seed)
    )

    estimate = await pack_routes.check_cart_packs(
        CartCheckRequest(
            items=[
                CartCheckLine(product_id=seed.nas, quantity=1),
                CartCheckLine(product_id=seed.variant, quantity=2),
            ]
        ),
        db_session,
        None,
    )
    # 10 % of 98 000 + 2 × 110 000.
    assert estimate.amount == Decimal("31800")
    assert [p.name for p in estimate.packs] == ["Poste complet"]

    owner = await db_session.get(User, user_id)
    assert owner is not None
    await replace_my_cart_items(
        db_session,
        owner,
        CartReplaceRequest.model_validate(
            {
                "items": [
                    {"product_id": str(seed.nas), "quantity": 1},
                    {"product_id": str(seed.variant), "quantity": 2},
                ]
            }
        ),
    )
    buyer = await db_session.get(User, user_id)
    assert buyer is not None
    response = await checkout_my_cart(
        db_session,
        buyer,
        CheckoutRequest(shipping_address="1 rue du Test, Papeete", cgv_accepted=True),
    )
    lines = {
        row.product_id: (row.quantity, row.discount_amount)
        for row in (
            await db_session.exec(
                select(OrderLine).where(col(OrderLine.order_id) == response.order_id)
            )
        ).all()
    }
    assert lines == {
        seed.nas: (1, Decimal("9800.00")),
        seed.variant: (2, Decimal("22000.00")),
    }
    order = await db_session.get(Order, response.order_id)
    assert order is not None
    assert order.pack_discount_amount == Decimal("31800.00")


async def test_configurations_of_a_hidden_variant_take_no_slot_of_the_limit(
    db_session: AsyncSession,
) -> None:
    """« Fait partie de » asks for 4: four leading configurations that only
    hold a since deactivated variant must not crowd out a later one showing
    another variant of the same parent."""
    seed = await _with_variant(db_session)
    other = _product(
        "PC bureau — 16 Go",
        "120000",
        parent_product_id=seed.parent,
        variant_options={"Mémoire": "16 Go"},
        price_extra=Decimal("20000"),
        is_enriched=False,
        is_supplier_managed=False,
    )
    db_session.add(other)
    await db_session.flush()
    other_id = other.id
    await db_session.commit()
    await refresh_sale_prices(db_session)

    for position in range(1, 5):
        await _create(
            db_session,
            seed,
            name=f"Poste 8 Go n°{position}",
            position=position,
            items=[PackItemWrite(product_id=seed.variant)],
        )
    shown = await _create(
        db_session,
        seed,
        name="Poste 16 Go",
        position=5,
        items=[PackItemWrite(product_id=other_id)],
    )

    variant = await db_session.get(Product, seed.variant)
    assert variant is not None
    variant.is_active = False
    db_session.add(variant)
    await db_session.commit()

    listed = await pack_routes.list_packs(
        _Request(),  # type: ignore[arg-type]
        Response(),
        db_session,
        None,
        product_id=seed.parent,
        limit=4,
    )
    assert [(p.slug, p.variant_id, p.variant_label) for p in listed] == [
        (shown.slug, other_id, "16 Go")
    ]
