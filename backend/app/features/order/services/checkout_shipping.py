"""Delivery of a checkout: the routes billed, and what each delivery mode costs.

The destination chain of an address or a zone, the last-leg route behind the
customer's ``delivery_type``, the routes an API client names or a preference
picks (never an import leg: its freight is in the product price), the
customs declaration fees, and the priced delivery options of a cart or of a
product page.
"""

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart_item
from app.features.cart.models.cart import (
    Cart,
    CartItem,
    CheckoutShippingPreference,
    LastLegOption,
    LastLegOptionsResponse,
    PickupPlaceInfo,
)
from app.features.cart.services.line_pricing import get_active_product_or_404
from app.features.place.crud import crud_place
from app.features.place.models import NODE_PLACE_TYPES, Place
from app.features.product.models.product import Product, is_service_product
from app.features.product.services.lead_times import (
    EstimateLine,
    order_upstream_days,
    with_last_leg,
)
from app.features.product.services.pricing import product_applies_customs
from app.features.shipping.crud import crud_shipping_route
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.services import (
    CustomsDeclarationFee,
    calculate_shipping_for_routes,
)
from app.features.shipping.services.last_leg import resolve_last_leg_options
from app.features.shipping.services.origin import load_origin_context
from app.features.user.models.address import Address
from app.utils.money import quantize_amount


def _route_total_cost(
    route: ShippingRoute,
    *,
    total_weight_kg: Decimal,
    declared_value: Decimal,
    currency: str,
) -> Decimal:
    """Execute route total cost."""
    summary = calculate_shipping_for_routes(
        routes=[route],
        total_weight_kg=total_weight_kg,
        declared_value=declared_value,
        currency=currency,
    )
    return summary.total_fee


def _route_preference_sort_key(
    route: ShippingRoute,
    preference: CheckoutShippingPreference,
    *,
    total_weight_kg: Decimal,
    declared_value: Decimal,
    currency: str,
) -> tuple[float, float, float]:
    """Execute route preference sort key."""
    route_priority = float(route.priority if route.priority is not None else 999)
    eta_days = float(route.eta_days if route.eta_days is not None else 9999)
    carbon = (
        route.carbon_footprint_kg_co2e
        if route.carbon_footprint_kg_co2e is not None
        else 999999.0
    )

    if preference == CheckoutShippingPreference.FASTEST:
        return (eta_days, carbon, route_priority)

    if preference == CheckoutShippingPreference.ECO_FRIENDLY:
        return (carbon, eta_days, route_priority)

    # CHEAPEST: rank by the actually recomputed segment cost (not display priority).
    route_cost = float(
        _route_total_cost(
            route,
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
        )
    )
    return (route_cost, eta_days, route_priority)


async def _import_route_ids(
    session: AsyncSession,
    routes: list[ShippingRoute],
) -> set[uuid.UUID]:
    """Ids of the routes among ``routes`` that cross the customs border.

    A route is an import leg when its destination clears customs
    (``Place.customs_clearance``) — never a route to the customer: an in-store
    pickup at the customs warehouse is a last leg, billed as one. Its variable
    freight already sits inside the product's CAF unit price (see
    product/services/pricing.py), so billing it again as a cart shipping fee
    would charge the import twice.
    """
    legs = [route for route in routes if not route.is_to_customer]
    if not legs:
        return set()

    to_place_ids = {route.to_place_id for route in legs}
    result = await session.exec(
        select(col(Place.id)).where(
            col(Place.id).in_(to_place_ids),
            col(Place.customs_clearance).is_(True),
        )
    )
    customs_place_ids = set(result.all())
    return {route.id for route in legs if route.to_place_id in customs_place_ids}


async def customs_declaration_fees(
    session: AsyncSession,
    products: Sequence[Product] = (),
) -> list[CustomsDeclarationFee]:
    """Fixed charges owed once per customs declaration for this shipment.

    The fee lives on the customs ``Place`` and not on the route: several
    corridors (France, US, Asie…) landing at the same border still produce a
    single declaration, and deduplicating by place is what keeps it that way.
    Only borders actually served by an active route are billed, and an unset
    (or zero) fee bills nothing — the amount is a deployment parameter, like
    the customs rates of F1/F2.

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
    if products:
        physical = [p for p in products if not is_service_product(p)]
        if not physical:
            return []
        origin_context = await load_origin_context(session)
        crossing = [
            await product_applies_customs(session, product, context=origin_context)
            for product in physical
        ]
        if not any(crossing):
            return []

    active_route_destinations = select(col(ShippingRoute.to_place_id)).where(
        col(ShippingRoute.is_active).is_(True)
    )
    result = await session.exec(
        select(Place).where(
            col(Place.customs_clearance).is_(True),
            col(Place.customs_declaration_fee) > 0,
            col(Place.id).in_(active_route_destinations),
        )
    )
    return [
        CustomsDeclarationFee(
            place_id=place.id,
            place_name=place.name,
            amount=Decimal(str(place.customs_declaration_fee)),
        )
        for place in result.all()
    ]


async def _last_legs_serving(
    session: AsyncSession, destination_chain: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Ids of the last-leg routes the checkout may bill for this destination:
    the ones the storefront offers (``resolve_last_leg_options``), every
    pickup point included."""
    options = await resolve_last_leg_options(
        session, destination_chain=destination_chain
    )
    return {option.route.id for option in options}


async def delivery_modes_offered(
    session: AsyncSession, *, user_id: uuid.UUID, address_id: uuid.UUID | None
) -> bool:
    """Whether the storefront offers a delivery mode for this address."""
    address = await load_user_address(session, user_id=user_id, address_id=address_id)
    chain = await destination_chain_for_address(session, address=address)
    return bool(await _last_legs_serving(session, chain))


async def resolve_selected_checkout_routes(
    session: AsyncSession,
    *,
    shipping_route_ids: list[uuid.UUID],
    destination_chain: list[uuid.UUID],
) -> list[ShippingRoute]:
    """The routes an API client names, checked: active, not an import leg, and
    a last leg only if it serves the shipping address — otherwise a caller
    could bill itself the cheapest last leg of another island."""
    if not shipping_route_ids:
        return []

    ordered_route_ids: list[uuid.UUID] = []
    seen_route_ids: set[uuid.UUID] = set()

    for route_id in shipping_route_ids:
        if route_id in seen_route_ids:
            continue
        seen_route_ids.add(route_id)
        ordered_route_ids.append(route_id)

    statement = select(ShippingRoute).where(
        col(ShippingRoute.id).in_(ordered_route_ids),
        col(ShippingRoute.is_active).is_(True),
    )
    result = await session.exec(statement)
    routes = list(result.all())

    route_by_id = {route.id: route for route in routes}
    missing_route_ids = [
        str(route_id) for route_id in ordered_route_ids if route_id not in route_by_id
    ]
    if missing_route_ids:
        raise AppError(
            code="shipping.route.unknown_or_inactive",
            status_code=400,
            message="This delivery mode is no longer available: choose another one.",
            details={"route_ids": missing_route_ids},
        )

    import_route_ids = await _import_route_ids(session, routes)
    if import_route_ids:
        raise AppError(
            code="shipping.route.import_not_billable",
            status_code=400,
            message=(
                "An import route is already in the product price: it cannot be billed as shipping."
            ),
            details={"route_ids": sorted(str(rid) for rid in import_route_ids)},
        )

    last_legs = [route for route in routes if route.is_to_customer]
    if last_legs:
        serving = await _last_legs_serving(session, destination_chain)
        foreign = sorted(str(r.id) for r in last_legs if r.id not in serving)
        if foreign:
            raise AppError(
                code="shipping.route.destination_not_served",
                status_code=400,
                message="This delivery mode does not serve this destination: choose another one.",
                details={"route_ids": foreign},
            )

    return [route_by_id[route_id] for route_id in ordered_route_ids]


async def select_checkout_routes_by_preference(
    session: AsyncSession,
    *,
    preference: CheckoutShippingPreference | None,
    total_weight_kg: Decimal,
    declared_value: Decimal,
    currency: str,
    destination_chain: list[uuid.UUID],
    include_customer_routes: bool = True,
) -> list[ShippingRoute]:
    """Automatic route selection for API clients that send a preference.

    ``include_customer_routes=False`` when the checkout carries a
    ``delivery_type``: the last leg is then the route the customer explicitly
    chose, and picking "the fastest customer route" here on top of it would
    bill two last legs (and track the wrong one) whenever they differ.
    """
    if preference is None:
        return []

    def sort_key(route: ShippingRoute) -> tuple[float, float, float]:
        """Execute sort key."""
        return _route_preference_sort_key(
            route,
            preference,
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
        )

    selected_routes: list[ShippingRoute] = []

    intermediary_routes = await crud_shipping_route.get_intermediary_routes(
        session=session,
    )
    # Drop the import legs: their freight is already in the product price.
    import_ids = await _import_route_ids(session, intermediary_routes)
    intermediary_routes = [r for r in intermediary_routes if r.id not in import_ids]
    if intermediary_routes:
        selected_routes.append(min(intermediary_routes, key=sort_key))

    if not include_customer_routes:
        return selected_routes

    serving = await _last_legs_serving(session, destination_chain)
    customer_routes = [
        route
        for route in await crud_shipping_route.get_customer_routes(session=session)
        if route.id in serving
    ]
    if customer_routes:
        selected_customer_route = min(customer_routes, key=sort_key)
        if not selected_routes or selected_routes[-1].id != selected_customer_route.id:
            selected_routes.append(selected_customer_route)

    return selected_routes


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
        products=list(products_by_id.values()),
        declared_value=declared_value,
        total_weight_kg=total_weight_kg,
        currency=cart.currency,
        destination_chain=destination_chain,
        estimate_lines=[
            EstimateLine(
                product=products_by_id[item.product_id],
                quantity=item.quantity,
                service_level=getattr(item, "import_service_level", None),
            )
            for item in items
        ],
    )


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
    products: list[Product],
    declared_value: Decimal,
    total_weight_kg: Decimal,
    currency: str,
    destination_chain: list[uuid.UUID],
    estimate_lines: list[EstimateLine] | None = None,
) -> LastLegOptionsResponse:
    """Price every delivery mode serving the destination for this shipment.

    With ``estimate_lines`` each option also carries the order's delivery
    estimate (``order_eta_days``, see ``lead_times``): the slowest line's
    upstream days plus that option's own delay.
    """
    # Delivery modes are driven by the admin's configured last-leg routes, not a
    # fixed enum: any mode whose route serves this destination appears.
    offers = await resolve_last_leg_options(
        session, destination_chain=destination_chain
    )
    declaration_fee_total = sum(
        (fee.amount for fee in await customs_declaration_fees(session, products)),
        Decimal("0.00"),
    )

    # Services only: nothing ships, every mode is free (as at the checkout).
    ships_nothing = bool(products) and all(is_service_product(p) for p in products)
    upstream = (
        await order_upstream_days(session, estimate_lines)
        if estimate_lines and not ships_nothing
        else None
    )
    options: list[LastLegOption] = []
    for offer in offers:
        route = offer.route
        summary = calculate_shipping_for_routes(
            routes=[] if ships_nothing else [route],
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
        )
        options.append(
            LastLegOption(
                delivery_type=offer.delivery_type,
                label=route.customer_label,
                amount=summary.total_fee,
                currency=currency,
                eta_days=route.eta_days,
                order_eta_days=with_last_leg(upstream, route.eta_days),
                route_name=route.name,
                pickup_place=_pickup_place_info(route),
            )
        )

    return LastLegOptionsResponse(
        currency=currency,
        options=options,
        customs_declaration_fee=quantize_amount(declaration_fee_total, currency),
    )
