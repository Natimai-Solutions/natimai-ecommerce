"""What a delivery costs, on a real database: destinations no mode serves,
the delivery an issued quote was made for, customs declaration fees, and the
tariffs an import route accepts."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import admin_setup_checklist as checklist
from app.api.routes.admin_quote_requests import (
    QuoteDeliveryOptionsBody,
    issue_quote_request,
    quote_delivery_options,
)
from app.api.routes.cart import (
    accept_my_quote,
    checkout_my_cart,
    get_checkout_quote,
    get_last_leg_options,
    replace_my_cart_items,
)
from app.core.errors import AppError
from app.features.cart.models.cart import (
    CartItemAddRequest,
    CartReplaceRequest,
    CheckoutRequest,
)
from app.features.cart.models.quote_request import QuoteRequest
from app.features.cart.services.quote import QuoteDelivery, QuoteIssueBody, QuoteLine
from app.features.order.models.order import Order
from app.features.place.models import Place
from app.features.product.models.product import PricingMode, Product
from app.features.shipping.crud import (
    crud_shipping_route,
    crud_shipping_route_tracking,
)
from app.features.shipping.models.route import (
    ShippingRoute,
    ShippingRouteCreate,
    ShippingRouteUpdate,
)
from app.features.shipping.models.route_served_place import RouteServedPlace
from app.features.user.models.user import User
from app.tests import factories as f

pytestmark = pytest.mark.asyncio
D = Decimal


@pytest.fixture(autouse=True)
def _no_supplier_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_a: Any, **_k: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", nothing
    )


async def _shop(
    s: AsyncSession, *, fee: str | None = None, modes: bool = True
) -> SimpleNamespace:
    """Air and sea imports landing at two customs places; home delivery on
    Tahiti (500 F) and air freight to Nuku Hiva (14,500 F). Nothing serves
    Rangiroa."""
    user, admin = await f.make_user(s), await f.make_admin(s)
    supplier = await f.make_place(s, "Supplier", type="supplier", country="FR")
    customs: dict[str, Any] = {
        "customs_clearance": True,
        "customs_declaration_fee": D(fee) if fee else None,
        "country": "PF",
    }
    warehouse = await f.make_place(
        s, "Airport", is_warehouse=True, is_main_warehouse=True, **customs
    )
    port = await f.make_place(s, "Port", type="seaport", **customs)
    islands = {
        name: await f.make_place(s, name, type="island", country="PF")
        for name in ("Tahiti", "Nuku Hiva", "Rangiroa")
    }
    air = await f.make_route(
        s,
        supplier,
        warehouse,
        name="air",
        mode="air",
        service_level="rapide",
        is_default_import=True,
        price_per_kg=D(700),
        route_metadata={"billing_basis": "actual_weight"},
    )
    await f.make_route(
        s,
        supplier,
        port,
        name="sea",
        mode="sea",
        service_level="economique",
        price_per_kg=D(180),
        route_metadata={"billing_basis": "actual_weight"},
    )
    if modes:
        for name, delivery_type, price in (
            ("Tahiti", "home_delivery", 500),
            ("Nuku Hiva", "air_freight", 14500),
        ):
            leg = await f.make_route(
                s,
                warehouse,
                islands[name],
                name=delivery_type,
                mode="road",
                is_to_customer=True,
                last_leg_delivery_type=delivery_type,
                base_price=D(price),
            )
            s.add(RouteServedPlace(route_id=leg.id, place_id=islands[name].id))
    addresses = {
        name: await f.make_address(s, user, place_id=place.id, city=name)
        for name, place in islands.items()
    }
    addresses["none"] = await f.make_address(s, user, place_id=None, city="Rangiroa")
    articles = [
        await f.make_product(
            s,
            name,
            price="10000",
            pricing_mode=PricingMode.IMPORT,
            cost_amount=D(10000),
            cost_currency="XPF",
            customs_rate_pct=D(0),
            margin_rate_pct=D(0),
            weight=10.0,
            supplier_place_id=supplier.id,
        )
        for name in ("Imported", "Imported too")
    ]
    service = await f.make_product(s, "Installation", price="5000", is_service=True)
    shop = SimpleNamespace(
        user=user.id,
        admin=f.actor(admin),
        air=air.id,
        supplier=supplier.id,
        warehouse=warehouse.id,
        islands={name: place.id for name, place in islands.items()},
        addresses={name: address.id for name, address in addresses.items()},
        product=articles[0].id,
        # A cart holds one line per article.
        articles=[article.id for article in articles],
        service=service.id,
    )
    await s.commit()
    return shop


async def _user(s: AsyncSession, shop: SimpleNamespace) -> User:
    user = await s.get(User, shop.user, populate_existing=True)
    assert user is not None
    return user


async def _fill(
    s: AsyncSession, shop: SimpleNamespace, *levels: str, product: Any = None
) -> None:
    await replace_my_cart_items(
        s,
        await _user(s, shop),
        CartReplaceRequest(
            items=[
                CartItemAddRequest(
                    product_id=product or article,
                    quantity=1,
                    import_service_level=level or None,
                )
                for article, level in zip(shop.articles, levels, strict=False)
            ]
        ),
    )


async def _buy(s: AsyncSession, shop: SimpleNamespace, to: str, **kw: Any) -> Order:
    response = await checkout_my_cart(
        s,
        await _user(s, shop),
        CheckoutRequest(
            shipping_address="BP 1",
            shipping_address_id=shop.addresses[to],
            cgv_accepted=True,
            **kw,
        ),
    )
    order = await s.get(Order, response.order_id, populate_existing=True)
    assert order is not None
    return order


async def _recap(s: AsyncSession, shop: SimpleNamespace, to: str, **kw: Any) -> Any:
    args: dict[str, Any] = {"delivery_type": None, "payment_method_id": None, **kw}
    return await get_checkout_quote(
        session=s,
        current_user=await _user(s, shop),
        address_id=shop.addresses[to],
        **args,
    )


async def _options(s: AsyncSession, shop: SimpleNamespace, to: str, **kw: Any) -> Any:
    return await get_last_leg_options(
        s, await _user(s, shop), address_id=shop.addresses[to], place_id=None, **kw
    )


# --- The journey follows the route that was paid ----------------------------


@pytest.mark.parametrize(
    ("levels", "inbound"),
    [
        (("",), ["air"]),  # no choice made: the default route is billed
        (("economique",), ["sea"]),
        (("economique", "rapide"), ["air", "sea"]),
    ],
)
async def test_an_order_is_followed_on_the_import_route_it_paid(
    db_session: AsyncSession, levels: tuple[str, ...], inbound: list[str]
) -> None:
    """Paid « by sea », an order was followed « by air »: the journey took the
    shortest path to the warehouse whatever had been billed."""
    shop = await _shop(db_session)
    await _fill(db_session, shop, *levels)
    order = await _buy(db_session, shop, "Tahiti", delivery_type="home_delivery")

    legs = await crud_shipping_route_tracking.get_trackings_by_order_sequence(
        db_session, order_id=order.id
    )
    names = [leg.route.name for leg in legs]
    assert sorted(names[:-1]) == inbound
    assert names[-1] == "home_delivery"
    # No lot of its own: the import legs can be grouped with other orders'.
    assert all(leg.consolidation_id is None for leg in legs)


async def test_goods_of_a_domestic_supplier_take_no_import_route(
    db_session: AsyncSession,
) -> None:
    """No import freight in the price: no import leg in the journey."""
    shop = await _shop(db_session)
    local = await f.make_place(
        db_session, "Local supplier", type="supplier", country="PF"
    )
    warehouse = await db_session.get(Place, shop.warehouse)
    assert warehouse is not None
    await f.make_route(db_session, local, warehouse, name="van", mode="road")
    product = await db_session.get(Product, shop.product)
    assert product is not None
    product.supplier_place_id = local.id
    db_session.add(product)
    await db_session.commit()
    await _fill(db_session, shop, "economique")
    order = await _buy(db_session, shop, "Tahiti", delivery_type="home_delivery")

    legs = await crud_shipping_route_tracking.get_trackings_by_order_sequence(
        db_session, order_id=order.id
    )
    assert [leg.route.name for leg in legs] == ["van", "home_delivery"]


# --- Destinations no mode serves --------------------------------------------


@pytest.mark.parametrize(
    ("to", "reason", "code"),
    [
        ("Rangiroa", "not_served", "checkout.destination.not_served"),
        ("none", "zone_missing", "checkout.address_zone.required"),
    ],
)
async def test_an_unserved_destination_is_not_delivered_for_free(
    db_session: AsyncSession, to: str, reason: str, code: str
) -> None:
    shop = await _shop(db_session)
    await _fill(db_session, shop, "rapide")

    options = await _options(db_session, shop, to)
    assert (options.options, options.unserved_reason) == ([], reason)
    with pytest.raises(AppError) as refused:
        await _buy(db_session, shop, to)
    assert refused.value.code == code

    # A service travels to nobody: ordered from anywhere.
    await _fill(db_session, shop, "", product=shop.service)
    assert (await _options(db_session, shop, to)).unserved_reason is None
    assert (await _buy(db_session, shop, to)).shipping_fee_amount == 0


async def test_a_shop_without_delivery_modes_still_delivers_for_free(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session, modes=False)
    await _fill(db_session, shop, "rapide")
    assert (await _options(db_session, shop, "Rangiroa")).unserved_reason is None
    assert (await _buy(db_session, shop, "Rangiroa")).shipping_fee_amount == 0


async def test_a_served_destination_requires_its_mode(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    await _fill(db_session, shop, "rapide")
    with pytest.raises(AppError) as refused:
        await _buy(db_session, shop, "Tahiti")
    assert refused.value.code == "checkout.delivery_type.required"


# --- The delivery of an issued quote ----------------------------------------


async def _issue(
    s: AsyncSession,
    shop: SimpleNamespace,
    *,
    fee: int,
    delivery_type: str | None,
    place: str | None,
    product: uuid.UUID | None = None,
) -> uuid.UUID:
    request = await f.make_quote(
        s,
        await _user(s, shop),
        quote_number=None,
        items_snapshot={"currency": "XPF", "items": []},
    )
    quote_id = request.id
    await s.commit()
    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=product or shop.product,
                    product_name="Imported",
                    quantity=1,
                    unit_price=D(400000),
                )
            ],
            shipping_fee_amount=D(fee),
            delivery=QuoteDelivery(
                delivery_type=delivery_type,
                place_id=shop.islands[place] if place else None,
            ),
            send_email=False,
        ),
        s,
        shop.admin,
    )
    # The session's own user, as the route gets it: its commits expire it.
    await accept_my_quote(quote_id, s, await _user(s, shop))
    return quote_id


async def test_a_quote_is_ordered_with_the_delivery_it_priced(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s, fee="3000")
    quote_id = await _issue(
        s, shop, fee=9000, delivery_type="air_freight", place="Nuku Hiva"
    )

    offered = await _options(s, shop, "Nuku Hiva", quote_request_id=quote_id)
    assert [(o.delivery_type, o.amount) for o in offered.options] == [
        ("air_freight", 9000)
    ]
    elsewhere = await _options(s, shop, "Tahiti", quote_request_id=quote_id)
    assert elsewhere.options == []
    assert elsewhere.unserved_reason == "quote_destination"
    assert elsewhere.quoted_place_name == "Nuku Hiva"

    for to, mode in (
        ("Tahiti", "home_delivery"),
        ("Tahiti", "air_freight"),
        ("none", "air_freight"),
        ("Nuku Hiva", None),
    ):
        with pytest.raises(AppError) as refused:
            await _buy(s, shop, to, delivery_type=mode, quote_request_id=quote_id)
        assert refused.value.code == "quote.delivery_mismatch"
        await s.rollback()

    recap = await _recap(
        s, shop, "Nuku Hiva", delivery_type="air_freight", quote_request_id=quote_id
    )
    order = await _buy(
        s, shop, "Nuku Hiva", delivery_type="air_freight", quote_request_id=quote_id
    )
    # The fee is the whole delivery: no declaration fee on top, and the
    # recorded breakdown adds up to what is billed.
    assert recap.total_amount == order.total_amount == 409000
    assert order.shipping_fee_amount == 9000
    breakdown = order.shipping_cost_breakdown
    assert breakdown is not None
    assert D(breakdown["total_fee"]) == 9000
    assert breakdown["customs_declaration_fees"] == []
    assert [D(seg["total_fee"]) for seg in breakdown["segments"]] == [9000]


async def test_a_quote_reaches_a_destination_no_mode_serves(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s)
    quote_id = await _issue(s, shop, fee=20000, delivery_type=None, place="Rangiroa")
    offered = await _options(s, shop, "Rangiroa", quote_request_id=quote_id)
    assert (offered.quoted, offered.options, offered.unserved_reason) == (
        True,
        [],
        None,
    )
    order = await _buy(s, shop, "Rangiroa", quote_request_id=quote_id)
    assert order.shipping_fee_amount == 20000
    assert order.delivery_type is None


async def test_a_quote_of_services_is_ordered_from_any_address(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s)
    quote_id = await _issue(
        s, shop, fee=0, delivery_type=None, place="Tahiti", product=shop.service
    )
    offered = await _options(s, shop, "Rangiroa", quote_request_id=quote_id)
    assert (offered.quoted, offered.unserved_reason) == (True, None)
    order = await _buy(s, shop, "Rangiroa", quote_request_id=quote_id)
    assert order.shipping_fee_amount == 0


async def test_a_quote_issued_before_the_delivery_was_recorded_stays_orderable(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s)
    quote_id = await _issue(s, shop, fee=700, delivery_type=None, place=None)
    quote = await s.get(QuoteRequest, quote_id, populate_existing=True)
    assert quote is not None and quote.quote_snapshot is not None
    quote.quote_snapshot = {
        k: v for k, v in quote.quote_snapshot.items() if k != "delivery"
    }
    s.add(quote)
    await s.commit()
    order = await _buy(
        s, shop, "Tahiti", delivery_type="home_delivery", quote_request_id=quote_id
    )
    assert order.shipping_fee_amount == 700


async def test_a_quote_names_a_mode_that_serves_its_zone(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    with pytest.raises(AppError) as refused:
        await _issue(
            db_session, shop, fee=1, delivery_type="air_freight", place="Tahiti"
        )
    assert refused.value.code == "checkout.delivery_type.unavailable"


async def test_the_quote_form_prices_the_modes_of_a_zone(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s, fee="3000")
    request = await f.make_quote(s, await _user(s, shop), quote_number=None)
    quote_id = request.id
    await s.commit()

    async def price(place: str) -> Any:
        return await quote_delivery_options(
            quote_id,
            QuoteDeliveryOptionsBody(
                lines=[
                    QuoteLine(
                        product_id=shop.product,
                        product_name="Imported",
                        quantity=1,
                        unit_price=D(1),
                    )
                ],
                place_id=shop.islands[place],
            ),
            s,
            shop.admin,
        )

    served = await price("Nuku Hiva")
    assert [(o.delivery_type, o.amount) for o in served.options] == [
        ("air_freight", 14500)
    ]
    assert served.customs_declaration_fee == 3000
    assert (await price("Rangiroa")).unserved_reason == "not_served"


# --- Customs declaration fees -----------------------------------------------


@pytest.mark.parametrize(
    ("levels", "billed"),
    [(("rapide",), 3000), (("economique",), 3000), (("rapide", "economique"), 6000)],
)
async def test_only_the_borders_the_order_crosses_are_declared(
    db_session: AsyncSession, levels: tuple[str, ...], billed: int
) -> None:
    shop = await _shop(db_session, fee="3000")
    await _fill(db_session, shop, *levels)
    recap = await _recap(db_session, shop, "Tahiti", delivery_type="home_delivery")
    order = await _buy(db_session, shop, "Tahiti", delivery_type="home_delivery")
    assert recap.customs_declaration_fee == billed
    assert order.shipping_fee_amount == 500 + billed
    assert recap.total_amount == order.total_amount


async def test_without_import_routes_every_active_border_is_declared(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s, fee="3000")
    # The historical shop: a route to the border, no import mode.
    air = await s.get(ShippingRoute, shop.air)
    assert air is not None
    air.service_level = None
    air.is_default_import = False
    s.add(air)
    await s.commit()
    from app.features.order.services.checkout_shipping import customs_declaration_fees
    from app.features.product.models.product import Product
    from app.features.product.services.lead_times import EstimateLine
    from app.features.shipping.services.import_routes import forget_import_routes

    forget_import_routes(s)
    product = await s.get(Product, shop.product)
    assert product is not None
    assert await customs_declaration_fees(s, []) == []
    assert await customs_declaration_fees(s, [EstimateLine(product, 1, "gone")])


# --- Tariffs of an import route ---------------------------------------------


@pytest.mark.parametrize(
    "tariff",
    [
        {"weight_bands": [{"max_kg": "5", "price": "1500"}]},
        {"free_shipping_threshold": D(5000)},
        {"free_shipping_threshold": D(0)},
        {"route_metadata": {"min_total": 5000}},
        {"route_metadata": {"weight_unit": "lb"}},
    ],
)
async def test_an_import_route_refuses_a_tariff_it_would_not_bill(
    db_session: AsyncSession, tariff: dict[str, Any]
) -> None:
    s = db_session
    shop = await _shop(s)
    places = {"from_place_id": shop.supplier, "to_place_id": shop.warehouse}
    with pytest.raises(AppError) as refused:
        await crud_shipping_route.create(
            s,
            data=ShippingRouteCreate(
                **places, name="x", mode="air", service_level="ecologique", **tariff
            ),
            user=None,
        )
    assert refused.value.code == "shipping_route.import_tariff_unsupported"
    with pytest.raises(AppError):
        await crud_shipping_route.update(
            s, id=shop.air, data=ShippingRouteUpdate(**tariff), user=None
        )
    # The same tariff on an ordinary leg is what it is made for; it cannot
    # then become an import route as it stands.
    leg = await crud_shipping_route.create(
        s,
        data=ShippingRouteCreate(
            from_place_id=shop.warehouse,
            to_place_id=shop.islands["Tahiti"],
            name="y",
            mode="road",
            **tariff,
        ),
        user=None,
    )
    with pytest.raises(AppError):
        await crud_shipping_route.update(
            s, id=leg.id, data=ShippingRouteUpdate(service_level="eco"), user=None
        )


async def test_an_import_route_saved_with_such_a_tariff_is_reported_and_repairable(
    db_session: AsyncSession,
) -> None:
    s = db_session
    shop = await _shop(s)

    async def freight_item() -> tuple[str, int | None]:
        items, _ = await checklist._build(s)
        item = next(i for i in items if i.key == "import_freight_rate")
        return item.status, item.count

    assert await freight_item() == ("done", 0)
    air = await s.get(ShippingRoute, shop.air)
    assert air is not None
    air.weight_bands = cast(Any, [{"max_kg": 5, "price": 1500}])
    air.price_per_kg = None
    s.add(air)
    await s.commit()
    assert await freight_item() == ("todo", 1)

    await crud_shipping_route.update(
        s, id=shop.air, data=ShippingRouteUpdate(name="Air"), user=None
    )
    await crud_shipping_route.update(
        s,
        id=shop.air,
        data=ShippingRouteUpdate(weight_bands=None, price_per_kg=D(700)),
        user=None,
    )
    await s.commit()
    assert await freight_item() == ("done", 0)
