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

from app.api.base_router import ListQuery
from app.api.pagination import Pagination
from app.api.routes.admin_product import ProductSaleModeRequest, admin_set_sale_mode
from app.api.routes.cart import estimate_product_shipping
from app.api.routes.product import router as product_router
from app.api.routes.product_catalog import (
    get_product_offers,
    get_product_shipping_modes,
    get_product_variants,
)
from app.features.inventory.services.availability import publish_with_availability
from app.features.place.models import Place
from app.features.product.crud.product import crud_product
from app.features.product.models.product import (
    PricingMode,
    Product,
    QuotePriceHint,
    SaleMode,
)
from app.features.product.services.pricing import ShippingModePrice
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
    parent = _product(
        f"Serveur {WORD}", "40000", has_variants=True, variants_optional=False
    )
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
    parent = _product("Rack", "1200000", has_variants=True, variants_optional=False)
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
        variants_optional=False,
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
    """As the storefront applies it: a variant on quote through its parent is
    listed under « on quote », never under « direct »."""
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
    quote_parent = _product(
        "Baie modulaire",
        "450000",
        has_variants=True,
        variants_optional=False,
        sale_mode=SaleMode.QUOTE,
    )
    db_session.add_all([admin, on_quote, direct, quote_parent])
    await db_session.flush()
    # Its own mode is « direct »: it inherits « on quote » from its parent.
    inheriting = _product(
        "Baie modulaire — 42U", "480000", parent_product_id=quote_parent.id
    )
    db_session.add(inheriting)
    await db_session.flush()
    quote_id, direct_id = on_quote.id, direct.id
    parent_id, inheriting_id = quote_parent.id, inheriting.id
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
            query=ListQuery(page=Pagination(skip=0, limit=100), include_archived=True),
            status=None,
            search=None,
            sort=None,
            sale_mode=sale_mode,
            current_user=admin,
        )
        return {p.id for p in listing.data}

    on_quote_ids = await listed(SaleMode.QUOTE)
    assert {quote_id, parent_id, inheriting_id} <= on_quote_ids
    assert direct_id not in on_quote_ids
    direct_ids = await listed(SaleMode.DIRECT)
    assert direct_id in direct_ids
    assert not {quote_id, parent_id, inheriting_id} & direct_ids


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
    parent = _product("Onduleur", "100000", has_variants=True, variants_optional=False)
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
        variants_optional=False,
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


async def test_a_parent_with_supplements_never_shows_a_variant_hidden_at_its_price(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Supplements (R9 / T6): the parent's base price is the reference they
    add to. A variant hidden with a supplement of 0 has that very price: the
    parent shows the cheapest variant whose price is shown instead — in its
    page, the search, its shipping modes and its offers — and no variant
    shows its supplement (price − supplement would give the reference)."""
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    db_session.add_all([origin, papeete])
    await db_session.flush()
    db_session.add(
        ShippingRoute(
            from_place_id=origin.id,
            to_place_id=papeete.id,
            name="Import rapide",
            mode="air",
            service_level="rapide",
            customer_label="Rapide",
            is_default_import=True,
            priority=1,
            price_per_kg=Decimal("0"),
            eta_days=3,
        )
    )
    parent = _product(
        f"Station {WORD}", "100000", has_variants=True, variants_optional=False
    )
    db_session.add(parent)
    await db_session.flush()
    hidden = _product(
        f"Station {WORD} — i5",
        "100000",
        parent_product_id=parent.id,
        price_extra=Decimal("0"),
        variant_options={"processeur": "i5"},
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    shown = _product(
        f"Station {WORD} — i7",
        "120000",
        parent_product_id=parent.id,
        price_extra=Decimal("20000"),
        variant_options={"processeur": "i7"},
    )
    db_session.add_all([hidden, shown])
    await db_session.flush()
    ids = SimpleNamespace(parent=parent.id, hidden=hidden.id, shown=shown.id)
    await db_session.commit()
    await refresh_sale_prices(db_session)

    row = await _rolled_up_parent(db_session, ids.parent)
    # The reference stays as typed (the supplements add to it)…
    assert row.base_price == Decimal("100000")
    assert row.sale_price_cached == Decimal("120000")

    # … but the storefront never shows it: the page « à partir de » is the
    # variant whose price is shown.
    read = await crud_product.read(db_session, id=ids.parent)
    [public] = await publish_with_availability(db_session, [read], customer=None)
    assert Decimal(public.base_price) == Decimal("120000")
    # The back office keeps the reference it edits.
    read = await crud_product.read(db_session, id=ids.parent)
    [staff] = await publish_with_availability(db_session, [read])
    assert Decimal(staff.base_price) == Decimal("100000")

    # The search neither: the hidden price answers no bounds.
    assert ids.parent not in await _search_ids(
        db_session, price_min=Decimal("100000"), price_max=Decimal("100000")
    )
    assert ids.parent in await _search_ids(
        db_session, price_min=Decimal("120000"), price_max=Decimal("120000")
    )

    # The variants: the hidden one shows nothing, the other no supplement.
    variants = await get_product_variants(db_session, ids.parent, current_user=None)
    by_id = {v.id: v for v in variants.variants}
    assert Decimal(by_id[ids.hidden].base_price) == Decimal("0")
    assert by_id[ids.hidden].price_extra is None
    assert Decimal(by_id[ids.shown].base_price) == Decimal("120000")
    assert by_id[ids.shown].price_extra is None

    # The shipping modes of the parent: its « à partir de », in every mode —
    # never a price computed on its own row (an import-mode parent prices
    # its reference per mode; a fixed one has no mode: priced on its row).
    async def own_row_modes(_session: Any, product: Any, routes: Any, **_: Any) -> Any:
        return [
            ShippingModePrice(
                route_id=str(route.id),
                service_level=route.service_level,
                customer_label=route.customer_label,
                freight=Decimal("0"),
                sale_price=Decimal(product.base_price),
                eta_days=route.eta_days,
                carbon_footprint_kg_co2e=None,
            )
            for route in routes
        ]

    monkeypatch.setattr(
        "app.api.routes.product_catalog.calculate_price_by_mode", own_row_modes
    )
    modes = await get_product_shipping_modes(ids.parent, db_session, current_user=None)
    assert modes.shipping_modes
    assert {m.sale_price for m in modes.shipping_modes} == {Decimal("120000")}

    # Its offers too.
    offers = await get_product_offers(ids.parent, db_session, current_user=None)
    assert [o.sale_price for o in offers.offers if o.product_id == ids.parent] == [
        Decimal("120000")
    ]

    # The supplement comes back once no sibling hides its price.
    variant = await db_session.get(Product, ids.hidden)
    assert variant is not None
    variant.sale_mode = SaleMode.DIRECT
    await db_session.commit()
    variants = await get_product_variants(db_session, ids.parent, current_user=None)
    by_id = {v.id: v for v in variants.variants}
    assert by_id[ids.shown].price_extra == Decimal("20000")


async def test_a_parent_with_supplements_and_no_shown_price_is_on_quote(
    db_session: AsyncSession,
) -> None:
    """Every priced variant hides its price (the other one has none): the
    parent shows no price at all (« Sur devis »), not its reference."""
    parent = _product(
        f"Serveur lame {WORD}", "300000", has_variants=True, variants_optional=False
    )
    db_session.add(parent)
    await db_session.flush()
    hidden = _product(
        f"Serveur lame {WORD} — 1 lame",
        "300000",
        parent_product_id=parent.id,
        price_extra=Decimal("0"),
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    unpriced = _product(
        f"Serveur lame {WORD} — 2 lames",
        "0",
        parent_product_id=parent.id,
        price_extra=Decimal("0"),
    )
    db_session.add_all([hidden, unpriced])
    await db_session.flush()
    parent_id = parent.id
    hidden.sale_price_cached = Decimal("300000")
    unpriced.sale_price_cached = None
    await db_session.commit()

    row = await _rolled_up_parent(db_session, parent_id)
    assert row.base_price == Decimal("300000")  # the reference, kept
    assert row.sale_price_cached == Decimal("0")
    read = await crud_product.read(db_session, id=parent_id)
    [public] = await publish_with_availability(db_session, [read], customer=None)
    assert Decimal(public.base_price) == Decimal("0")


async def _two_modes(session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two import modes, the parent's own row priced per mode (express
    1 000 above standard), as ``calculate_price_by_mode`` does."""
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    session.add_all([origin, papeete])
    await session.flush()
    for level, priority in (("standard", 1), ("express", 2)):
        session.add(
            ShippingRoute(
                from_place_id=origin.id,
                to_place_id=papeete.id,
                name=f"Import {level}",
                mode="air",
                service_level=level,
                customer_label=level,
                is_default_import=priority == 1,
                priority=priority,
                price_per_kg=Decimal("0"),
                eta_days=priority * 5,
            )
        )
    await session.flush()

    async def own_row_modes(_session: Any, product: Any, routes: Any, **_: Any) -> Any:
        return [
            ShippingModePrice(
                route_id=str(route.id),
                service_level=route.service_level,
                customer_label=route.customer_label,
                freight=Decimal("0"),
                sale_price=Decimal(product.base_price)
                + (Decimal("1000") if route.service_level == "express" else 0),
                eta_days=route.eta_days,
                carbon_footprint_kg_co2e=None,
            )
            for route in routes
        ]

    monkeypatch.setattr(
        "app.api.routes.product_catalog.calculate_price_by_mode", own_row_modes
    )


async def test_a_parent_without_supplements_keeps_its_price_per_mode(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Variants priced on their own: the parent's row is the cheapest
    variant's, it hides nothing — each mode keeps its own price."""
    await _two_modes(db_session, monkeypatch)
    parent = _product(f"Écran {WORD}", "0", has_variants=True, variants_optional=False)
    db_session.add(parent)
    await db_session.flush()
    small = _product(f"Écran {WORD} — 24", "30000", parent_product_id=parent.id)
    large = _product(f"Écran {WORD} — 27", "50000", parent_product_id=parent.id)
    db_session.add_all([small, large])
    await db_session.flush()
    parent_id = parent.id
    small.sale_price_cached = Decimal("30000")
    large.sale_price_cached = Decimal("50000")
    await db_session.commit()
    await _rolled_up_parent(db_session, parent_id)

    modes = await get_product_shipping_modes(parent_id, db_session, current_user=None)
    assert {m.service_level: m.sale_price for m in modes.shipping_modes} == {
        "standard": Decimal("30000"),
        "express": Decimal("31000"),
    }


async def test_a_parent_with_supplements_keeps_its_promotion_in_every_mode(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With supplements every mode shows the « à partir de »: a promotion on
    the parent still strikes the regular price through, as on its page."""
    from datetime import UTC, datetime, timedelta

    from app.features.discount.models import Discount, DiscountTarget, DiscountType

    await _two_modes(db_session, monkeypatch)
    parent = _product(
        f"Poste {WORD}", "100000", has_variants=True, variants_optional=False
    )
    db_session.add(parent)
    await db_session.flush()
    base = _product(
        f"Poste {WORD} — i5",
        "100000",
        parent_product_id=parent.id,
        price_extra=Decimal("0"),
    )
    upgraded = _product(
        f"Poste {WORD} — i7",
        "120000",
        parent_product_id=parent.id,
        price_extra=Decimal("20000"),
    )
    db_session.add_all([base, upgraded])
    await db_session.flush()
    parent_id = parent.id
    base.sale_price_cached = Decimal("100000")
    upgraded.sale_price_cached = Decimal("120000")
    now = datetime.now(UTC)
    db_session.add(
        Discount(
            discount_type=DiscountType.PROMOTION,
            name="Rentrée −10 %",
            target=DiscountTarget.PRODUCT,
            product_id=parent_id,
            percentage=Decimal("10"),
            start_date=now - timedelta(days=1),
            end_date=now + timedelta(days=7),
        )
    )
    await db_session.commit()
    await _rolled_up_parent(db_session, parent_id)

    modes = await get_product_shipping_modes(parent_id, db_session, current_user=None)
    assert [(m.sale_price, m.regular_price) for m in modes.shipping_modes] == [
        (Decimal("90000"), Decimal("100000")),
        (Decimal("90000"), Decimal("100000")),
    ]
