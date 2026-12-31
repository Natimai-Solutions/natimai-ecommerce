"""Delivery of a checkout: the routes billed, and what each delivery mode costs.

The destination chain of an address or a zone, the last-leg route behind the
customer's ``delivery_type`` (the import leg is never billed here: its freight
is in the product price), what a destination no mode serves gets, the customs
declaration fees, and the priced delivery options of a cart or of a product
page.
"""

import uuid
from collections.abc import Sequence
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart_item
from app.features.cart.models.cart import (
    Cart,
    CartItem,
    LastLegOption,
    LastLegOptionsResponse,
    PickupPlaceInfo,
)
from app.features.cart.models.quote_request import QuoteRequest
from app.features.cart.services.line_pricing import get_active_product_or_404
from app.features.cart.services.quote import (
    QuotedDelivery,
    quote_currency,
    quoted_delivery,
)
from app.features.place.crud import crud_place
from app.features.place.models import NODE_PLACE_TYPES, Place
from app.features.product.models.product import Product, is_service_product
from app.features.product.services.lead_times import (
    EstimateLine,
    order_upstream_days,
    with_last_leg,
)
from app.features.product.services.pricing import product_applies_customs
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.services import (
    CustomsDeclarationFee,
    calculate_shipping_for_routes,
)
from app.features.shipping.services.import_routes import import_route_for_level
from app.features.shipping.services.last_leg import (
    has_last_leg_modes,
    resolve_last_leg_options,
)
from app.features.shipping.services.origin import load_origin_context
from app.features.user.models.address import Address
from app.utils.money import quantize_amount


async def customs_declaration_fees(
    session: AsyncSession,
    lines: Sequence[EstimateLine],
) -> list[CustomsDeclarationFee]:
    """Fixed charges owed once per customs declaration for this shipment.

    The fee lives on the customs ``Place`` and not on the route: several
    corridors (France, US, Asie…) landing at the same border still produce a
    single declaration, and deduplicating by place is what keeps it that way.
    Only the borders this shipment crosses are billed — where the import
    routes of its lines land (each line's mode, the default one without) —
    and an unset (or zero) fee bills nothing: the amount is a deployment
    parameter, like the customs rates of F1/F2.

    Nothing is billed when every product comes from a domestic origin (a
    supplier in the main warehouse's country — see shipping/services/
    origin.py): such an order clears no customs. A product without a
    configured origin keeps the historical behaviour and is billed.

    Two known limitations, both erring on the over-charging side (which is
    visible and refundable, unlike under-charging): an order served entirely
    from local stock clears no customs yet pays the fee — the line-to-segment
    allocation only happens later, inside the checkout transaction — and when
    several orders are consolidated into one declaration, each carries the
    whole fee. Set the amount to the expected per-order share until the
    logistics phase makes the billing consolidation-aware.

    A service article clears no customs: a shipment of services only
    declares nothing.
    """
    physical = [line for line in lines if not is_service_product(line.product)]
    if not physical:
        return []
    origin_context = await load_origin_context(session)
    crossing = [
        line
        for line in physical
        if await product_applies_customs(session, line.product, context=origin_context)
    ]
    if not crossing:
        return []

    landing: set[uuid.UUID | None] = set()
    for level in {line.service_level for line in crossing}:
        route = await import_route_for_level(session, level)
        landing.add(route.to_place_id if route is not None else None)
    places = (
        await session.exec(
            select(Place).where(
                col(Place.id).in_([pid for pid in landing if pid is not None]),
                col(Place.customs_clearance).is_(True),
            )
        )
    ).all()
    if len(places) < len(landing):
        # A shop without import routes, or whose import route lands before
        # the border: which one is crossed is unknown, so every border an
        # active route reaches is billed, as before.
        reached = select(col(ShippingRoute.to_place_id)).where(
            col(ShippingRoute.is_active).is_(True)
        )
        places = (
            await session.exec(
                select(Place).where(
                    col(Place.customs_clearance).is_(True),
                    col(Place.id).in_(reached),
                )
            )
        ).all()
    return [
        CustomsDeclarationFee(
            place_id=place.id,
            place_name=place.name,
            amount=Decimal(str(place.customs_declaration_fee)),
        )
        for place in places
        if place.customs_declaration_fee and place.customs_declaration_fee > 0
    ]


class DeliveryOffer(StrEnum):
    """What the shop offers a destination."""

    #: At least one delivery mode serves it.
    OFFERED = "offered"
    #: The shop has no delivery mode at all: its deliveries are free (what
    #: the « Modes de livraison » screen says).
    FREE = "free"
    #: Modes exist, none for this destination: only a quote can price it.
    NOT_SERVED = "not_served"
    #: Modes exist, but the address has no delivery zone to match them with.
    ZONE_MISSING = "zone_missing"


async def delivery_offer(
    session: AsyncSession, destination_chain: list[uuid.UUID]
) -> DeliveryOffer:
    """Whether a destination is served, and why not. An unserved one was
    delivered free of charge: no mode to choose, hence no fee."""
    if await resolve_last_leg_options(session, destination_chain=destination_chain):
        return DeliveryOffer.OFFERED
    if not await has_last_leg_modes(session):
        return DeliveryOffer.FREE
    return DeliveryOffer.NOT_SERVED if destination_chain else DeliveryOffer.ZONE_MISSING


async def delivery_offer_for_address(
    session: AsyncSession, *, user_id: uuid.UUID, address_id: uuid.UUID | None
) -> DeliveryOffer:
    """What the storefront offers for this address (:func:`delivery_offer`)."""
    address = await load_user_address(session, user_id=user_id, address_id=address_id)
    return await delivery_offer(
        session, await destination_chain_for_address(session, address=address)
    )


def check_quoted_delivery(
    quoted: QuotedDelivery,
    *,
    delivery_type: str | None,
    pickup_place_id: uuid.UUID | None,
    destination_chain: list[uuid.UUID],
) -> None:
    """The fee of an issued quote is the price of one delivery: the mode, the
    pickup point and the zone it was made for. Refused for another one, or a
    fee agreed for the island next door paid any freight."""
    if (
        delivery_type != quoted.delivery_type
        or (quoted.pickup_place_id and pickup_place_id != quoted.pickup_place_id)
        or not quoted.serves(destination_chain)
    ):
        raise AppError(
            code="quote.delivery_mismatch",
            status_code=409,
            message=(
                "This quote was made for another delivery mode or destination: ask for a new quote."
            ),
            details={
                "delivery_type": quoted.delivery_type,
                "place_name": quoted.pickup_place_name or quoted.place_name,
            },
        )


def lines_of(
    items: Sequence[CartItem], products_by_id: dict[uuid.UUID, Product]
) -> list[EstimateLine]:
    """The cart's lines as the delivery reads them."""
    return [
        EstimateLine(
            product=products_by_id[item.product_id],
            quantity=item.quantity,
            service_level=getattr(item, "import_service_level", None),
        )
        for item in items
    ]


def compute_checkout_declared_value_and_weight(
    *,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
) -> tuple[Decimal, Decimal]:
    """Compute checkout declared value and weight of what ships.

    A service article (installation, configuration…) ships nothing: neither
    its price nor a weight enters the freight.
    """
    declared_value = Decimal("0")
    total_weight_kg = Decimal("0")

    for item in items:
        product = products_by_id[item.product_id]
        if is_service_product(product):
            continue
        item_quantity = Decimal(item.quantity)
        declared_value += item.unit_price * item_quantity

        product_weight_value = getattr(product, "weight", None)
        if product_weight_value is not None:
            product_weight = Decimal(str(product_weight_value))
            if product_weight > 0:
                total_weight_kg += product_weight * item_quantity

    return declared_value, total_weight_kg


async def destination_chain_for_address(
    session: AsyncSession,
    *,
    address: Address | None,
) -> list[uuid.UUID]:
    """Destination chain of an address, nearest zone first (île → ... → pays).

    Empty when the address has no resolved zone — only destination-independent
    delivery modes (always_available / legacy unscoped) are then offered.
    """
    if address is None or address.place_id is None:
        return []
    chain = await crud_place.get_ancestor_chain(session, place_id=address.place_id)
    return [place.id for place in chain]


async def load_user_address(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
) -> Address | None:
    """One of the user's own addresses, or None (foreign ids are rejected)."""
    if address_id is None:
        return None
    result = await session.exec(
        select(Address).where(
            Address.id == address_id,
            Address.user_id == user_id,
            col(Address.is_active).is_(True),
        )
    )
    return result.first()


async def resolve_last_leg_route(
    session: AsyncSession,
    *,
    delivery_type: str | None,
    destination_chain: list[uuid.UUID] | None = None,
    pickup_place_id: uuid.UUID | None = None,
) -> ShippingRoute | None:
    """Active last-leg route (``is_to_customer``) priced for the chosen delivery mode.

    The admin tags each last-leg route with a free-form ``last_leg_delivery_type``
    (e.g. ``home_delivery``, ``air_freight``, ``sea_freight``…); the checkout maps
    the customer's ``delivery_type`` to that route so its tariff (base_price +
    price_per_kg × weight) is added to the order total. Modes are not a fixed
    enum — any value an admin configures on a route becomes a selectable mode.

    When a ``destination_chain`` is given, only routes serving that destination
    qualify (most specific zone first) — see ``resolve_last_leg_options``.

    A pickup mode may list several pickup points: ``pickup_place_id`` picks
    one (``None`` when it is not offered). Without it, the mode's best offer
    is used, as before pickup points could be chosen.
    """
    if not delivery_type:
        return None
    options = [
        option
        for option in await resolve_last_leg_options(
            session, destination_chain=destination_chain or []
        )
        if option.delivery_type == delivery_type
    ]
    if pickup_place_id is not None:
        options = [o for o in options if o.pickup_place_id == pickup_place_id]
    # Options come best-first within a mode.
    return options[0].route if options else None


async def destination_chain_for_place(
    session: AsyncSession, place_id: uuid.UUID | None
) -> list[uuid.UUID]:
    """Destination chain of a zone picked by a visitor (île → ... → pays)."""
    if place_id is None:
        return []
    chain = await crud_place.get_ancestor_chain(session, place_id=place_id)
    return [place.id for place in chain]


async def priced_last_leg_options(
    session: AsyncSession,
    *,
    cart: Cart | None,
    user: Any,
    destination_chain: list[uuid.UUID],
) -> LastLegOptionsResponse:
    """Each delivery mode serving the destination, priced for ``cart``.

    Mirrors the pricing applied at ``POST /cart/checkout`` (base_price +
    price_per_kg × billable weight), with the customs charge shown apart
    (billed once per shipment, F3).
    """
    if cart is None:
        return LastLegOptionsResponse(currency=settings.REFERENCE_CURRENCY, options=[])

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    products_by_id: dict[uuid.UUID, Product] = {}
    try:
        for item in items:
            products_by_id[item.product_id] = await get_active_product_or_404(
                session,
                product_id=item.product_id,
                user=user,
                service_level=getattr(item, "import_service_level", None),
                allow_quote_only=True,
            )
    except AppError:
        # A cart line is no longer purchasable; no quote to show (checkout will
        # surface the real error). Return no priced options rather than 404.
        return LastLegOptionsResponse(currency=cart.currency, options=[])

    declared_value, total_weight_kg = compute_checkout_declared_value_and_weight(
        items=items,
        products_by_id=products_by_id,
    )
    return await price_last_legs(
        session,
        declared_value=declared_value,
        total_weight_kg=total_weight_kg,
        currency=cart.currency,
        destination_chain=destination_chain,
        lines=lines_of(items, products_by_id),
    )


async def _quote_ships_nothing(session: AsyncSession, quote: QuoteRequest) -> bool:
    """A quote of services only: ordered from any address, whatever its zone."""
    product_ids = {
        uuid.UUID(str(line["product_id"]))
        for line in (quote.quote_snapshot or {}).get("lines") or []
        if line.get("product_id")
    }
    products = (
        await session.exec(select(Product).where(col(Product.id).in_(product_ids)))
    ).all()
    return bool(products) and all(is_service_product(p) for p in products)


async def quoted_last_leg_options(
    session: AsyncSession,
    quote: QuoteRequest,
    *,
    destination_chain: list[uuid.UUID],
) -> LastLegOptionsResponse | None:
    """The delivery of an issued quote, for its checkout: the mode it was made
    for at the fee it names, or no mode when the shop arranges the delivery.
    ``None`` for a quote issued before the delivery was recorded."""
    quoted = quoted_delivery(quote)
    if quoted is None:
        return None
    currency = quote_currency(quote)
    response = LastLegOptionsResponse(currency=currency, quoted=True)
    if await _quote_ships_nothing(session, quote):
        return response
    if not quoted.serves(destination_chain):
        response.unserved_reason = "quote_destination"
        response.quoted_place_name = quoted.place_name
        return response
    if quoted.delivery_type is None:
        return response
    route = await resolve_last_leg_route(
        session,
        delivery_type=quoted.delivery_type,
        destination_chain=destination_chain,
        pickup_place_id=quoted.pickup_place_id,
    )
    if route is None:
        # The mode was withdrawn since: the checkout would refuse it.
        response.unserved_reason = DeliveryOffer.NOT_SERVED.value
        return response
    response.options = [
        LastLegOption(
            delivery_type=quoted.delivery_type,
            label=quoted.label or route.customer_label,
            amount=Decimal(
                str((quote.quote_snapshot or {}).get("shipping_fee_amount") or 0)
            ),
            currency=currency,
            eta_days=route.eta_days,
            route_name=route.name,
            pickup_place=_pickup_place_info(route),
        )
    ]
    return response


def _pickup_place_info(route: ShippingRoute) -> PickupPlaceInfo | None:
    """The pickup point of a last-leg route, for the checkout.

    A pickup route (``mode == "pickup"``) ends where the customer collects the
    parcel: its destination place. Only a physical node (shop, warehouse,
    address…) is shown — a geographic zone left as destination by an older
    setup is not an address the customer can go to.
    """
    if route.mode != "pickup":
        return None
    place = route.to_place
    if place is None or place.type not in NODE_PLACE_TYPES:
        return None
    return PickupPlaceInfo(
        place_id=place.id,
        name=place.name,
        address_line1=place.address_line1 or None,
        address_line2=place.address_line2 or None,
        postal_code=place.postal_code or None,
        city=place.city or None,
        country=place.country or None,
    )


async def price_last_legs(
    session: AsyncSession,
    *,
    lines: list[EstimateLine],
    declared_value: Decimal,
    total_weight_kg: Decimal,
    currency: str,
    destination_chain: list[uuid.UUID],
) -> LastLegOptionsResponse:
    """Price every delivery mode serving the destination for this shipment.

    Each option also carries the order's delivery estimate
    (``order_eta_days``, see ``lead_times``): the slowest line's upstream days
    plus that option's own delay. With no option, ``unserved_reason`` says
    whether the destination is not served or its zone is unknown.
    """
    # Delivery modes are driven by the admin's configured last-leg routes, not a
    # fixed enum: any mode whose route serves this destination appears.
    offers = await resolve_last_leg_options(
        session, destination_chain=destination_chain
    )
    declaration_fee_total = sum(
        (fee.amount for fee in await customs_declaration_fees(session, lines)),
        Decimal("0.00"),
    )

    # Services only: nothing ships, every mode is free (as at the checkout).
    ships_nothing = bool(lines) and all(is_service_product(ln.product) for ln in lines)
    upstream = (
        await order_upstream_days(session, lines)
        if lines and not ships_nothing
        else None
    )
    options: list[LastLegOption] = []
    for candidate in offers:
        route = candidate.route
        summary = calculate_shipping_for_routes(
            routes=[] if ships_nothing else [route],
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
        )
        options.append(
            LastLegOption(
                delivery_type=candidate.delivery_type,
                label=route.customer_label,
                amount=summary.total_fee,
                currency=currency,
                eta_days=route.eta_days,
                order_eta_days=with_last_leg(upstream, route.eta_days),
                route_name=route.name,
                pickup_place=_pickup_place_info(route),
            )
        )

    unserved: str | None = None
    if not offers and not ships_nothing:
        offer = await delivery_offer(session, destination_chain)
        if offer in (DeliveryOffer.NOT_SERVED, DeliveryOffer.ZONE_MISSING):
            unserved = offer.value
    return LastLegOptionsResponse(
        currency=currency,
        options=options,
        unserved_reason=unserved,
        customs_declaration_fee=quantize_amount(declaration_fee_total, currency),
    )
