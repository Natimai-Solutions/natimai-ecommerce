"""Integration tests (real DB): a hidden price (sold on quote, « Sur devis »)
cannot be read back from anything public — the search's price filters, price
ranges and price sort, the delivery estimate of the product page, the « à
partir de » of a parent whose cheapest variant hides its price, or a variant
whose parent hides it. And the back office filters its list by sale mode."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_product import ProductSaleModeRequest, admin_set_sale_mode
from app.api.routes.cart import estimate_product_shipping
from app.api.routes.product import router as product_router
from app.features.inventory.services.availability import publish_with_availability
from app.features.place.models import Place
from app.features.product.crud.product import crud_product
from app.features.product.models.product import (
    PricingMode,
    Product,
    QuotePriceHint,
    SaleMode,
)
from app.features.product.services.variants import refresh_parent_from_variants
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.models.route_served_place import RouteServedPlace
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices

pytestmark = pytest.mark.asyncio

WORD = "baiezq"  # a word only the seeded products carry


def _product(name: str, price: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "description": f"{WORD} stockage",
        "supplier_name": "shop",
        "supplier_sku": f"s-{uuid.uuid4().hex[:8]}",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal(price),
        "supplier_quantity": Decimal("3"),
        "manufacturer": "Synology",
        "is_enriched": True,
        "is_supplier_managed": True,
        "weight": 2.0,
    }
    return Product(name=name, **{**values, **fields})


async def _search_ids(session: AsyncSession, **filters: Any) -> list[uuid.UUID]:
    result = await crud_product.search_products(session, q=WORD, **filters)
    return [p.id for p in result["data"]]


async def test_the_search_never_reads_a_hidden_price(
    db_session: AsyncSession,
) -> None:
    hidden = _product(
        f"Baie {WORD} cachée",
        "70000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    indicative = _product(
        f"Baie {WORD} indicative",
        "60000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    cheap = _product(f"Disque {WORD} 4 To", "20000")
    dear = _product(f"Disque {WORD} 16 To", "90000")
    # A parent sold directly whose only variant hides its price: hidden too.
    parent = _product(f"Serveur {WORD}", "40000", has_variants=True)
    db_session.add_all([hidden, indicative, cheap, dear, parent])
    await db_session.flush()
    variant = _product(
        f"Serveur {WORD} — 2U",
        "40000",
        parent_product_id=parent.id,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    db_session.add(variant)
    ids = SimpleNamespace(
        hidden=hidden.id,
        indicative=indicative.id,
        cheap=cheap.id,
        dear=dear.id,
        parent=parent.id,
    )
    await db_session.commit()
    await refresh_sale_prices(db_session)
    prices = {
        pid: (await db_session.get(Product, pid)).sale_price_cached  # type: ignore[union-attr]
        for pid in (ids.hidden, ids.indicative, ids.cheap, ids.dear, ids.parent)
    }
    shown_prices = [price for pid, price in prices.items() if pid != ids.parent]
    assert all(price is not None and price > 0 for price in shown_prices)
    # The parent's only variant hides its price: the parent has none to show.
    assert prices[ids.parent] == Decimal("0")

    everything = await _search_ids(db_session)
    assert set(everything) == {
        ids.hidden,
        ids.indicative,
        ids.cheap,
        ids.dear,
        ids.parent,
    }

    # Price filters: a shown price answers its exact bounds, a hidden one
    # answers no bounds at all — bisecting reads nothing.
    for shown in (ids.indicative, ids.cheap, ids.dear):
        exact = prices[shown]
        assert shown in await _search_ids(db_session, price_min=exact, price_max=exact)
    for secret in (ids.hidden, ids.parent):
        exact = prices[secret]
        for bounds in (
            {"price_min": exact, "price_max": exact},
            {"price_min": Decimal("0")},
            {"price_max": Decimal("999999999")},
            {"price_min": Decimal("0"), "price_max": Decimal("999999999")},
        ):
            assert secret not in await _search_ids(db_session, **bounds)

    # Price ranges: the hidden prices are counted in none.
    result = await crud_product.search_products(db_session, q=WORD)
    assert sum(result["facets"]["price_ranges"].values()) == result["count"] - 2

    # Price sort: what is sold on quote comes last, hidden prices last of all
    # (their place says nothing of their price).
    ascending = await _search_ids(db_session, sort="price_asc")
    assert ascending[:3] == [ids.cheap, ids.dear, ids.indicative]
    assert set(ascending[3:]) == {ids.hidden, ids.parent}
    descending = await _search_ids(db_session, sort="price_desc")
    assert descending[:3] == [ids.dear, ids.cheap, ids.indicative]
    assert set(descending[3:]) == {ids.hidden, ids.parent}


async def _value_rated_route(session: AsyncSession) -> uuid.UUID:
    island = Place(name="Raiatea", type="island")
    warehouse = Place(name="Entrepôt", type="warehouse", is_warehouse=True)
    session.add_all([island, warehouse])
    await session.flush()
    boat = ShippingRoute(
        from_place_id=warehouse.id,
        to_place_id=island.id,
        name="Goélette",
        mode="sea",
        is_to_customer=True,
        last_leg_delivery_type="boat",
        base_price=Decimal("500"),
        price_per_kg=Decimal("100"),
        # 2 % of the declared value: the fee would give the price away.
        route_metadata={"value_rate": "0.02"},
    )
    session.add(boat)
    await session.flush()
    session.add(RouteServedPlace(route_id=boat.id, place_id=island.id))
    return island.id


async def test_the_delivery_estimate_never_reads_a_hidden_price(
    db_session: AsyncSession,
) -> None:
    island_id = await _value_rated_route(db_session)
    hidden = _product(
        "Baie cachée",
        "70000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    indicative = _product(
        "Baie indicative",
        "70000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    db_session.add_all([hidden, indicative])
    await db_session.flush()
    hidden_id, indicative_id = hidden.id, indicative.id
    await db_session.commit()

    amounts = {}
    for quantity in (1, 7, 99):
        estimate = await estimate_product_shipping(
            db_session, hidden_id, place_id=island_id, quantity=quantity
        )
        [option] = estimate.options
        # Weight only: 500 + 100 × 2 kg × quantity, nothing from the price.
        assert option.amount == Decimal("500") + Decimal("200") * quantity
        amounts[quantity] = option.amount

    # A price shown « à partir de » is public: the value rate applies.
    shown = await estimate_product_shipping(
        db_session, indicative_id, place_id=island_id, quantity=1
    )
    assert shown.options[0].amount > amounts[1]


async def test_a_parent_never_shows_the_price_of_a_hidden_variant(
    db_session: AsyncSession,
) -> None:
    parent = _product("Rack", "1200000", has_variants=True)
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    db_session.add_all([parent, admin])
    await db_session.flush()
    dear = _product("Rack — 42U", "1200000", parent_product_id=parent.id)
    cheap = _product("Rack — 24U", "900000", parent_product_id=parent.id)
    db_session.add_all([dear, cheap])
    await db_session.flush()
    ids = SimpleNamespace(parent=parent.id, dear=dear.id, cheap=cheap.id)
    actor = cast(User, SimpleNamespace(id=admin.id))
    await db_session.commit()
    await refresh_sale_prices(db_session)

    async def parent_public() -> Any:
        db_session.expire_all()
        row = await db_session.get(Product, ids.parent)
        assert row is not None
        await refresh_parent_from_variants(db_session, row)
        await db_session.commit()
        row = await db_session.get(Product, ids.parent)
        return (await publish_with_availability(db_session, [row], customer=None))[0]

    before = await parent_public()
    cheap_price = Decimal(before.base_price)
    assert before.sale_mode == "direct"

    # The cheapest variant goes on quote, price hidden: the parent's « à
    # partir de » moves to the other one (the bulk action rolls it up).
    await admin_set_sale_mode(
        db_session,
        actor,
        ProductSaleModeRequest(
            product_ids=[ids.cheap],
            sale_mode=SaleMode.QUOTE,
            quote_price_hint=QuotePriceHint.NONE,
        ),
    )
    db_session.expire_all()
    stored = await db_session.get(Product, ids.parent)
    assert stored is not None and stored.sale_price_cached is not None
    assert stored.sale_price_cached > cheap_price
    shown = await parent_public()
    assert shown.sale_mode == "direct"
    assert Decimal(shown.base_price) == stored.sale_price_cached

    # Every variant hides its price: the parent hides its own too.
    await admin_set_sale_mode(
        db_session,
        actor,
        ProductSaleModeRequest(
            product_ids=[ids.dear],
            sale_mode=SaleMode.QUOTE,
            quote_price_hint=QuotePriceHint.NONE,
        ),
    )
    hidden = await parent_public()
    assert (hidden.sale_mode, hidden.quote_price_hint) == ("quote", "none")
    assert Decimal(hidden.base_price) == Decimal("0")
    assert hidden.sale_price_cached is None

    # The search does not read it either.
    for low, high in ((Decimal("0"), None), (None, Decimal("999999999"))):
        result = await crud_product.search_products(
            db_session, q="Rack", price_min=low, price_max=high
        )
        assert ids.parent not in [p.id for p in result["data"]]


async def test_a_parent_hiding_its_price_hides_its_variants_own_from(
    db_session: AsyncSession,
) -> None:
    parent = _product(
        "Baie",
        "450000",
        has_variants=True,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    db_session.add(parent)
    await db_session.flush()
    # Put on quote on its own, keeping the default « from »: the parent's
    # « Sur devis » wins.
    variant = _product(
        "Baie — 16 To",
        "480000",
        parent_product_id=parent.id,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    db_session.add(variant)
    await db_session.flush()
    variant_id = variant.id
    await db_session.commit()

    row = await db_session.get(Product, variant_id)
    [shown] = await publish_with_availability(db_session, [row], customer=None)
    assert (shown.sale_mode, shown.quote_price_hint) == ("quote", "none")
    assert Decimal(shown.base_price) == Decimal("0")
    assert shown.sale_price_cached is None


async def test_the_admin_list_filters_by_sale_mode(db_session: AsyncSession) -> None:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    on_quote = _product(
        "Baie sur devis", "450000", sale_mode=SaleMode.QUOTE, is_admin_active=False
    )
    direct = _product("Disque en vente directe", "20000")
    db_session.add_all([admin, on_quote, direct])
    await db_session.flush()
    quote_id, direct_id = on_quote.id, direct.id
    await db_session.commit()
    await db_session.refresh(admin)

    read_multi = next(
        cast(Any, route).endpoint
        for route in product_router.routes
        if getattr(route, "name", "") == "get_multiple_products"
    )

    async def listed(sale_mode: SaleMode | None) -> set[uuid.UUID]:
        listing = await read_multi(
            session=db_session,
            skip=0,
            limit=100,
            order_by=None,
            include_archived=True,
            status=None,
            search=None,
            sort=None,
            sale_mode=sale_mode,
            current_user=admin,
        )
        return {p.id for p in listing.data}

    assert quote_id in await listed(SaleMode.QUOTE)
    assert direct_id not in await listed(SaleMode.QUOTE)
    assert direct_id in await listed(SaleMode.DIRECT)
    assert quote_id not in await listed(SaleMode.DIRECT)


async def _rolled_up_parent(session: AsyncSession, parent_id: uuid.UUID) -> Any:
    session.expire_all()
    row = await session.get(Product, parent_id)
    assert row is not None
    await refresh_parent_from_variants(session, row)
    await session.commit()
    row = await session.get(Product, parent_id)
    assert row is not None
    return row


async def test_a_parent_with_no_priced_visible_variant_drops_the_hidden_price(
    db_session: AsyncSession,
) -> None:
    """One variant hides its price, the other has none yet: the parent's old
    figure (the hidden price) is not kept as its « à partir de »."""
    parent = _product("Onduleur", "100000", has_variants=True)
    db_session.add(parent)
    await db_session.flush()
    hidden = _product(
        "Onduleur — 3 kVA",
        "100000",
        parent_product_id=parent.id,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    unpriced = _product("Onduleur — 6 kVA", "0", parent_product_id=parent.id)
    db_session.add_all([hidden, unpriced])
    await db_session.flush()
    parent_id = parent.id
    parent.sale_price_cached = Decimal("100000")
    hidden.sale_price_cached = Decimal("100000")
    unpriced.sale_price_cached = None
    await db_session.commit()

    row = await _rolled_up_parent(db_session, parent_id)
    assert row.sale_price_cached == Decimal("0")
    assert row.base_price == Decimal("0")
    [shown] = await publish_with_availability(db_session, [row], customer=None)
    assert Decimal(shown.base_price) == Decimal("0")
    for low, high in ((Decimal("100000"), Decimal("100000")), (Decimal("1"), None)):
        result = await crud_product.search_products(
            db_session, q="Onduleur", price_min=low, price_max=high
        )
        assert parent_id not in [p.id for p in result["data"]]


async def test_a_parent_never_takes_the_price_of_an_unpriceable_variant(
    db_session: AsyncSession,
) -> None:
    """On quote « from » under its parent, a variant with no weight has a
    price computed without freight: hidden (« Sur devis »), it gives the
    parent nothing."""
    parent = _product(
        "Baie de brassage",
        "0",
        has_variants=True,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    db_session.add(parent)
    await db_session.flush()
    weightless = _product(
        "Baie de brassage — 12U",
        "30000",
        parent_product_id=parent.id,
        pricing_mode=PricingMode.IMPORT,
        weight=None,
    )
    weighed = _product("Baie de brassage — 42U", "90000", parent_product_id=parent.id)
    db_session.add_all([weightless, weighed])
    await db_session.flush()
    parent_id = parent.id
    weightless.sale_price_cached = Decimal("30000")
    weighed.sale_price_cached = Decimal("90000")
    await db_session.commit()

    row = await _rolled_up_parent(db_session, parent_id)
    assert row.sale_price_cached == Decimal("90000")


async def test_no_delivery_estimate_for_an_article_on_quote_without_weight(
    db_session: AsyncSession,
) -> None:
    island_id = await _value_rated_route(db_session)
    weightless = _product(
        "Baie sans poids",
        "70000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
        weight=None,
    )
    db_session.add(weightless)
    await db_session.flush()
    product_id = weightless.id
    await db_session.commit()

    estimate = await estimate_product_shipping(
        db_session, product_id, place_id=island_id, quantity=1
    )
    assert estimate.options == []
