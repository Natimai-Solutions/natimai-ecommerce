import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from time import perf_counter
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import SQLModel, and_, col, or_, select

from app.api.deps import CurrentUser, SessionDep, module_required
from app.core import runtime_settings
from app.core.captcha import require_captcha
from app.core.config import reference_currency, settings
from app.core.errors import AppError, PriceUnavailableError
from app.core.i18n import request_locale
from app.core.observability import log_structured_event, observe_checkout_result
from app.core.operator_messages import operator_locale, operator_text
from app.core.rate_limit import (
    hit_rate_limit,
    rate_limited,
    release_rate_limit_hit,
    shared_redis,
)
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.crud.quote_request import crud_quote_request
from app.features.cart.models.cart import (
    MAX_LINE_QUANTITY,
    Cart,
    CartDetailPublic,
    CartItem,
    CartItemAddRequest,
    CartItemDetail,
    CartItemQuantityUpdateRequest,
    CartPriceChange,
    CartReplaceRequest,
    CheckoutPackDiscount,
    CheckoutQuoteResponse,
    CheckoutRequest,
    CheckoutResponse,
    CheckoutShippingPreference,
    LastLegOption,
    LastLegOptionsResponse,
    PickupPlaceInfo,
)
from app.features.cart.models.quote_request import (
    GuestQuoteRequestResponse,
    GuestQuoteRequestSubmit,
    QuoteRequest,
    QuoteRequestCreate,
    QuoteRequestResponse,
    QuoteRequestStatus,
    QuoteRequestSubmit,
)
from app.features.cart.services.quote import (
    address_is_proven,
    check_convertible,
    owns_quote,
    quote_currency,
    quote_pdf_response,
    quoted_levels,
    quoted_prices,
)
from app.features.departure.crud import crud_grouped_departure
from app.features.discount.services.checkout_discount import (
    AppliedDiscount,
    DiscountRefused,
    consume_coupon,
    resolve_coupon,
)
from app.features.integrations.services.checkout_availability import (
    refresh_supplier_availability,
    settle_live_supplier_quantities,
)
from app.features.inventory.crud import crud_inventory, crud_stock_movement
from app.features.inventory.models.stock_movement import (
    InventoryStockMovementCreate,
    MovementStatus,
    MovementType,
    ReferenceType,
)
from app.features.inventory.services.availability import supplier_available_quantity
from app.features.inventory.services.stock_release import lock_stock_rows
from app.features.messaging.links import conversation_about, open_for_quote
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.order.crud.order_crud import crud_order
from app.features.order.crud.order_line_crud import crud_order_line
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order import Order, OrderCreate
from app.features.order.models.order_line import OrderLine, OrderLineCreate
from app.features.order.models.order_status import OrderStatus, OrderStatusCreate
from app.features.order.services.customer_actions import (
    order_line_levels,
    order_lines_to_reorder,
)
from app.features.order.services.customer_kind import customer_kind_for
from app.features.order.services.fulfillment import (
    FulfillmentAllocation,
    FulfillmentSegment,
    format_fulfillment_segments_note,
)
from app.features.order.services.order_number import allocate_order_number
from app.features.payment.crud.payment import crud_payment
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment import Payment, PaymentCreate
from app.features.payment.models.payment_method import PaymentMethod
from app.features.payment.models.payment_status import (
    PaymentStatus,
    PaymentStatusCreate,
)
from app.features.payment.services import store_credit
from app.features.payment.services.deposit import (
    KIND_DEPOSIT,
    KIND_FULL,
    PLAN_DEPOSIT,
    PLAN_FULL,
    DepositPolicy,
    choose_plan,
    deposit_fee,
    deposit_split,
)
from app.features.payment.services.payment_initiation import (
    PaymentInitiationResult,
    complete_api_initiation,
    initiate_payment_for_method,
)
from app.features.payment.services.status_token import payment_status_token
from app.features.place.crud import crud_place
from app.features.place.models import NODE_PLACE_TYPES, Place
from app.features.product.models.product import (
    BACKORDER_MODES,
    AvailabilityMode,
    PricingMode,
    Product,
    is_service_product,
)
from app.features.product.services.group_pricing import (
    customer_price,
    resolve_customer_group,
)
from app.features.product.services.lead_times import (
    EstimateLine,
    order_upstream_days,
    with_last_leg,
)
from app.features.product.services.pack_discounts import (
    PackDiscounts,
    cart_pack_discounts,
    combine_line_discounts,
    settle_line_discounts,
)
from app.features.product.services.pricing import (
    PricingContext,
    calculate_sale_price,
    product_applies_customs,
    resolve_default_price_group,
    resolve_effective_customs_rate_pct,
    resolve_margin_rate_pct,
    resolve_tax_rate,
)
from app.features.product.services.publication import (
    price_blockers,
    publication_blockers,
)
from app.features.product.services.sale_mode import (
    effective_rules,
    hides_price,
    is_quote,
    is_quote_only,
)
from app.features.shipping.crud import (
    crud_shipping_route,
    crud_shipping_route_tracking,
    crud_shipping_route_tracking_consolidation,
    crud_status_definition,
)
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.models.route_tracking import (
    ShippingRouteTrackingConsolidationCreate,
    ShippingRouteTrackingCreate,
)
from app.features.shipping.models.status import StatusDefinition, StatusDefinitionCreate
from app.features.shipping.services import (
    CustomsDeclarationFee,
    ShippingCostSummary,
    calculate_shipping_for_routes,
    serialize_shipping_cost_summary,
)
from app.features.shipping.services.import_routes import (
    import_route_for_level,
    import_routes,
)
from app.features.shipping.services.last_leg import resolve_last_leg_options
from app.features.shipping.services.origin import (
    get_main_warehouse,
    load_origin_context,
)
from app.features.system.modules import module_enabled
from app.features.user.crud.address import crud_address
from app.features.user.models.address import Address, AddressCreate
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry
from app.utils.money import quantize_amount

EVENT_ORDER_CREATED = "order.created"

_PENDING_ORDER_STATUS = "Pending"
_PENDING_PAYMENT_STATUS = "Pending"

logger = logging.getLogger(__name__)


_FULFILLMENT_SEGMENT_PRIORITY: dict[FulfillmentSegment, int] = {
    FulfillmentSegment.LOCAL: 1,
    FulfillmentSegment.SUPPLIER_DIRECT: 2,
    FulfillmentSegment.VIA_MAIN_WAREHOUSE: 2,
}


def _supplier_segment_for_origin(origin: Place | None) -> FulfillmentSegment:
    """How goods bought from this supplier reach the customer.

    Read from the supplier's place, never from the address text: a place
    flagged ``dropship_enabled`` ships straight to the customer; every other
    supplier's goods regroup at the main warehouse first.
    """
    if origin is not None and origin.dropship_enabled is True:
        return FulfillmentSegment.SUPPLIER_DIRECT
    return FulfillmentSegment.VIA_MAIN_WAREHOUSE


def _plan_checkout_fulfillment_segments(
    *,
    product: Product,
    quantity: int,
    local_available: Decimal,
    supplier_available: Decimal,
    supplier_segment: FulfillmentSegment = FulfillmentSegment.VIA_MAIN_WAREHOUSE,
    local_place_id: uuid.UUID | None = None,
    supplier_place_id: uuid.UUID | None = None,
    backorder: bool = False,
) -> list[FulfillmentAllocation]:
    """Split a line between local stock and the supplier (``supplier_segment``).

    ``backorder`` (pre-order modes): the supplier segment takes whatever the
    local stock does not cover, even beyond the supplier's known quantity.
    """
    requested_quantity = Decimal(quantity)
    total_available = local_available + supplier_available

    if total_available < requested_quantity and not backorder:
        raise AppError(
            code="cart.stock.insufficient",
            status_code=409,
            # Named and counted: the customer read « Insufficient stock for
            # product <uuid>: requested=… » and could not tell which line.
            message=(
                "“{product_name}”: only {available} left. Adjust the quantity to continue."
            ),
            details={
                "product_id": str(product.id),
                "product_name": getattr(product, "name", None),
                "available": str(total_available),
                "requested": str(requested_quantity),
                "local_available": str(local_available),
                "supplier_available": str(supplier_available),
            },
        )

    local_to_reserve = min(local_available, requested_quantity)
    supplier_to_reserve = requested_quantity - local_to_reserve

    segments: list[FulfillmentAllocation] = []
    if local_to_reserve > 0:
        segments.append(
            FulfillmentAllocation(
                segment=FulfillmentSegment.LOCAL,
                quantity=local_to_reserve,
                origin_place_id=local_place_id,
            )
        )

    if supplier_to_reserve > 0:
        segments.append(
            FulfillmentAllocation(
                segment=supplier_segment,
                quantity=supplier_to_reserve,
                origin_place_id=supplier_place_id,
            )
        )

    return segments


_format_fulfillment_segments_note = format_fulfillment_segments_note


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
    session: SessionDep,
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


async def _customs_declaration_fees(
    session: SessionDep,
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
    session: SessionDep, destination_chain: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Ids of the last-leg routes the checkout may bill for this destination:
    the ones the storefront offers (``resolve_last_leg_options``), every
    pickup point included."""
    options = await resolve_last_leg_options(
        session, destination_chain=destination_chain
    )
    return {option.route.id for option in options}


async def _delivery_modes_offered(
    session: SessionDep, *, user_id: uuid.UUID, address_id: uuid.UUID | None
) -> bool:
    """Whether the storefront offers a delivery mode for this address."""
    address = await _load_user_address(session, user_id=user_id, address_id=address_id)
    chain = await _destination_chain_for_address(session, address=address)
    return bool(await _last_legs_serving(session, chain))


async def _resolve_selected_checkout_routes(
    session: SessionDep,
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


async def _select_checkout_routes_by_preference(
    session: SessionDep,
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


def _compute_checkout_declared_value_and_weight(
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


def address_text(address: Any) -> str:
    """The postal part of a saved address, as the order keeps it."""
    parts = [
        getattr(address, "company", None),
        getattr(address, "street", None),
        " ".join(
            p
            for p in (
                getattr(address, "postal_code", None),
                getattr(address, "city", None),
            )
            if p
        ),
        getattr(address, "state", None),
        getattr(address, "country", None),
    ]
    return ", ".join(str(p).strip() for p in parts if p and str(p).strip())


async def _order_address_snapshot(
    session: SessionDep,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
    typed: str | None,
) -> tuple[str | None, str | None, str | None]:
    """``(address, recipient, phone)`` frozen on the order.

    Built here from the customer's saved address: the storefront used to
    compose the text (recipient and phone included, capped at 500 characters)
    and the invoice took it, as is, for the buyer's address (review of
    17/11/2026). The typed text stays for a caller without a saved address.
    """
    if address_id is not None:
        address = await session.get(Address, address_id)
        if address is not None and address.user_id == user_id:
            return (
                address_text(address)[:500] or None,
                address.recipient_name or None,
                address.phone or None,
            )
    return (typed, None, None)


async def _billing_snapshot(
    session: SessionDep, *, user_id: uuid.UUID, address_id: uuid.UUID | None
) -> tuple[str | None, str | None, str | None]:
    """``(name, address, tax_id)`` billed when the customer chose a billing
    address of their own; all None otherwise (the invoice then bills the
    account at the shipping address)."""
    if address_id is None:
        return (None, None, None)
    address = await session.get(Address, address_id)
    if address is None or address.user_id != user_id:
        raise AppError(
            code="checkout.billing_address.not_found",
            status_code=400,
            message="Billing address not found.",
            details={"billing_address_id": str(address_id)},
        )
    postal = ", ".join(
        str(p).strip()
        for p in (
            address.street,
            " ".join(p for p in (address.postal_code, address.city) if p),
            address.state,
            address.country,
        )
        if p and str(p).strip()
    )
    return (
        address.company or address.recipient_name or None,
        postal[:500] or None,
        address.tax_id or None,
    )


async def _resolve_tracking_address_for_checkout(
    session: SessionDep,
    *,
    current_user: User,
    shipping_address: str | None,
    shipping_address_id: uuid.UUID | None = None,
) -> Address:
    """Execute resolve tracking address for checkout.

    When ``shipping_address_id`` points to one of the customer's own addresses,
    that record is linked directly — no text rematching, no duplicate creation.
    Otherwise falls back to matching ``shipping_address`` text, then to creating
    a snapshot address (guest/manual entry).
    """
    existing_shipping_addresses = await crud_address.get_by_user_and_type(
        session=session,
        user_id=current_user.id,
        address_type="shipping",
    )

    if shipping_address_id is not None:
        for address in existing_shipping_addresses:
            if address.id == shipping_address_id:
                return address

    if shipping_address:
        normalized_shipping_address = shipping_address.strip().lower()
        for address in existing_shipping_addresses:
            candidate = (
                ", ".join(
                    [
                        address.street,
                        address.city,
                        address.country,
                    ]
                )
                .strip()
                .lower()
            )
            if candidate == normalized_shipping_address:
                return address

    if existing_shipping_addresses and not shipping_address:
        return existing_shipping_addresses[0]

    if shipping_address:
        chunks = [
            chunk.strip() for chunk in shipping_address.split(",") if chunk.strip()
        ]
    else:
        chunks = []

    street = chunks[0] if chunks else "Checkout shipping address"
    city = chunks[1] if len(chunks) > 1 else "Unknown"
    country = chunks[-1] if chunks else settings.SHOP_COUNTRY_CODE

    return await crud_address.create_draft(
        session=session,
        data=AddressCreate(
            user_id=current_user.id,
            street=street,
            city=city,
            state=None,
            postal_code="00000",
            country=country,
            type="shipping",
        ),
        user=current_user,
    )


async def _get_or_create_tracking_status(
    session: SessionDep,
    *,
    entity: str,
    code: str,
    name: str,
) -> StatusDefinition:
    """Get or create tracking status."""
    status_record = await crud_status_definition.get_by_code(
        session=session,
        entity=entity,
        code=code,
    )
    if status_record is not None:
        return status_record

    return await crud_status_definition.create_draft(
        session=session,
        data=StatusDefinitionCreate(
            entity=entity,
            code=code,
            name=name,
            description=f"Auto-created status for {entity}",
            sequence_order=0,
            is_terminal=False,
            is_error=False,
            ui_color=None,
            ui_icon=None,
        ),
        user=None,
    )


async def _get_main_warehouse_place_id(session: SessionDep) -> uuid.UUID | None:
    """The main warehouse flagged in the database (``Place.is_main_warehouse``),
    with the historical fallbacks — see shipping/services/origin.py."""
    warehouse = await get_main_warehouse(session)
    return warehouse.id if warehouse is not None else None


async def _destination_chain_for_address(
    session: SessionDep,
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


async def _load_user_address(
    session: SessionDep,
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


async def _resolve_last_leg_route(
    session: SessionDep,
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


async def _resolve_tracking_path_for_segment(
    session: SessionDep,
    *,
    segment: FulfillmentSegment,
    origin_place_id: uuid.UUID | None = None,
) -> list[ShippingRoute]:
    """Upstream legs (in order) bringing a segment's goods to the main warehouse.

    When the allocation's origin place is known (e.g. a supplier's warehouse),
    the legs are the optimal path from that origin to the main warehouse — every
    hop, so a supplier → hub → warehouse journey is tracked hop by hop. Falls
    back to the generic single-route heuristic when no origin / no path is
    found. Empty when nothing can be resolved.
    """
    if origin_place_id is not None:
        main_warehouse_id = await _get_main_warehouse_place_id(session)
        if main_warehouse_id is not None and main_warehouse_id != origin_place_id:
            path = await crud_shipping_route.get_optimal_route_between_places(
                session=session,
                from_place_id=origin_place_id,
                to_place_id=main_warehouse_id,
                is_to_customer=False,
            )
            if path:
                return list(path)

    fallback = await _resolve_tracking_route_for_segment(
        session=session, segment=segment, origin_place_id=None
    )
    return [fallback] if fallback is not None else []


async def _resolve_tracking_route_for_segment(
    session: SessionDep,
    *,
    segment: FulfillmentSegment,
    origin_place_id: uuid.UUID | None = None,
) -> ShippingRoute | None:
    """Execute resolve tracking route for segment.

    When the allocation's origin place is known (e.g. a supplier's warehouse),
    the first leg is the optimal route from that origin to the main warehouse.
    Falls back to the generic heuristic when no origin / no path is found.
    """
    if origin_place_id is not None:
        main_warehouse_id = await _get_main_warehouse_place_id(session)
        if main_warehouse_id is not None and main_warehouse_id != origin_place_id:
            path = await crud_shipping_route.get_optimal_route_between_places(
                session=session,
                from_place_id=origin_place_id,
                to_place_id=main_warehouse_id,
                is_to_customer=False,
            )
            if path:
                return path[0]  # first leg of the resolved journey

    if segment == FulfillmentSegment.VIA_MAIN_WAREHOUSE:
        intermediary_routes = await crud_shipping_route.get_intermediary_routes(
            session=session,
            allow_consolidation=True,
        )
        if intermediary_routes:
            return intermediary_routes[0]

    customer_routes = await crud_shipping_route.get_customer_routes(session=session)

    if segment == FulfillmentSegment.LOCAL:
        if customer_routes:
            return customer_routes[0]
    elif segment == FulfillmentSegment.SUPPLIER_DIRECT:
        for route in customer_routes:
            if not route.allow_consolidation:
                return route
        if customer_routes:
            return customer_routes[0]
    elif segment == FulfillmentSegment.VIA_MAIN_WAREHOUSE:
        for route in customer_routes:
            if route.allow_consolidation:
                return route
        if customer_routes:
            return customer_routes[0]

    fallback_statement = (
        select(ShippingRoute)
        .where(col(ShippingRoute.is_active).is_(True))
        .order_by(col(ShippingRoute.priority).asc())
        .limit(1)
    )
    fallback_result = await session.exec(fallback_statement)
    return fallback_result.first()


async def _link_fulfillment_segments_to_tracking(
    session: SessionDep,
    *,
    order_id: uuid.UUID,
    current_user: User,
    shipping_address: str | None,
    shipping_address_id: uuid.UUID | None = None,
    segment_totals: dict[tuple[FulfillmentSegment, uuid.UUID | None], Decimal],
    last_leg_route: ShippingRoute | None = None,
) -> None:
    """Create the order's journey (one tracking per leg) from its fulfillment.

    With ``last_leg_route`` (the route behind the customer's ``delivery_type``)
    the journey is: upstream legs bringing supplier goods to the main
    warehouse — none for goods already in local stock — then ONE final leg on
    that route. A one-warehouse shop therefore gets exactly one tracking, on
    the carrier the customer chose; a supplier-sourced order gets
    supplier → warehouse → customer.

    Without it (legacy API callers), each segment keeps its heuristic route.
    """
    if not segment_totals:
        return

    shipping_address_record = await _resolve_tracking_address_for_checkout(
        session=session,
        current_user=current_user,
        shipping_address=shipping_address,
        shipping_address_id=shipping_address_id,
    )

    route_tracking_status = await _get_or_create_tracking_status(
        session=session,
        entity="route_tracking",
        code="pending",
        name="Pending",
    )
    consolidation_status = await _get_or_create_tracking_status(
        session=session,
        entity="consolidation",
        code="pending",
        name="Pending",
    )

    ordered_segments = sorted(
        segment_totals.items(),
        key=lambda item: (
            _FULFILLMENT_SEGMENT_PRIORITY[item[0][0]],
            item[0][0].value,
            str(item[0][1] or ""),
        ),
    )

    async def _create_leg(
        route: ShippingRoute,
        *,
        sequence_order: int,
        consolidation_id: uuid.UUID | None = None,
    ) -> None:
        await crud_shipping_route_tracking.create_draft(
            session=session,
            data=ShippingRouteTrackingCreate(
                order_id=order_id,
                route_id=route.id,
                status_id=route_tracking_status.id,
                address_id=shipping_address_record.id,
                consolidation_id=consolidation_id,
                selected_at=datetime.now(UTC),
                sequence_order=sequence_order,
                last_status_update=None,
                tracking_ref=None,
                estimated_delivery=None,
                # `notes` is customer-facing (ShippingRouteTrackingPublic); keep
                # internal linkage out of it (sequence/route already convey it).
                notes=None,
            ),
            user=current_user,
        )

    sequence_order = 0
    needs_shared_last_leg = False
    for (segment, origin_place_id), quantity in ordered_segments:
        if last_leg_route is not None and segment == FulfillmentSegment.LOCAL:
            # Goods already sit in the warehouse: the final leg below is their
            # whole journey.
            needs_shared_last_leg = True
            continue

        if last_leg_route is not None and segment == FulfillmentSegment.SUPPLIER_DIRECT:
            # Dropshipping: one leg from the supplier straight to the customer,
            # on the supplier's own customer route when one is configured,
            # else on the delivery mode the customer chose.
            sequence_order += 1
            direct_route = await _resolve_dropship_route(
                session, origin_place_id=origin_place_id
            )
            await _create_leg(
                direct_route or last_leg_route, sequence_order=sequence_order
            )
            continue

        if last_leg_route is not None:
            needs_shared_last_leg = True
            legs = await _resolve_tracking_path_for_segment(
                session=session,
                segment=segment,
                origin_place_id=origin_place_id,
            )
            # The heuristic may fall back to a customer route; the chosen
            # last leg already covers that hop.
            legs = [leg for leg in legs if not leg.is_to_customer]
        else:
            selected_route = await _resolve_tracking_route_for_segment(
                session=session,
                segment=segment,
                origin_place_id=origin_place_id,
            )
            legs = [selected_route] if selected_route is not None else []

        if not legs:
            if last_leg_route is None:
                logger.warning(
                    "D2 skipped: no shipping route available for segment=%s "
                    "order_id=%s",
                    segment.value,
                    order_id,
                )
            continue

        for leg_index, leg in enumerate(legs):
            sequence_order += 1
            consolidation_id = None
            if leg_index == 0 and segment == FulfillmentSegment.VIA_MAIN_WAREHOUSE:
                consolidation = (
                    await crud_shipping_route_tracking_consolidation.create_draft(
                        session=session,
                        data=ShippingRouteTrackingConsolidationCreate(
                            route_id=leg.id,
                            name=f"Regroupement entrepôt {order_id}",
                            consolidation_code=(
                                f"pf-{str(order_id)[:8]}-{sequence_order}"
                            ),
                            status_id=consolidation_status.id,
                            tracking_ref=None,
                            total_orders=1,
                            notes=(
                                f"Auto-created from checkout segment={segment.value} "
                                f"quantity={quantity}"
                            ),
                        ),
                        user=current_user,
                    )
                )
                consolidation_id = consolidation.id

            await _create_leg(
                leg,
                sequence_order=sequence_order,
                consolidation_id=consolidation_id,
            )

    if last_leg_route is not None and needs_shared_last_leg:
        await _create_leg(last_leg_route, sequence_order=sequence_order + 1)


async def _resolve_dropship_route(
    session: SessionDep, *, origin_place_id: uuid.UUID | None
) -> ShippingRoute | None:
    """Customer-delivery route leaving the supplier's place (dropshipping)."""
    if origin_place_id is None:
        return None
    routes = await crud_shipping_route.get_customer_routes(
        session=session, from_place_id=origin_place_id
    )
    return routes[0] if routes else None


async def _link_selected_routes_to_tracking(
    session: SessionDep,
    *,
    order_id: uuid.UUID,
    current_user: User,
    shipping_address: str | None,
    shipping_address_id: uuid.UUID | None = None,
    selected_routes: list[ShippingRoute],
) -> None:
    """Execute link selected routes to tracking."""
    if not selected_routes:
        return

    shipping_address_record = await _resolve_tracking_address_for_checkout(
        session=session,
        current_user=current_user,
        shipping_address=shipping_address,
        shipping_address_id=shipping_address_id,
    )

    route_tracking_status = await _get_or_create_tracking_status(
        session=session,
        entity="route_tracking",
        code="pending",
        name="Pending",
    )

    for sequence_order, route in enumerate(selected_routes, start=1):
        await crud_shipping_route_tracking.create_draft(
            session=session,
            data=ShippingRouteTrackingCreate(
                order_id=order_id,
                route_id=route.id,
                status_id=route_tracking_status.id,
                address_id=shipping_address_record.id,
                consolidation_id=None,
                selected_at=datetime.now(UTC),
                sequence_order=sequence_order,
                last_status_update=None,
                tracking_ref=None,
                estimated_delivery=None,
                # Customer-facing field — no internal linkage metadata here.
                notes=None,
            ),
            user=current_user,
        )


def _snapshot_checkout_amounts(
    *,
    items: list[CartItem],
    currency: str,
    shipping_fee_amount: Decimal,
    payment_fee_amount: Decimal,
    discount_amount: Decimal = Decimal("0.00"),
    deposit_fee_amount: Decimal = Decimal("0.00"),
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Subtotal (gross lines), fees, and the total net of the promo discount.

    The deposit fee, when any, is part of the fees total and so of the total;
    the promo discount comes off the lines only, never off the fees.
    """
    subtotal_amount = sum(
        (item.unit_price * item.quantity for item in items),
        Decimal("0.00"),
    )
    subtotal_amount = quantize_amount(subtotal_amount, currency)

    shipping_fee = quantize_amount(shipping_fee_amount, currency)
    payment_fee = quantize_amount(payment_fee_amount, currency)
    total_fees_amount = quantize_amount(
        shipping_fee + payment_fee + quantize_amount(deposit_fee_amount, currency),
        currency,
    )
    discount = min(quantize_amount(discount_amount, currency), subtotal_amount)
    total_amount = quantize_amount(
        subtotal_amount - discount + total_fees_amount, currency
    )

    return (
        subtotal_amount,
        shipping_fee,
        payment_fee,
        total_fees_amount,
        total_amount,
    )


async def _revalidate_checkout_prices(
    session: SessionDep,
    *,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
) -> None:
    """Refuse to bill a stale price, and refresh the cart so the client sees why.

    ``CartItem.unit_price`` is snapshotted when the line is added, but the
    catalog moves under it: a supplier sync every two hours rewrites the cost,
    and FX or customs changes re-derive the sale price. The checkout used to
    sum those snapshots and bill them, discarding the freshly computed price it
    had just resolved for every product.

    Billing more than the displayed price is not something the customer agreed
    to; billing less quietly loses margin. So any drift, in either direction,
    stops the checkout — the cart is updated first, so the customer sees the
    new price and re-confirms.
    """
    drifted: list[dict[str, str]] = []
    for item in items:
        product = products_by_id[item.product_id]
        # base_price was recomputed by _get_active_product_or_404.
        current = quantize_amount(product.base_price, currency)
        snapshot = quantize_amount(item.unit_price, currency)
        if current == snapshot:
            continue

        drifted.append(
            {
                "product_id": str(item.product_id),
                "product_name": product.name,
                "previous_unit_price": str(snapshot),
                "current_unit_price": str(current),
            }
        )
        item.unit_price = current
        session.add(item)

    if not drifted:
        return

    # Persist the refreshed prices before bailing out: the client re-reads the
    # cart on this error, and must be shown the price it is being asked to
    # accept, not the stale one it just tried to pay.
    await session.commit()

    raise AppError(
        code="cart.price.changed",
        status_code=409,
        message=(
            "The price of some items changed since they were added to the cart. Check the new total before confirming."
        ),
        details={"currency": currency, "items": drifted},
    )


async def _resolve_payment_fee(
    session: SessionDep,
    *,
    payment_method_id: uuid.UUID | None,
    currency: str,
) -> Decimal:
    """Read the payment fee from the chosen method, never from the client.

    The storefront used to send ``payment_fee_amount`` and the backend took it
    at face value, so the amount charged for the payment method was decided by
    the caller. The fee is a property of the method — it is read here.
    """
    if payment_method_id is None:
        return Decimal("0.00")

    method = await session.get(PaymentMethod, payment_method_id)
    if method is None:
        # Not our error to raise: initiate_payment_for_method reports the
        # unknown/ineligible method with its own contract.
        return Decimal("0.00")
    return quantize_amount(method.fee, currency)


async def _unit_cost_snapshot(
    session: SessionDep, product: Product | None, service_level: str | None = None
) -> Decimal | None:
    """Cost price excl. tax of one unit at order time (margin of the line),
    freight of the line's import mode included."""
    if product is None:
        return None
    try:
        context = await PricingContext.for_session(session)
        return context.unit_cost(
            product,
            import_route=await import_route_for_level(session, service_level),
        )
    except Exception as exc:  # noqa: BLE001 - a missing figure never blocks an order
        logger.warning("Unit cost not snapshotted for product %s: %s", product.id, exc)
        return None


async def _get_or_create_order_pending_status(session: SessionDep) -> OrderStatus:
    """Get or create order pending status."""
    status_record = await crud_order_status.get_by_name(
        session,
        name=_PENDING_ORDER_STATUS,
    )
    if status_record is not None:
        return status_record

    return await crud_order_status.create_draft(
        session=session,
        data=OrderStatusCreate(name=_PENDING_ORDER_STATUS),
        user=None,
    )


async def _get_or_create_payment_pending_status(
    session: SessionDep,
) -> PaymentStatus:
    """Get or create payment pending status."""
    status_record = await crud_payment_status.get_by_name(
        session,
        name=_PENDING_PAYMENT_STATUS,
    )
    if status_record is not None:
        return status_record

    return await crud_payment_status.create_draft(
        session=session,
        data=PaymentStatusCreate(
            name=_PENDING_PAYMENT_STATUS,
            description="Payment created at checkout and awaiting processing",
        ),
        user=None,
    )


async def _reserve_stock_for_checkout(
    session: SessionDep,
    *,
    order_id: uuid.UUID,
    product: Product,
    quantity: int,
    current_user: User,
) -> list[FulfillmentAllocation]:
    """Reserve local stock first, then the supplier's; return the allocations."""
    quantity_decimal = Decimal(quantity)
    inventory = await crud_inventory.get_by_product_and_place(
        session=session,
        product_id=product.id,
        place_id=None,
    )

    local_available = inventory.quantity if inventory is not None else Decimal("0.00")
    # Supplier stock counts for every product that has a supplier: the synced
    # ones (refreshed by the inventory sync) and the manual ones linked to a
    # generic supplier, whose quantity the admin maintains by hand or by file.
    # Same rule as the storefront display (inventory/services/availability).
    supplier_available = supplier_available_quantity(product)

    # Pre-order modes (« sur commande » / continu): the line is accepted beyond
    # the known stock and nothing is reserved at the supplier — the goods are
    # bought when the grouped departure closes. ``on_demand`` still needs the
    # supplier to show stock at the last refresh (spec: orderable while > 0).
    mode = AvailabilityMode(
        getattr(product, "availability_mode", None) or AvailabilityMode.STOCK
    ).value
    backorder = mode in BACKORDER_MODES
    if mode == AvailabilityMode.ON_DEMAND and supplier_available <= 0:
        raise AppError(
            code="cart.stock.unavailable",
            status_code=409,
            message=(
                "“{product_name}” is no longer available from the supplier: remove it from the cart to continue."
            ),
            details={
                "product_id": str(product.id),
                "product_name": getattr(product, "name", None),
                "availability_mode": mode,
            },
        )

    supplier_place_id = getattr(product, "supplier_place_id", None)
    supplier_place = (
        await session.get(Place, supplier_place_id)
        if supplier_place_id is not None
        else None
    )

    segments = _plan_checkout_fulfillment_segments(
        product=product,
        quantity=quantity,
        local_available=local_available,
        supplier_available=supplier_available,
        supplier_segment=_supplier_segment_for_origin(supplier_place),
        local_place_id=inventory.place_id if inventory is not None else None,
        supplier_place_id=supplier_place_id,
        backorder=backorder,
    )

    for segment in segments:
        if segment.segment == FulfillmentSegment.LOCAL:
            if inventory is None:
                raise AppError(
                    code="cart.stock.insufficient",
                    status_code=409,
                    message=(
                        "“{product_name}”: only {available} left. Adjust the quantity to continue."
                    ),
                    details={
                        "product_id": str(product.id),
                        "product_name": product.name,
                        "available": int(local_available + supplier_available),
                        "requested": str(quantity_decimal),
                        "local_available": str(local_available),
                        "supplier_available": str(supplier_available),
                        "reason": "local_inventory_missing",
                    },
                )

            inventory.quantity -= segment.quantity
            session.add(inventory)

            await crud_stock_movement.create_draft(
                session=session,
                data=InventoryStockMovementCreate(
                    movement_type=MovementType.OUTGOING.value,
                    reference_type=ReferenceType.ORDER.value,
                    reference_id=order_id,
                    from_place_id=inventory.place_id,
                    to_place_id=None,
                    product_id=product.id,
                    quantity=segment.quantity,
                    unit_cost=product.base_price,
                    reason="Local stock reserved during checkout (segment=local)",
                    status=MovementStatus.PENDING.value,
                ),
                user=current_user,
            )
            continue

        if backorder:
            # No reservation: the supplier quantity is a snapshot the sync
            # overwrites, and a release would only inflate it.
            continue

        product.supplier_quantity -= segment.quantity
        session.add(product)

        supplier_reason = (
            f"Supplier stock reserved during checkout (segment={segment.segment.value})"
        )

        await crud_stock_movement.create_draft(
            session=session,
            data=InventoryStockMovementCreate(
                movement_type=MovementType.OUTGOING.value,
                reference_type=ReferenceType.ORDER.value,
                reference_id=order_id,
                from_place_id=None,
                to_place_id=None,
                product_id=product.id,
                quantity=segment.quantity,
                unit_cost=product.base_price,
                reason=supplier_reason,
                status=MovementStatus.PENDING.value,
            ),
            user=current_user,
        )

    return segments


router = APIRouter(prefix="/cart", tags=["cart"])


async def _deposit_policy(session: SessionDep, group: Any) -> DepositPolicy:
    """The group's deposit policy — none while the deposits module is off."""
    if not await module_enabled(session, "deposits"):
        return DepositPolicy()
    return DepositPolicy.of(group)


def _build_cart_detail(
    cart: Cart,
    items: list[CartItem],
    unavailable: Mapping[uuid.UUID, str] | None = None,
    import_priced: Mapping[uuid.UUID, bool] | None = None,
) -> CartDetailPublic:
    """Build cart detail; ``unavailable``: ``product_id → reason`` of the
    lines that cannot be ordered as they stand (see ``_cart_detail``);
    ``import_priced``: ``product_id → `` whether the price follows the
    import mode (see ``_import_priced``)."""
    item_details = [
        CartItemDetail(
            id=item.id,
            product_id=item.product_id,
            quantity=item.quantity,
            unit_price=item.unit_price,
            line_total=quantize_amount(item.unit_price * item.quantity, cart.currency),
            import_service_level=getattr(item, "import_service_level", None),
            unavailable_code=(unavailable or {}).get(item.product_id),
            import_priced=(import_priced or {}).get(item.product_id, True),
        )
        for item in items
    ]

    return CartDetailPublic(
        id=cart.id,
        user_id=cart.user_id,
        currency=cart.currency,
        total_amount=cart.total_amount,
        is_checked_out=cart.is_checked_out,
        items=item_details,
    )


#: Reason of a cart line whose article went on quote after it was added: the
#: line is kept, at no price, for a quote request; the checkout refuses it.
QUOTE_ONLY_LINE = "cart.item.quote_only"


async def _quoted_unit_prices(
    session: SessionDep, user_id: uuid.UUID | None
) -> dict[uuid.UUID, Decimal]:
    """``product_id → quoted unit price`` over the customer's quotes that can
    still be ordered (issued, in date, not converted): what « Commander » on
    a quote installs in the cart (``_install_quote_in_cart``). The newest
    quote wins for a product quoted twice. Empty for a visitor."""
    if user_id is None:
        return {}
    user = await session.get(User, user_id)
    if user is None:
        return {}
    rows = (
        await session.exec(
            select(QuoteRequest)
            .where(
                or_(*_my_quotes_conditions(user)),
                col(QuoteRequest.status) == QuoteRequestStatus.QUOTED.value,
                col(QuoteRequest.order_id).is_(None),
            )
            .order_by(col(QuoteRequest.created_at).asc())
        )
    ).all()
    out: dict[uuid.UUID, Decimal] = {}
    for quote in rows:
        try:
            check_convertible(quote, user=user)
        except AppError:
            continue
        for product_id, (_quantity, price) in quoted_prices(quote).items():
            out[product_id] = price
    return out


async def _unavailable_lines(
    session: SessionDep,
    items: Iterable[CartItem],
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> dict[uuid.UUID, str]:
    """``product_id → reason`` of the lines that cannot be ordered as they
    stand: today, an article sold on quote only (lot C of the brand and quote
    chantier). The server says it; the storefront shows it on the line.

    A line installed from one of the customer's quotes (``quoted``: at the
    quoted price) is not marked: it is ordered through that quote."""
    lines = list(items)
    products: list[Product] = []
    for item in lines:
        product = await session.get(Product, item.product_id)
        if product is not None:
            products.append(product)
    if not products:
        return {}
    from_quote = {
        item.product_id
        for item in lines
        if item.product_id in (quoted or {})
        and Decimal(item.unit_price) == (quoted or {})[item.product_id]
    }
    return {
        product_id: QUOTE_ONLY_LINE
        for product_id, rule in (await effective_rules(session, products)).items()
        if is_quote(rule) and product_id not in from_quote
    }


async def _import_priced(
    session: SessionDep, items: list[CartItem]
) -> dict[uuid.UUID, bool]:
    """``product_id → `` whether the line's price follows the import mode.

    Every line carries a mode (the default route's when none was chosen), but
    only an imported article is priced on it: the effective pricing mode is
    ``import`` (an article of a domestic supplier prices as ``domestic``, a
    service or a fixed price never imports). The storefront offers the mode
    choice only when one line at least is.
    """
    ids = {item.product_id for item in items}
    if not ids:
        return {}
    products = (
        await session.exec(select(Product).where(col(Product.id).in_(ids)))
    ).all()
    context = await PricingContext.for_session(session)
    return {
        product.id: context.effective_mode(product) is PricingMode.IMPORT
        for product in products
    }


async def _cart_detail(
    session: SessionDep, cart: Cart, items: list[CartItem]
) -> CartDetailPublic:
    """``_build_cart_detail`` with the unavailable lines marked."""
    quoted = await _quoted_unit_prices(session, cart.user_id)
    unavailable = await _unavailable_lines(session, items, quoted)
    priced = await _import_priced(session, items)
    return _build_cart_detail(cart, items, unavailable, priced)


async def _repriced_cart_detail(
    session: SessionDep, cart: Cart, items: list[CartItem], user: Any = None
) -> CartDetailPublic:
    """``_cart_detail`` of a cart just read, its lines re-priced first.

    ``CartItem.unit_price`` is the price of the day the line was added; a
    customer coming back later saw that stale price until the checkout
    refused it (``cart.price.changed``) at the last step. Reading the cart
    now prices each line again with the checkout's rule and reports what
    moved (``price_changes``), once.
    """
    changes = await _reprice_cart_lines(session, cart, items, user)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = changes
    return detail


#: ``product_id → (unit price, import mode)`` of a cart's lines before a
#: mirror rewrites them (``_mirrored_price_changes``).
LineSnapshot = dict[uuid.UUID, tuple[Decimal, str | None]]


def _line_snapshot(items: Iterable[CartItem]) -> LineSnapshot:
    """The lines' prices and modes, copied before a write changes the rows."""
    return {
        item.product_id: (Decimal(item.unit_price), item.import_service_level)
        for item in items
    }


def _mirrored_price_changes(
    detail: CartDetailPublic,
    before: LineSnapshot,
    names: Mapping[uuid.UUID, str],
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> list[CartPriceChange]:
    """The lines a mirror (``PUT``) re-priced on the same import mode.

    A mirror prices every line again; a line that was already in the server
    cart on the same mode and whose price moved is reported like a read
    reports it (``_reprice_cart_lines``). A new line, a mode the customer
    just switched, an article gone on quote (unpriced) and a line at a
    quoted price are not drift.
    """
    changes: list[CartPriceChange] = []
    for line in detail.items:
        previous = before.get(line.product_id)
        if previous is None or line.unavailable_code is not None:
            continue
        price, level = previous
        if level != line.import_service_level:
            continue
        quoted_price = (quoted or {}).get(line.product_id)
        if quoted_price is not None and quoted_price in (price, line.unit_price):
            continue
        old = quantize_amount(price, detail.currency)
        new = quantize_amount(line.unit_price, detail.currency)
        if old == new:
            continue
        changes.append(
            CartPriceChange(
                product_id=line.product_id,
                product_name=names.get(line.product_id, ""),
                previous_unit_price=old,
                current_unit_price=new,
            )
        )
    return changes


async def _reprice_cart_lines(
    session: SessionDep, cart: Cart, items: list[CartItem], user: Any = None
) -> list[CartPriceChange]:
    """Bring the lines' snapshot prices up to date; the lines that moved.

    The rule is the checkout's (``_get_active_product_or_404`` then
    ``_revalidate_checkout_prices``): the customer's price on the line's
    import mode. Lines whose price is deliberately fixed keep it: a line of
    one of the customer's issued quotes (at its quoted price), an article
    on quote (marked, unpriced), and a line no longer for sale (left as it
    stands: the cart marks or the checkout refuses it, as before).

    The prices are computed first, with no write and no lock. The drifted
    lines are then written in one short transaction that never waits on a
    lock: the cart row first, then the lines (the checkout's order), each
    taken ``SKIP LOCKED``. A cart the checkout holds (it locks the cart row,
    then calls the suppliers and re-prices the lines itself), a cart ordered
    or retired meanwhile, or a line another write holds is left as it stands
    and nothing is reported for it: the checkout stays the last check, and a
    later read catches up. Each write is also conditional on the snapshot
    read (``unit_price`` unchanged): two tabs reading at once update a line
    once, and only the one whose write landed reports it.
    """
    if not items:
        return []
    cart_id = cart.id
    currency = cart.currency
    quoted = await _quoted_unit_prices(session, cart.user_id)
    drifted: list[tuple[CartItem, Decimal, Decimal, str]] = []
    for item in items:
        stored = Decimal(item.unit_price)
        if item.product_id in quoted and stored == quoted[item.product_id]:
            continue
        try:
            product, quote_only = await _resolve_product(
                session,
                product_id=item.product_id,
                user=user,
                service_level=getattr(item, "import_service_level", None),
                allow_quote_only=True,
            )
        except (AppError, PriceUnavailableError):
            # Not priceable now (gone from sale, a missing rate): the line
            # keeps its price; the cart marks it or the checkout refuses it.
            continue
        if quote_only:
            continue
        current = quantize_amount(product.base_price, currency)
        if current == quantize_amount(stored, currency):
            continue
        drifted.append((item, stored, current, product.name))
    if not drifted:
        return []

    # The pricing above took no lock. Never wait on one here: the checkout
    # holds the cart row while it calls the suppliers, then writes these
    # lines; waiting on it (or taking the lines first) would deadlock.
    locked_cart = (
        await session.exec(
            select(Cart.id)
            .where(
                col(Cart.id) == cart_id,
                col(Cart.is_active).is_(True),
                col(Cart.is_checked_out).is_(False),
            )
            .with_for_update(skip_locked=True)
        )
    ).first()
    if locked_cart is None:
        return []
    lockable = set(
        (
            await session.exec(
                select(CartItem.id)
                .where(col(CartItem.id).in_([item.id for item, *_ in drifted]))
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    changes: list[CartPriceChange] = []
    for item, stored, current, name in drifted:
        if item.id not in lockable:
            continue
        written = (
            await session.exec(
                sa_update(CartItem)
                .where(
                    col(CartItem.id) == item.id,
                    col(CartItem.unit_price) == stored,
                    col(CartItem.is_active).is_(True),
                )
                .values(unit_price=current)
                .returning(col(CartItem.id))
            )
        ).first()
        if written is None:
            continue
        changes.append(
            CartPriceChange(
                product_id=item.product_id,
                product_name=name,
                previous_unit_price=quantize_amount(stored, currency),
                current_unit_price=current,
            )
        )
    # The total follows the lines as they stand now (another tab's write
    # included): a sum over the rows, in the same transaction.
    total = (
        await session.exec(
            select(
                func.coalesce(
                    func.sum(col(CartItem.unit_price) * col(CartItem.quantity)), 0
                )
            ).where(
                col(CartItem.cart_id) == cart_id,
                col(CartItem.is_active).is_(True),
                col(CartItem.is_admin_active).is_(True),
            )
        )
    ).one()
    await session.exec(
        sa_update(Cart)
        .where(col(Cart.id) == cart_id)
        .values(total_amount=quantize_amount(Decimal(total), currency))
    )
    await session.commit()
    # The commit expired the rows: read back what the response shows.
    await session.refresh(cart)
    for item in items:
        await session.refresh(item)
    return changes


async def _mirror_line(
    session: SessionDep,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> Product:
    """The product of a line of a mirrored cart, priced for ``user``.

    An article that went on quote after it was put in the cart is kept, at no
    price (a hidden price is never stored for the cart to read back): the line
    is marked unavailable, the checkout refuses it (``cart.item.quote_only``)
    and a quote request from the cart takes it. Refusing the whole mirror made
    it fail silently, and with it the quote request (review of 01/12/2026).

    An article on quote that one of the customer's quotes prices (``quoted``,
    from ``_quoted_unit_prices``) keeps the quoted price: the cart of an
    accepted quote survives a mirror (a quantity or an import mode changed on
    the cart page) without its lines falling to 0.
    """
    product, quote_only = await _resolve_product(
        session,
        product_id=product_id,
        user=user,
        service_level=service_level,
        allow_quote_only=True,
    )
    if quote_only:
        price = (quoted or {}).get(product_id, Decimal("0"))
        set_committed_value(product, "base_price", price)
    return product


async def _get_active_product_or_404(
    session: SessionDep,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    allow_quote_only: bool = False,
) -> Product:
    """Get active product or 404, priced for ``user`` (``product.base_price``).

    A product sold on quote only (``sale_mode = quote``, or its parent's) is
    refused (``cart.item.quote_only``) unless ``allow_quote_only``: a quote
    request, the cart rebuilt from an accepted quote and its checkout, a
    wishlist or a delivery estimate take it.

    The price is the customer's: their group's price or discount on the
    reference price (product/services/group_pricing.py). It is set without
    marking the row dirty — for a fixed-price article ``base_price`` *is* the
    stored reference price, which a later flush must never overwrite.
    """
    product, _ = await _resolve_product(
        session,
        product_id=product_id,
        user=user,
        service_level=service_level,
        allow_quote_only=allow_quote_only,
    )
    return product


async def _resolve_product(
    session: SessionDep,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    allow_quote_only: bool = False,
) -> tuple[Product, bool]:
    """``_get_active_product_or_404``, and whether the product is sold on
    quote only.

    A product on quote needs no computable price to be published (decision of
    01/12/2026): when its price cannot be computed (no weight, no customs
    rate…), ``base_price`` is left at 0 — the quote prices it.
    """
    product = await session.get(Product, product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        raise AppError(
            code="cart.product.not_found",
            status_code=404,
            message="This item is no longer for sale.",
            details={"product_id": str(product_id)},
        )

    if getattr(product, "has_variants", False) and not getattr(
        product, "variants_optional", False
    ):
        # The parent is the storefront entry; only a chosen variant is sold —
        # unless its variants are options over the base product, which is
        # then sold as is.
        raise AppError(
            code="cart.product.has_variants",
            status_code=409,
            message="Choose a variant of this item.",
            details={"product_id": str(product_id)},
        )
    quote_only = await is_quote_only(session, product)
    if quote_only and not allow_quote_only:
        raise AppError(
            code="cart.item.quote_only",
            status_code=409,
            message="This item is sold on quote: request a quote.",
            details={"product_id": str(product_id)},
        )
    # A product whose customs rate or weight is missing prices below cost
    # (see services/publication.py). Refuse the sale rather than honour a
    # price we know to be wrong — this also covers carts filled before the
    # product lost its rate. A product on quote skips the price checks.
    blockers = await publication_blockers(session, product)
    if blockers:
        raise AppError(
            code="cart.product.not_purchasable",
            status_code=409,
            message="This item is not available for sale at the moment.",
            details={"product_id": str(product_id), "blockers": blockers},
        )

    if quote_only and await price_blockers(session, product):
        set_committed_value(product, "base_price", Decimal("0"))
        return product, quote_only
    await _price_for_customer(session, product, user, service_level=service_level)
    return product, quote_only


#: Errors of the catalogue pricing that leave a requested line to the
#: admin's price (a parent with variants, a product not priced yet): a quote
#: request is a question, not a sale. The admin screen marks such a line and
#: the quote cannot be issued with it (``quote.line_not_orderable``).
QUOTE_PRICE_LATER = frozenset(
    {"cart.product.has_variants", "cart.product.not_purchasable"}
)


async def quote_request_line(
    session: SessionDep,
    *,
    product_id: uuid.UUID,
    quantity: int,
    user: Any,
    currency: str,
    service_level: str | None = None,
) -> dict[str, str | None]:
    """The snapshot line of a quote request, named and priced by the server
    for ``user`` (nothing priced comes from the browser). Raises
    ``cart.product.not_found`` for an article no longer for sale."""
    product = await session.get(Product, product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        raise AppError(
            code="cart.product.not_found",
            status_code=404,
            message="This item is no longer for sale.",
            details={"product_id": str(product_id)},
        )
    unit_price = Decimal("0.00")
    try:
        priced = await _get_active_product_or_404(
            session,
            product_id=product_id,
            user=user,
            service_level=service_level,
            allow_quote_only=True,
        )
        unit_price = quantize_amount(Decimal(str(priced.base_price or 0)), currency)
    except AppError as exc:
        if exc.code not in QUOTE_PRICE_LATER:
            raise
    line_total = quantize_amount(unit_price * quantity, currency)
    return {
        "product_id": str(product.id),
        "product_name": product.name,
        "image_url": getattr(product, "image_url", None)
        or getattr(product, "supplier_image_url", None),
        "quantity": str(quantity),
        "unit_price": str(unit_price),
        "line_total": str(line_total),
        "import_service_level": service_level,
    }


_REFERENCE_PRICES_KEY = "cart_reference_prices"


async def _line_level(session: SessionDep, service_level: str | None) -> str | None:
    """The import mode a line is really priced on: the one asked when it is
    on offer, else the default route's (None when there is no import route)."""
    route = await import_route_for_level(session, service_level)
    return route.service_level if route is not None else None


async def _levels_of(
    session: SessionDep, items: Iterable[Any]
) -> dict[uuid.UUID, str | None]:
    """``product_id → import mode`` of cart lines or of a request's entries."""
    return {
        item.product_id: await _line_level(
            session, getattr(item, "import_service_level", None)
        )
        for item in items
    }


async def _price_for_customer(
    session: SessionDep,
    product: Product,
    user: Any,
    *,
    service_level: str | None = None,
) -> Decimal:
    """Set ``product.base_price`` to what ``user`` pays, once per request.

    An import-mode product is priced freight included, on the route of the
    line's ``service_level`` — the default import route when the line has
    none. The cart used to price with no route at all, hence no freight,
    while the product page showed the freight-inclusive price: the import
    freight was billed nowhere.

    The reference price is computed on first sight and kept in the session:
    a second lookup of the same product never discounts the discounted price.
    """
    info = getattr(session, "info", None)
    cache: dict[tuple[uuid.UUID, str | None], Decimal] = (
        info.setdefault(_REFERENCE_PRICES_KEY, {}) if isinstance(info, dict) else {}
    )
    route = await import_route_for_level(session, service_level)
    key = (product.id, route.service_level if route is not None else None)
    reference = cache.get(key)
    if reference is None:
        reference = await calculate_sale_price(session, product, import_route=route)
        cache[key] = reference
    price = await customer_price(
        session, product=product, reference=reference, user=user
    )
    set_committed_value(product, "base_price", price)
    return price


class ImportModePublic(SQLModel):
    """An import mode the customer can price the cart on."""

    service_level: str
    label: str
    eta_days: int | None = None
    is_default: bool = False


@router.get("/import-modes", response_model=list[ImportModePublic])
async def list_import_modes(session: SessionDep) -> list[ImportModePublic]:
    """The import modes on offer (rapide, économique…), the default first.

    Each cart line is priced freight included on one of them; the cart lets
    the customer switch — the line then takes that mode's price.
    """
    routes = await import_routes(session)
    return [
        ImportModePublic(
            service_level=route.service_level,
            label=route.customer_label or route.service_level,
            eta_days=route.eta_days,
            is_default=index == 0,
        )
        for index, route in enumerate(routes)
        if route.service_level
    ]


@router.get("/me", response_model=CartDetailPublic)
async def get_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
) -> CartDetailPublic:
    """Get my cart, its lines priced as of now (``price_changes``: what moved)."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _repriced_cart_detail(session, cart, items, current_user)


#: The random token a visitor's browser keeps for its server cart (R8 / U9).
GuestCartToken = Annotated[
    str,
    Header(
        alias="X-Cart-Token",
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Token of the visitor's cart, generated by the storefront",
    ),
]

#: Guest writes: generous for a human, a wall for a script.
_guest_cart_limit = Depends(rate_limited("guest_cart", limit=60, window_seconds=60))


class GuestCartEmail(BaseModel):
    """The e-mail a visitor typed in a form, kept on their cart for the reminder."""

    email: EmailStr


@router.get("/guest", response_model=CartDetailPublic)
async def get_guest_cart(
    session: SessionDep, guest_token: GuestCartToken
) -> CartDetailPublic:
    """The visitor's server cart; empty (and not created) when there is none.

    Its lines are priced as of now, at the reference price (``price_changes``:
    what moved since they were put in the cart)."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if cart is None:
        return CartDetailPublic(
            id=uuid.uuid5(uuid.NAMESPACE_URL, guest_token),
            user_id=None,
            currency=settings.REFERENCE_CURRENCY,
            total_amount=Decimal("0.00"),
            is_checked_out=False,
            items=[],
        )
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _repriced_cart_detail(session, cart, items)


@router.put(
    "/guest/items", response_model=CartDetailPublic, dependencies=[_guest_cart_limit]
)
async def replace_guest_cart_items(
    session: SessionDep, guest_token: GuestCartToken, payload: CartReplaceRequest
) -> CartDetailPublic:
    """Mirror the visitor's browser cart into their server cart (R8 / U9).

    Same contract as ``PUT /cart/items`` for an account: whole content, one
    transaction, products validated and priced at the reference price, an
    article on quote kept and marked (``_mirror_line``). The server copy is
    what the abandoned-cart reminder and the merge at sign-in read; the
    browser stays the source of truth until checkout.
    """
    merged: dict[uuid.UUID, int] = {}
    for entry in payload.items:
        merged[entry.product_id] = min(
            merged.get(entry.product_id, 0) + entry.quantity, MAX_LINE_QUANTITY
        )
    cart = await crud_cart.get_or_create_guest_cart(session, guest_token=guest_token)
    cart_id = cart.id
    before = _line_snapshot(
        await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    )
    levels = await _levels_of(session, payload.items)
    entries: list[tuple[Product, int]] = []
    for product_id, quantity in merged.items():
        product = await _mirror_line(
            session, product_id=product_id, service_level=levels.get(product_id)
        )
        entries.append((product, quantity))
    # Read before the commits below expire the products.
    names = {product.id: product.name for product, _ in entries}
    await crud_cart_item.replace_cart_items(
        session=session, cart_id=cart_id, entries=entries, levels=levels
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names)
    return detail


@router.delete(
    "/guest/items", response_model=CartDetailPublic, dependencies=[_guest_cart_limit]
)
async def clear_guest_cart(
    session: SessionDep, guest_token: GuestCartToken
) -> CartDetailPublic:
    """Empty the visitor's server cart (nothing is created when there is none)."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if cart is None:
        return await get_guest_cart(session, guest_token)
    cart_id = cart.id
    await crud_cart_item.clear_cart(session=session, cart_id=cart_id)
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)
    return _build_cart_detail(cart, [])


@router.patch("/guest", status_code=204, dependencies=[_guest_cart_limit])
async def attach_guest_cart_email(
    session: SessionDep, guest_token: GuestCartToken, payload: GuestCartEmail
) -> None:
    """Keep on the visitor's cart the e-mail they typed in a form (R8 / U9).

    The storefront calls it after a stock alert or a quote request from a
    visitor: it is what lets the « panier oublié » reminder reach them.
    """
    cart = await crud_cart.get_or_create_guest_cart(session, guest_token=guest_token)
    cart.guest_email = str(payload.email).strip().lower()
    session.add(cart)
    await session.commit()


@router.post("/merge", response_model=CartDetailPublic)
async def merge_guest_cart(
    session: SessionDep, current_user: CurrentUser, guest_token: GuestCartToken
) -> CartDetailPublic:
    """Fold the visitor's cart into the account's at sign-in (R8 / U9).

    Lines of both carts are kept; a product present in both takes the larger
    quantity (never the sum: the browser mirrors the same cart as a guest and
    as a customer, summing would double it). A product no longer sellable is
    dropped silently — the sign-in must not fail on a stale line; one gone on
    quote is kept, marked (``_mirror_line``). The guest cart is then retired;
    the storefront forgets its token.
    """
    # Read once: the commits below expire every loaded instance.
    user_id = current_user.id
    account_cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=user_id
    )
    account_cart_id = account_cart.id
    account_items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=account_cart_id
    )
    wanted: dict[uuid.UUID, int] = {
        item.product_id: item.quantity for item in account_items
    }
    # The account's lines as they were: those the merge re-prices on the
    # same mode are reported like a read reports them (``price_changes``).
    before = _line_snapshot(account_items)
    names: dict[uuid.UUID, str] = {}
    quoted: Mapping[uuid.UUID, Decimal] = {}
    levels = await _levels_of(session, account_items)
    guest_cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if guest_cart is not None:
        guest_cart_id = guest_cart.id
        guest_items = await crud_cart_item.get_by_cart_id(
            session=session, cart_id=guest_cart_id
        )
        for item in guest_items:
            wanted[item.product_id] = max(wanted.get(item.product_id, 0), item.quantity)
        # The import mode just chosen on this device wins over an older one.
        levels.update(await _levels_of(session, guest_items))
        quoted = await _quoted_unit_prices(session, user_id)
        entries: list[tuple[Product, int]] = []
        for product_id, quantity in wanted.items():
            try:
                product = await _mirror_line(
                    session,
                    product_id=product_id,
                    user=current_user,
                    service_level=levels.get(product_id),
                    quoted=quoted,
                )
            except AppError:
                continue
            entries.append((product, quantity))
        # Read before the commits below expire the products.
        names = {product.id: product.name for product, _ in entries}
        await crud_cart_item.replace_cart_items(
            session=session, cart_id=account_cart_id, entries=entries, levels=levels
        )
        await crud_cart.sync_total(session=session, cart_id=account_cart_id)
        await crud_cart_item.clear_cart(session=session, cart_id=guest_cart_id)
        retired = await session.get(Cart, guest_cart_id)
        if retired is not None:
            retired.is_active = False
            session.add(retired)
            await session.commit()
        account_cart = await crud_cart.get_or_create_active_cart(
            session=session, user_id=user_id
        )
    items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=account_cart_id
    )
    detail = await _cart_detail(session, account_cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names, quoted)
    return detail


@router.post(
    "/items",
    response_model=CartDetailPublic,
    status_code=status.HTTP_201_CREATED,
)
async def add_cart_item(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CartItemAddRequest,
) -> CartDetailPublic:
    """Execute add cart item."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture before add_or_increment/sync_total commit (which expire `cart`) —
    # re-reading cart.id from an expired instance triggers a sync lazy-load
    # (MissingGreenlet) in the async session.
    cart_id = cart.id
    level = await _line_level(session, payload.import_service_level)
    product = await _get_active_product_or_404(
        session, product_id=payload.product_id, user=current_user, service_level=level
    )

    await crud_cart_item.add_or_increment(
        session=session,
        cart_id=cart_id,
        product=product,
        quantity=payload.quantity,
        import_service_level=level,
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    return await _cart_detail(session, cart, items)


class ReorderResponse(SQLModel):
    """The cart after « Re-commander », and what could not be put back."""

    cart: CartDetailPublic
    added: int = 0
    #: Articles of the order that are no longer sold (or no longer visible).
    skipped: int = 0


@router.post("/reorder/{order_id}", response_model=ReorderResponse)
async def reorder_into_cart(
    session: SessionDep,
    current_user: CurrentUser,
    order_id: uuid.UUID,
) -> ReorderResponse:
    """Put the articles of one of the customer's orders back into the cart,
    at today's price; the quantities add to what the cart already holds."""
    user_id = current_user.id
    order = await session.get(Order, order_id)
    if order is None or order.user_id != user_id:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    wanted = await order_lines_to_reorder(session, order_id=order_id)
    cart = await crud_cart.get_or_create_active_cart(session=session, user_id=user_id)
    cart_id = cart.id
    # What the cart holds now plus the order's quantities, written in one
    # transaction (same path as the sign-in merge: each add would commit and
    # expire the products priced for this customer).
    current_items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=cart_id
    )
    quantities: dict[uuid.UUID, int] = {
        item.product_id: item.quantity for item in current_items
    }
    levels = await _levels_of(session, current_items)
    # An article not already in the cart comes back on the import mode it
    # was paid on (when still on offer, else the default one); one already
    # in the cart keeps the cart's mode.
    for product_id, level in (
        await order_line_levels(session, order_id=order_id)
    ).items():
        if product_id not in levels:
            levels[product_id] = await _line_level(session, level)
    added = skipped = 0
    for product_id, quantity in wanted:
        quantities[product_id] = min(
            quantities.get(product_id, 0) + quantity, MAX_LINE_QUANTITY
        )
    entries: list[tuple[Product, int]] = []
    reordered = {product_id for product_id, _ in wanted}
    in_cart = {item.product_id for item in current_items}
    for product_id, quantity in quantities.items():
        try:
            product, quote_only = await _resolve_product(
                session,
                product_id=product_id,
                user=current_user,
                service_level=levels.get(product_id),
                allow_quote_only=True,
            )
        except AppError:
            if product_id in reordered:
                skipped += 1
            continue
        if quote_only:
            # Gone on quote: not put back; a line already in the cart stays,
            # marked, as the mirror keeps it.
            if product_id in reordered:
                skipped += 1
            if product_id not in in_cart:
                continue
            quantity = next(
                i.quantity for i in current_items if i.product_id == product_id
            )
            set_committed_value(product, "base_price", Decimal("0"))
        elif product_id in reordered:
            added += 1
        entries.append((product, quantity))
    await crud_cart_item.replace_cart_items(
        session=session, cart_id=cart_id, entries=entries, levels=levels
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    cart = await crud_cart.get_or_create_active_cart(session=session, user_id=user_id)
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    return ReorderResponse(
        cart=await _cart_detail(session, cart, items), added=added, skipped=skipped
    )


@router.patch("/items/{item_id}", response_model=CartDetailPublic)
async def update_cart_item_quantity(
    session: SessionDep,
    current_user: CurrentUser,
    item_id: uuid.UUID,
    payload: CartItemQuantityUpdateRequest,
) -> CartDetailPublic:
    """Update cart item quantity."""
    item = await crud_cart_item.get_active_item_for_user(
        session=session,
        item_id=item_id,
        user_id=current_user.id,
    )
    if item is None:
        raise AppError(
            code="cart.item.not_found",
            status_code=404,
            message="This line is no longer in your cart.",
            details={"item_id": str(item_id)},
        )

    await crud_cart_item.update_quantity(
        session=session,
        item=item,
        quantity=payload.quantity,
    )
    await crud_cart.sync_total(session=session, cart_id=item.cart_id)

    cart = await session.get(Cart, item.cart_id)
    if cart is None:
        raise AppError(
            code="cart.not_found",
            status_code=404,
            message="Cart not found.",
            details={"cart_id": str(item.cart_id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _cart_detail(session, cart, items)


@router.delete("/items/{item_id}", response_model=CartDetailPublic)
async def remove_cart_item(
    session: SessionDep,
    current_user: CurrentUser,
    item_id: uuid.UUID,
) -> CartDetailPublic:
    """Remove cart item."""
    item = await crud_cart_item.get_active_item_for_user(
        session=session,
        item_id=item_id,
        user_id=current_user.id,
    )
    if item is None:
        raise AppError(
            code="cart.item.not_found",
            status_code=404,
            message="This line is no longer in your cart.",
            details={"item_id": str(item_id)},
        )

    await crud_cart_item.deactivate_item(session=session, item=item)
    await crud_cart.sync_total(session=session, cart_id=item.cart_id)

    cart = await session.get(Cart, item.cart_id)
    if cart is None:
        raise AppError(
            code="cart.not_found",
            status_code=404,
            message="Cart not found.",
            details={"cart_id": str(item.cart_id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _cart_detail(session, cart, items)


@router.put("/items", response_model=CartDetailPublic)
async def replace_my_cart_items(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CartReplaceRequest,
) -> CartDetailPublic:
    """Install a whole cart content in one transaction.

    The storefront cart lives in the browser; mirroring it into the backend
    used to mean a DELETE followed by one POST per line. That sequence is not
    atomic: a failure in the middle left a truncated server cart, which the
    checkout then ordered as if it were complete. It was not a merge either —
    the clear destroyed whatever the account already had, so a cart built on
    one device was wiped by a checkout started on another.

    Products are resolved and validated first (existence, availability,
    sellability, current price), then written in a single transaction. An
    article gone on quote is kept and marked (``_mirror_line``): the quote
    request from the cart, which sends the cart here first, takes it.
    """
    # Merge repeats before touching anything: two lines for the same product
    # would otherwise violate the one-row-per-product invariant of the cart.
    merged: dict[uuid.UUID, int] = {}
    for entry in payload.items:
        merged[entry.product_id] = min(
            merged.get(entry.product_id, 0) + entry.quantity, MAX_LINE_QUANTITY
        )

    # The quoted prices of the customer's open quotes: a line of an accepted
    # quote keeps its price (read before the commit below expires the user).
    quoted = await _quoted_unit_prices(session, current_user.id)
    # Resolve the cart BEFORE the products: get_or_create_active_cart commits,
    # and a commit expires every loaded instance. Resolving products first
    # would leave them expired — and, worse, would discard the sale price
    # _get_active_product_or_404 just computed onto product.base_price.
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture before replace/sync_total commit (which expire `cart`) — reading
    # cart.id from an expired instance triggers a sync lazy-load (MissingGreenlet).
    cart_id = cart.id
    before = _line_snapshot(
        await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    )

    levels = await _levels_of(session, payload.items)
    entries: list[tuple[Product, int]] = []
    for product_id, quantity in merged.items():
        product = await _mirror_line(
            session,
            product_id=product_id,
            user=current_user,
            service_level=levels.get(product_id),
            quoted=quoted,
        )
        entries.append((product, quantity))
    # Read before the commits below expire the products.
    names = {product.id: product.name for product, _ in entries}

    await crud_cart_item.replace_cart_items(
        session=session,
        cart_id=cart_id,
        entries=entries,
        levels=levels,
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names, quoted)
    return detail


@router.delete("/items", response_model=CartDetailPublic)
async def clear_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
) -> CartDetailPublic:
    """Execute clear my cart."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture the id before clear_cart/sync_total commit (which expire `cart`);
    # re-reading cart.id from an expired instance triggers a sync lazy-load
    # (MissingGreenlet) in the async session.
    cart_id = cart.id

    await crud_cart_item.clear_cart(session=session, cart_id=cart_id)
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    return _build_cart_detail(cart, [])


def _snapshot_text_value(
    item: dict[str, str | None],
    key: str,
    *,
    fallback: str = "n/a",
) -> str:
    """Get snapshot value normalized for text rendering."""
    value = item.get(key)
    if value is None:
        return fallback

    normalized = str(value).strip()
    if not normalized:
        return fallback
    return normalized


def _quote_items(
    item_snapshots: list[dict[str, str | None]],
) -> list[dict[str, str]]:
    """Normalise cart snapshots into template-friendly item rows."""
    return [
        {
            "product_name": _snapshot_text_value(
                item, "product_name", fallback="Produit"
            ),
            "quantity": _snapshot_text_value(item, "quantity", fallback="0"),
            "unit_price": _snapshot_text_value(item, "unit_price", fallback="0.00"),
            "line_total": _snapshot_text_value(item, "line_total", fallback="0.00"),
            "image_url": _snapshot_text_value(item, "image_url", fallback=""),
        }
        for item in item_snapshots
    ]


def _render_quote_email(
    *,
    subtitle: str,
    contact: str,
    summary: list[tuple[str, str]],
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
) -> tuple[str, str, str]:
    """Render a quote-request support email via the shared email layout."""
    email = render_email(
        "quote_request",
        # Read by the shop's team: the operator's language.
        lang=operator_locale(),
        subtitle=subtitle,
        contact=contact,
        item_count=len(item_snapshots),
        summary=[{"label": label, "value": value} for label, value in summary],
        items=_quote_items(item_snapshots),
        currency=currency.strip().upper() or settings.REFERENCE_CURRENCY,
        subtotal=str(subtotal_amount),
        shop_name=runtime_settings.peek("shop_name"),
    )
    return email.subject, email.text, email.html


def _format_quote_support_email(
    *,
    current_user: User,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for support quote request emails."""
    return _render_quote_email(
        subtitle=operator_text("quote.subtitle_account"),
        contact=str(current_user.email),
        summary=[
            (operator_text("quote.user"), str(current_user.id)),
            (operator_text("quote.email"), str(current_user.email)),
            (operator_text("quote.name"), current_user.full_name or "n/a"),
            (operator_text("quote.phone"), current_user.phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


def _format_guest_quote_support_email(
    *,
    customer_email: str,
    customer_name: str | None,
    customer_phone: str | None,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for guest quote request emails."""
    return _render_quote_email(
        subtitle=operator_text("quote.subtitle_public"),
        contact=customer_email,
        summary=[
            (operator_text("quote.email"), customer_email),
            (operator_text("quote.name"), customer_name or "n/a"),
            (operator_text("quote.phone"), customer_phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


async def _send_quote_support_email(
    *,
    session: SessionDep,
    recipient: str,
    subject: str,
    text: str,
    html: str | None,
    metadata: dict[str, Any],
) -> bool:
    """Send the quote request to the shop, journaled."""
    result = await send_email(
        session,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html,
        event_type=str(metadata.get("event_type") or "quote.requested"),
        metadata=metadata,
    )
    return result.delivered


@router.post(
    "/quote-request",
    dependencies=[
        Depends(module_required("quotes")),
        # R8 / U5: a quote is an e-mail to the shop; 10 per address and 10 min.
        Depends(rate_limited("quote_request", limit=10, window_seconds=600)),
    ],
    response_model=QuoteRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_quote_request(
    session: SessionDep,
    current_user: CurrentUser,
    payload: QuoteRequestSubmit,
) -> QuoteRequestResponse:
    """Create a quote request from the active cart and notify support."""
    support_email = str(
        await runtime_settings.get("email_support", session) or ""
    ).strip()
    if not support_email:
        raise AppError(
            code="cart.quote.unavailable",
            status_code=503,
            message="Quote requests are unavailable at the moment.",
            details={"setting": "EMAIL_SUPPORT"},
        )

    cart = await crud_cart.get_active_cart_by_user(
        session=session,
        user_id=current_user.id,
    )
    if cart is None:
        raise AppError(
            code="cart.active.not_found",
            status_code=400,
            message="Your cart is empty.",
            details={"user_id": str(current_user.id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    if not items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"cart_id": str(cart.id)},
        )

    item_snapshots: list[dict[str, str | None]] = []
    subtotal_amount = Decimal("0.00")
    for item in items:
        product, quote_only = await _resolve_product(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            allow_quote_only=True,
        )
        # A line on quote is kept in the cart at no price: the request takes
        # the price the server computes for the customer (0 when it cannot
        # be computed), as a request made from a page does.
        unit_price = (
            quantize_amount(Decimal(str(product.base_price or 0)), cart.currency)
            if quote_only
            else item.unit_price
        )
        line_total = quantize_amount(unit_price * item.quantity, cart.currency)
        subtotal_amount += line_total
        item_snapshots.append(
            {
                "product_id": str(item.product_id),
                "product_name": product.name,
                "image_url": getattr(product, "image_url", None)
                or getattr(product, "supplier_image_url", None),
                "quantity": str(item.quantity),
                "unit_price": str(unit_price),
                "line_total": str(line_total),
                "import_service_level": getattr(item, "import_service_level", None),
            }
        )

    subject, email_body, email_html = _format_quote_support_email(
        current_user=current_user,
        currency=cart.currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
        shipping_address=payload.shipping_address,
        notes=payload.notes,
    )

    quote_request = await crud_quote_request.create_draft(
        session=session,
        data=QuoteRequestCreate(
            user_id=current_user.id,
            cart_id=cart.id,
            email=str(current_user.email),
            phone=current_user.phone,
            full_name=current_user.full_name,
            shipping_address=payload.shipping_address,
            notes=payload.notes,
            status=QuoteRequestStatus.REQUESTED,
            items_snapshot={
                "currency": cart.currency,
                "subtotal_amount": str(subtotal_amount),
                "items": item_snapshots,
            },
        ),
        user=current_user,
    )
    # The customer gets a conversation where the answer will come (MSG5).
    await open_for_quote(session, quote_request, customer=current_user)

    email_delivered = await _send_quote_support_email(
        session=session,
        recipient=support_email,
        subject=subject,
        text=email_body,
        html=email_html,
        metadata={
            "event_type": "quote.requested",
            "quote_request_id": str(quote_request.id),
            "user_id": str(current_user.id),
        },
    )

    if not email_delivered:
        quote_request.status = QuoteRequestStatus.EMAIL_FAILED
        session.add(quote_request)

    await session.commit()
    await session.refresh(quote_request)

    return QuoteRequestResponse(
        quote_request_id=quote_request.id,
        email_delivered=email_delivered,
        message=(
            "Quote request created and support notified"
            if email_delivered
            else "Quote request created but support email failed"
        ),
    )


# --- Issued quotes, customer side: list, PDF, order at the quoted prices ----


class MyQuoteItem(BaseModel):
    """An issued (or pending) quote as the customer sees it."""

    id: uuid.UUID
    quote_number: str | None
    status: str
    created_at: datetime | None
    quoted_at: datetime | None
    valid_until: date | None
    currency: str | None
    total_amount: str | None
    order_id: uuid.UUID | None
    #: Issued, in date, not converted, made of catalogue products.
    can_order: bool
    #: The sales conversation about this request (messaging), if any.
    conversation_id: uuid.UUID | None = None


def _my_quote_item(quote: QuoteRequest, *, user: User) -> MyQuoteItem:
    snapshot = quote.quote_snapshot or {}
    try:
        check_convertible(quote, user=user)
        can_order = True
    except AppError:
        can_order = False
    return MyQuoteItem(
        id=quote.id,
        quote_number=quote.quote_number,
        status=quote.status,
        created_at=quote.created_at,
        quoted_at=quote.quoted_at,
        valid_until=quote.valid_until,
        currency=str(snapshot.get("currency") or quote_currency(quote)),
        total_amount=snapshot.get("total_amount"),
        order_id=quote.order_id,
        can_order=can_order,
    )


async def _my_quote_or_404(
    session: SessionDep, quote_id: uuid.UUID, current_user: User
) -> QuoteRequest:
    """A quote of the customer (by account, or by a proven address for a
    request made before signing up); a foreign one reads as missing."""
    quote = await session.get(QuoteRequest, quote_id)
    if quote is None or not owns_quote(quote, current_user):
        raise AppError(
            code="quote.not_found",
            status_code=404,
            message="Quote not found.",
            details={"quote_request_id": str(quote_id)},
        )
    return quote


async def _load_convertible_quote(
    session: SessionDep, quote_id: uuid.UUID, current_user: User
) -> QuoteRequest:
    quote = await _my_quote_or_404(session, quote_id, current_user)
    check_convertible(quote, user=current_user)
    return quote


async def _install_quote_in_cart(
    session: SessionDep,
    *,
    cart_id: uuid.UUID,
    prices: dict[uuid.UUID, tuple[int, Decimal]],
    levels: dict[uuid.UUID, str | None] | None = None,
) -> list[CartItem]:
    """Replace the cart content with the quote's lines (``quoted_prices``) at
    the quoted prices, each on the import mode it was quoted on
    (``quoted_levels``). Commits (the cart CRUD does), so the caller reads
    what it needs from the quote *before* calling."""
    line_levels = {
        product_id: await _line_level(session, level)
        for product_id, level in (levels or {}).items()
    }
    entries: list[tuple[Product, int]] = []
    for product_id, (quantity, _price) in prices.items():
        entries.append(
            # Priced by the quote below, not by the customer's group.
            (
                await _get_active_product_or_404(
                    session, product_id=product_id, allow_quote_only=True
                ),
                quantity,
            )
        )
    items = await crud_cart_item.replace_cart_items(
        session, cart_id=cart_id, entries=entries, levels=line_levels
    )
    for item in items:
        item.unit_price = prices[item.product_id][1]
        session.add(item)
    await session.commit()
    for item in items:
        await session.refresh(item)
    return items


async def _quote_lines_as_items(
    session: SessionDep, *, cart_id: uuid.UUID, quote: QuoteRequest
) -> list[CartItem]:
    """The lines ``_install_quote_in_cart`` would put in the cart, unsaved
    (never added to the session): what the checkout of the quote bills."""
    prices = quoted_prices(quote)
    levels = quoted_levels(quote)
    return [
        CartItem(
            cart_id=cart_id,
            product_id=product_id,
            quantity=quantity,
            unit_price=price,
            import_service_level=await _line_level(session, levels.get(product_id)),
        )
        for product_id, (quantity, price) in prices.items()
    ]


def _my_quotes_conditions(user: User) -> list[Any]:
    """The account's requests and, for a proven address only, the requests
    made with it before signing up — never another account's request, and
    nothing by e-mail for a guest session (anyone can open one)."""
    conditions: list[Any] = [col(QuoteRequest.user_id) == user.id]
    if address_is_proven(user):
        conditions.append(
            and_(
                col(QuoteRequest.user_id).is_(None),
                func.lower(col(QuoteRequest.email)) == str(user.email).lower(),
            )
        )
    return conditions


@router.get("/quote-requests/me", response_model=list[MyQuoteItem])
async def list_my_quotes(
    session: SessionDep, current_user: CurrentUser
) -> list[MyQuoteItem]:
    """The customer's quote requests and issued quotes, newest first."""
    rows = (
        await session.exec(
            select(QuoteRequest)
            .where(or_(*_my_quotes_conditions(current_user)))
            .order_by(col(QuoteRequest.created_at).desc())
        )
    ).all()
    items = [_my_quote_item(q, user=current_user) for q in rows]
    for item in items:
        conversation = await conversation_about(session, "quote_request", item.id)
        # Only the customer's own conversation (a visitor's stays theirs).
        if conversation is not None and conversation.customer_id == current_user.id:
            item.conversation_id = conversation.id
    return items


@router.get("/quote-requests/me/{quote_id}/pdf")
async def download_my_quote_pdf(
    quote_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> Response:
    """The PDF of one of the customer's issued quotes."""
    return await quote_pdf_response(
        await _my_quote_or_404(session, quote_id, current_user)
    )


@router.post(
    "/quote-requests/me/{quote_id}/accept",
    response_model=CartDetailPublic,
    dependencies=[Depends(module_required("quotes"))],
)
async def accept_my_quote(
    quote_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> CartDetailPublic:
    """Load the quote into the cart at the quoted prices; the checkout then
    orders it with ``quote_request_id`` (which rebuilds the cart the same way,
    so nothing typed in between can change the amounts)."""
    quote = await _load_convertible_quote(session, quote_id, current_user)
    prices = quoted_prices(quote)  # before the cart commits expire the quote
    levels = quoted_levels(quote)
    cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=current_user.id
    )
    cart_id = cart.id
    items = await _install_quote_in_cart(
        session, cart_id=cart_id, prices=prices, levels=levels
    )
    cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=current_user.id
    )
    return _build_cart_detail(
        cart, items, import_priced=await _import_priced(session, items)
    )


@router.post(
    "/guest-quote-request",
    dependencies=[
        Depends(module_required("quotes")),
        # R8 / U5: a public form — 5 requests per address and 10 minutes.
        Depends(rate_limited("guest_quote", limit=5, window_seconds=600)),
    ],
    response_model=GuestQuoteRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_guest_quote_request(
    payload: GuestQuoteRequestSubmit,
    request: Request,
    session: SessionDep,
) -> GuestQuoteRequestResponse:
    """Enregistrer puis transmettre une demande de devis d'un visiteur.

    La demande est **persistée avant l'envoi** : auparavant elle n'existait que
    sous forme d'email, et un échec d'envoi la perdait définitivement alors que
    l'endpoint répondait 201. Le back-office (A11) est désormais le filet.
    """
    await require_captcha(request, session)
    support_email = str(
        await runtime_settings.get("email_support", session) or ""
    ).strip()
    if not support_email:
        raise AppError(
            code="cart.quote.unavailable",
            status_code=503,
            message="Quote requests are unavailable at the moment.",
            details={"setting": "EMAIL_SUPPORT"},
        )

    customer_email = payload.customer_email.strip().lower()
    if not customer_email or "@" not in customer_email:
        raise AppError(
            code="cart.quote.invalid_email",
            status_code=400,
            message="Invalid e-mail address.",
            details={"field": "customer_email"},
        )

    if not payload.items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"reason": "guest_payload_items_empty"},
        )

    # Named and priced by the server, as the page requests are: the prices
    # (and the currency) the browser sends are ignored, the payload keeps its
    # shape for the storefronts already deployed.
    currency = reference_currency()
    item_snapshots: list[dict[str, str | None]] = []
    for item in payload.items:
        line: dict[str, str | None] | None = None
        if item.product_id is not None:
            try:
                line = await quote_request_line(
                    session,
                    product_id=item.product_id,
                    quantity=item.quantity,
                    user=None,
                    currency=currency,
                    service_level=item.import_service_level,
                )
            except AppError as exc:
                if exc.code != "cart.product.not_found":
                    raise
        if line is None:
            # An article gone from the catalogue (or never in it): kept by its
            # name for the team, off catalogue and unpriced.
            line = {
                "product_id": "n/a",
                "product_name": item.product_name,
                "image_url": None,
                "quantity": str(item.quantity),
                "unit_price": "0.00",
                "line_total": "0.00",
                "import_service_level": item.import_service_level,
            }
        item_snapshots.append(line)
    subtotal_amount = quantize_amount(
        sum(
            (Decimal(str(line["line_total"])) for line in item_snapshots), Decimal("0")
        ),
        currency,
    )

    subject, email_body, email_html = _format_guest_quote_support_email(
        customer_email=customer_email,
        customer_name=payload.customer_name,
        customer_phone=payload.customer_phone,
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
        shipping_address=payload.shipping_address,
        notes=payload.notes,
    )

    # Persistée d'abord, et committée : si l'envoi échoue ensuite, la demande
    # reste consultable dans le back-office avec le statut qui le dit.
    quote_request = await crud_quote_request.create_draft(
        session=session,
        data=QuoteRequestCreate(
            user_id=None,
            cart_id=None,
            email=customer_email,
            phone=payload.customer_phone,
            full_name=payload.customer_name,
            shipping_address=payload.shipping_address,
            notes=payload.notes,
            status=QuoteRequestStatus.REQUESTED,
            items_snapshot={
                "currency": currency,
                "subtotal_amount": str(subtotal_amount),
                "items": item_snapshots,
            },
        ),
        user=None,
    )
    # A visitor's conversation: answered by e-mail, nothing sent before (MSG5).
    await open_for_quote(session, quote_request, customer=None)
    # Capturé AVANT le commit : celui-ci expire l'instance, et relire un
    # attribut expiré depuis du code asynchrone lève MissingGreenlet.
    quote_request_id = quote_request.id
    await session.commit()

    email_delivered = await _send_quote_support_email(
        session=session,
        recipient=support_email,
        subject=subject,
        text=email_body,
        html=email_html,
        metadata={
            "event_type": "quote.requested.guest",
            "quote_request_id": str(quote_request_id),
            "customer_email": customer_email,
            "item_count": len(item_snapshots),
        },
    )

    if not email_delivered:
        # Rechargée plutôt que réutilisée, pour la même raison.
        failed = await session.get(QuoteRequest, quote_request_id)
        if failed is not None:
            failed.status = QuoteRequestStatus.EMAIL_FAILED
            session.add(failed)
            await session.commit()

    return GuestQuoteRequestResponse(
        email_delivered=email_delivered,
        message=(
            "Guest quote request sent to support"
            if email_delivered
            else "Guest quote request received but support email failed"
        ),
    )


@dataclass(frozen=True)
class CheckoutQuote:
    """Everything the checkout bills, computed once and shared with the quote
    endpoint so the recap the customer reads is the amount debited."""

    currency: str
    declared_value: Decimal
    total_weight_kg: Decimal
    last_leg_route: ShippingRoute | None
    selected_routes: list[ShippingRoute]
    priced_routes: list[ShippingRoute]
    declaration_fees: list[CustomsDeclarationFee]
    shipping_cost_summary: ShippingCostSummary | None
    shipping_cost_breakdown: dict[str, Any] | None
    subtotal_amount: Decimal
    shipping_fee_amount: Decimal
    payment_fee_amount: Decimal
    total_fees_amount: Decimal
    total_amount: Decimal
    #: Promo code applied (validated and priced server-side), if any.
    discount: AppliedDiscount | None = None
    #: Configurations the cart holds whole (lot D2), and what they take off.
    pack_discount: PackDiscounts | None = None

    def line_discounts(self) -> dict[uuid.UUID, Decimal]:
        """Per cart line, the promo code's or the configuration's discount,
        whichever is larger (they never stack)."""
        return combine_line_discounts(
            self.discount.line_amounts if self.discount is not None else None,
            self.pack_discount.lines if self.pack_discount is not None else None,
        )

    @property
    def discount_amount(self) -> Decimal:
        """What the promo code and the configurations take off the lines."""
        return sum(self.line_discounts().values(), Decimal("0.00"))

    @property
    def pack_discount_amount(self) -> Decimal:
        """The configurations' part of ``discount_amount`` (once settled by
        :func:`_settle_discounts`, the rest is the promo code's)."""
        return (
            self.pack_discount.amount
            if self.pack_discount is not None
            else Decimal("0.00")
        )

    def pack_snapshot(self) -> list[dict[str, Any]] | None:
        """The configurations frozen on the order (``orders.pack_discounts``)."""
        if self.pack_discount is None or not self.pack_discount.packs:
            return None
        return [applied.snapshot() for applied in self.pack_discount.packs]

    def pack_lines(self) -> list[CheckoutPackDiscount]:
        """The configurations of the quote's response, what each takes off."""
        return [
            CheckoutPackDiscount(
                pack_id=applied.pack_id,
                name=applied.name,
                slug=applied.slug,
                times=applied.times,
                discount_pct=applied.discount_pct,
                amount=applied.amount,
            )
            for applied in (self.pack_discount.packs if self.pack_discount else [])
        ]

    # Deposit terms (all zero / "full" when the customer pays everything now).
    payment_plan: str = PLAN_FULL
    deposit_policy: DepositPolicy = DepositPolicy()
    deposit_fee_amount: Decimal = Decimal("0.00")
    deposit_amount: Decimal = Decimal("0.00")
    balance_amount: Decimal = Decimal("0.00")
    # Store credit: the balance, and the share of the part due now it settles.
    store_credit_available: Decimal = Decimal("0.00")
    store_credit_applied: Decimal = Decimal("0.00")

    def deposit_terms(self) -> dict[str, Any]:
        """The ``DepositTerms`` fields of the quote / checkout responses."""
        return {
            "payment_plan": self.payment_plan,
            "deposit_available": self.deposit_policy.available,
            "deposit_required": self.deposit_policy.required,
            "deposit_pct": self.deposit_policy.pct,
            "deposit_fee_amount": self.deposit_fee_amount,
            "deposit_amount": self.deposit_amount,
            "balance_amount": self.balance_amount,
            "store_credit_available": self.store_credit_available,
            "store_credit_applied": self.store_credit_applied,
            "amount_due_now": self.amount_due_now,
        }

    @property
    def part_due_now(self) -> Decimal:
        """The part settled at checkout: the deposit, or the total."""
        return (
            self.deposit_amount
            if self.payment_plan == PLAN_DEPOSIT
            else self.total_amount
        )

    @property
    def amount_due_now(self) -> Decimal:
        """What the payment initiated at checkout must carry, credit deducted."""
        return self.part_due_now - self.store_credit_applied

    @property
    def customs_declaration_fee_total(self) -> Decimal:
        """Part of the shipping fee owed to the customs declaration."""
        if self.shipping_cost_summary is None:
            return Decimal("0.00")
        return quantize_amount(
            sum(
                (
                    fee.amount
                    for fee in self.shipping_cost_summary.customs_declaration_fees
                ),
                Decimal("0"),
            ),
            self.currency,
        )

    @property
    def free_shipping_applied(self) -> bool:
        """The franco zeroed the last leg."""
        return bool(
            self.last_leg_route is not None
            and self.shipping_cost_summary is not None
            and any(
                segment.route_id == self.last_leg_route.id
                and segment.free_shipping_applied
                for segment in self.shipping_cost_summary.breakdown
            )
        )

    @property
    def shipping_eta_days(self) -> int | None:
        """Summed ETA of the priced legs, when every leg has one."""
        return (
            self.shipping_cost_summary.eta_days
            if self.shipping_cost_summary is not None
            else None
        )


#: The promo code gives nothing once the configurations are taken into
#: account (each line it covers is won by a configuration): not applied, not
#: consumed, and the quote says so (``discount_notice_code``).
DISCOUNT_OVERRIDDEN_BY_CONFIGURATION = "overridden_by_configuration"


def _settle_discounts(
    discount: AppliedDiscount | None, packs: PackDiscounts | None
) -> tuple[AppliedDiscount | None, PackDiscounts | None, bool]:
    """Give each line to the promo code or the configuration that wins it.

    Returns the code reduced to what it really takes off (``None`` when it
    takes nothing off), the configurations reduced likewise, and whether the
    code was dropped because the configurations beat it on every line.
    """
    if discount is None or packs is None:
        return discount, packs, False
    code_lines, settled = settle_line_discounts(discount.line_amounts, packs)
    amount = sum(code_lines.values(), Decimal("0.00"))
    if amount <= Decimal("0"):
        return None, settled, True
    return replace(discount, amount=amount, line_amounts=code_lines), settled, False


async def _quote_checkout(
    session: SessionDep,
    *,
    user_id: uuid.UUID,
    currency: str,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    shipping_address_id: uuid.UUID | None,
    delivery_type: str | None,
    payment_method_id: uuid.UUID | None,
    pickup_place_id: uuid.UUID | None = None,
    shipping_route_ids: list[uuid.UUID] | None = None,
    shipping_preference: CheckoutShippingPreference | None = None,
    discount: AppliedDiscount | None = None,
    deposit_policy: DepositPolicy | None = None,
    payment_plan: str | None = None,
    fixed_shipping_fee: Decimal | None = None,
    store_credit_available: Decimal = Decimal("0.00"),
    use_store_credit: bool = False,
    pack_discount: PackDiscounts | None = None,
) -> CheckoutQuote:
    """Resolve the routes and the amounts of a checkout (no writes).

    One function for the quote (``GET /cart/me/checkout-quote``) and the
    order (``POST /cart/checkout``): the storefront recap can only differ from
    the debited amount if they diverge, so they cannot.

    Raises ``checkout.delivery_type.unavailable`` when the chosen delivery
    mode does not serve the address' destination, and
    ``checkout.deposit.unavailable`` when a deposit is asked for outside the
    customer's policy.
    """
    policy = deposit_policy or DepositPolicy()
    plan = choose_plan(policy, payment_plan)
    declared_value, total_weight_kg = _compute_checkout_declared_value_and_weight(
        items=items,
        products_by_id=products_by_id,
    )

    # The last leg (zone C) is the route behind the customer's delivery_type. It
    # must serve the shipping address' destination (île → archipel → pays) or be
    # always_available; a delivery_type that does not resolve is rejected
    # instead of silently skipping the tariff.
    checkout_address = await _load_user_address(
        session, user_id=user_id, address_id=shipping_address_id
    )
    destination_chain = await _destination_chain_for_address(
        session, address=checkout_address
    )
    last_leg_route = await _resolve_last_leg_route(
        session,
        delivery_type=delivery_type,
        destination_chain=destination_chain,
        pickup_place_id=pickup_place_id,
    )
    if delivery_type and last_leg_route is None:
        raise AppError(
            code="checkout.delivery_type.unavailable",
            status_code=400,
            message=("This delivery mode is not offered for this destination."),
            details={
                "delivery_type": delivery_type,
                "pickup_place_id": str(pickup_place_id) if pickup_place_id else None,
                "shipping_address_id": (
                    str(shipping_address_id) if shipping_address_id else None
                ),
            },
        )

    # Explicit route ids (API clients) win; otherwise a preference may pick the
    # upstream legs — but never a second last leg when delivery_type already
    # names it (that used to bill both and track the wrong carrier).
    selected_routes = await _resolve_selected_checkout_routes(
        session=session,
        shipping_route_ids=list(shipping_route_ids or []),
        destination_chain=destination_chain or [],
    )
    if not selected_routes:
        selected_routes = await _select_checkout_routes_by_preference(
            session=session,
            preference=shipping_preference,
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
            destination_chain=destination_chain or [],
            include_customer_routes=last_leg_route is None,
        )

    # Price the import/intermediate legs together with the chosen last leg.
    priced_routes = list(selected_routes)
    if last_leg_route is not None and all(
        route.id != last_leg_route.id for route in priced_routes
    ):
        priced_routes.append(last_leg_route)
    # Services only (installation, configuration…): nothing ships, so no
    # route is billed nor tracked.
    if items and all(
        is_service_product(products_by_id[item.product_id]) for item in items
    ):
        selected_routes = []
        priced_routes = []

    # Per-declaration customs charges: once per shipment, whatever the routing
    # and the number of lines (F3) — none when nothing crosses customs.
    declaration_fees = await _customs_declaration_fees(
        session, list(products_by_id.values())
    )

    shipping_cost_summary: ShippingCostSummary | None = None
    shipping_cost_breakdown: dict[str, Any] | None = None
    # Nothing to price (no route, no customs): the delivery is free. Never a
    # fee the caller sends — that would let it set its own shipping price.
    shipping_fee_input = Decimal("0.00")
    if priced_routes or declaration_fees:
        shipping_cost_summary = calculate_shipping_for_routes(
            routes=priced_routes,
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
            customs_declaration_fees=declaration_fees,
        )
        shipping_fee_input = shipping_cost_summary.total_fee
        shipping_cost_breakdown = serialize_shipping_cost_summary(shipping_cost_summary)
    # An issued quote names its own delivery fee: the routes are still
    # resolved (tracking), their tariff is not billed.
    if fixed_shipping_fee is not None:
        shipping_fee_input = fixed_shipping_fee

    # The fee belongs to the payment method, never to the caller.
    resolved_payment_fee = await _resolve_payment_fee(
        session,
        payment_method_id=payment_method_id,
        currency=currency,
    )
    discount_amount = sum(
        combine_line_discounts(
            discount.line_amounts if discount is not None else None,
            pack_discount.lines if pack_discount is not None else None,
        ).values(),
        Decimal("0.00"),
    )
    # The deposit fee is a share of what the order would cost without it
    # (promo discount included: the fee follows what is actually billed).
    deposit_fee_amount = Decimal("0.00")
    if plan == PLAN_DEPOSIT:
        base_total = _snapshot_checkout_amounts(
            items=items,
            currency=currency,
            shipping_fee_amount=shipping_fee_input,
            payment_fee_amount=resolved_payment_fee,
            discount_amount=discount_amount,
        )[4]
        deposit_fee_amount = deposit_fee(policy, base_total, currency)
    (
        subtotal_amount,
        shipping_fee_amount,
        payment_fee_amount,
        total_fees_amount,
        total_amount,
    ) = _snapshot_checkout_amounts(
        items=items,
        currency=currency,
        shipping_fee_amount=shipping_fee_input,
        payment_fee_amount=resolved_payment_fee,
        discount_amount=discount_amount,
        deposit_fee_amount=deposit_fee_amount,
    )
    deposit_amount = balance_amount = Decimal("0.00")
    if plan == PLAN_DEPOSIT:
        deposit_amount, balance_amount = deposit_split(policy, total_amount, currency)
    # The credit settles the part due now, up to what the customer has; the
    # rest of the credit stays on the account.
    part_due_now = deposit_amount if plan == PLAN_DEPOSIT else total_amount
    credit_applied = (
        min(quantize_amount(store_credit_available, currency), part_due_now)
        if use_store_credit
        else Decimal("0.00")
    )

    return CheckoutQuote(
        payment_plan=plan,
        deposit_policy=policy,
        deposit_fee_amount=deposit_fee_amount,
        deposit_amount=deposit_amount,
        balance_amount=balance_amount,
        store_credit_available=quantize_amount(store_credit_available, currency),
        store_credit_applied=credit_applied,
        currency=currency,
        declared_value=declared_value,
        total_weight_kg=total_weight_kg,
        last_leg_route=last_leg_route,
        selected_routes=selected_routes,
        priced_routes=priced_routes,
        declaration_fees=declaration_fees,
        shipping_cost_summary=shipping_cost_summary,
        shipping_cost_breakdown=shipping_cost_breakdown,
        subtotal_amount=subtotal_amount,
        shipping_fee_amount=shipping_fee_amount,
        payment_fee_amount=payment_fee_amount,
        total_fees_amount=total_fees_amount,
        total_amount=total_amount,
        discount=discount,
        pack_discount=pack_discount,
    )


async def _resolve_checkout_discount(
    session: SessionDep,
    *,
    code: str | None,
    user_id: uuid.UUID,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
    strict: bool,
) -> tuple[AppliedDiscount | None, str | None]:
    """Price the promo code for this cart.

    ``strict`` (the checkout) turns a refusal into a 400; the quote keeps the
    reason as text so the recap can say why the code was not applied.
    """
    if not code or not code.strip():
        return None, None
    if strict:
        # The checkout serialises a customer's orders with a code (audit
        # 2026-11): two checkouts at once each counted the other's use as not
        # there yet, and « one per customer » was used twice. The lock holds
        # until the order is committed, then the next one counts it.
        await session.exec(
            select(User.id).where(col(User.id) == user_id).with_for_update()
        )
    try:
        applied = await resolve_coupon(
            session,
            code=code,
            user_id=user_id,
            items=items,
            products_by_id=products_by_id,
            currency=currency,
        )
    except DiscountRefused as exc:
        if strict:
            raise AppError(
                code="checkout.discount.refused",
                status_code=400,
                message=exc.message,
                details={"discount_code": code, "reason": exc.reason, **exc.params},
            ) from exc
        return None, exc.message
    return applied, None


#: Refused promo codes a customer may try through the quote per window
#: (audit 2026-11, S7). The quote is re-requested on every checkout change,
#: so only the refusals count: a customer re-pricing a valid code is never
#: throttled, while guessing codes (each answer says unknown / expired /
#: exhausted) stops after a few attempts.
QUOTE_COUPON_FAILURES_LIMIT = 10
#: Refusals that tell an existing code from a made-up one.
QUOTE_COUPON_GUESS_REASONS: frozenset[str] = frozenset(
    {"unknown", "expired", "exhausted", "not_started"}
)
QUOTE_COUPON_FAILURES_WINDOW_SECONDS = 600
QUOTE_COUPON_THROTTLED_MESSAGE = (
    "Too many promo codes refused: try again in a few minutes."
)


async def _quote_discount_throttled(
    session: SessionDep,
    *,
    code: str | None,
    user_id: uuid.UUID,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
) -> tuple[AppliedDiscount | None, DiscountRefused | None]:
    """``_resolve_checkout_discount`` for the quote, with a limit on refusals.

    Over the limit the code is not looked up at all: the quote is priced
    without it and says why, so it no longer tells a valid code from an
    unknown one. ``POST /cart/checkout`` keeps its own per-IP limit.
    """
    if not code or not code.strip():
        return None, None
    key = f"coupon_quote:{user_id}"
    # Distinct codes are counted, not answers: the quote is re-asked at every
    # change of the checkout, and ten re-quotes of the same expired code
    # locked every code out for 10 minutes (review of 17/11/2026). A code
    # already refused tells nothing new: looked up again, not counted.
    refused_key = f"coupon_quote_refused:{user_id}"
    normalized = code.strip().upper()
    already_refused = await _code_refused_before(refused_key, normalized)
    # Counted before the lookup, given back unless the code was a guess: read
    # first and counted after, a burst of parallel quotes all passed the
    # check and tried hundreds of codes in one window.
    if not already_refused and await hit_rate_limit(
        key,
        limit=QUOTE_COUPON_FAILURES_LIMIT,
        window_seconds=QUOTE_COUPON_FAILURES_WINDOW_SECONDS,
    ):
        return None, DiscountRefused("throttled", QUOTE_COUPON_THROTTLED_MESSAGE)
    reason: str | None = None
    refusal: DiscountRefused | None = None
    try:
        applied = await resolve_coupon(
            session,
            code=code,
            user_id=user_id,
            items=items,
            products_by_id=products_by_id,
            currency=currency,
        )
    except DiscountRefused as exc:
        applied, refusal, reason = None, exc, exc.reason
    if already_refused:
        return applied, refusal
    if reason not in QUOTE_COUPON_GUESS_REASONS:
        # A valid code, or one refused for this cart (minimum not reached,
        # already used…): the customer re-quotes at every change of the cart
        # and must not be locked out of their own code.
        await release_rate_limit_hit(key)
    else:
        await _remember_refused_code(refused_key, normalized)
    return applied, refusal


async def _code_refused_before(key: str, code: str) -> bool:
    try:
        return bool(await shared_redis().sismember(key, code))  # type: ignore[misc]
    except Exception:  # noqa: BLE001 - unknown: counted, the safe side
        return False


async def _remember_refused_code(key: str, code: str) -> None:
    try:
        async with shared_redis().pipeline(transaction=True) as pipe:
            pipe.sadd(key, code)
            pipe.expire(key, QUOTE_COUPON_FAILURES_WINDOW_SECONDS)
            await pipe.execute()
    except Exception:  # noqa: BLE001 - not remembered: counted again
        logger.warning("refused promo code not remembered", exc_info=True)


@router.get("/me/checkout-quote", response_model=CheckoutQuoteResponse)
async def get_checkout_quote(
    session: SessionDep,
    current_user: CurrentUser,
    address_id: uuid.UUID | None = Query(
        default=None, description="Shipping address (must belong to the user)"
    ),
    delivery_type: str | None = Query(
        default=None, description="Chosen last-leg delivery mode"
    ),
    payment_method_id: uuid.UUID | None = Query(
        default=None, description="Chosen payment method (its fee is added)"
    ),
    pickup_place_id: Annotated[
        uuid.UUID | None,
        Query(description="Chosen pickup point, for a mode offering several"),
    ] = None,
    # Annotated so a direct call (tests, other routes) gets real defaults
    # rather than the Query markers for the parameters it omits.
    discount_code: Annotated[
        str | None, Query(max_length=50, description="Promo code to price")
    ] = None,
    payment_plan: Annotated[
        str | None, Query(description="« deposit » to quote a deposit at checkout")
    ] = None,
    quote_request_id: Annotated[
        uuid.UUID | None,
        Query(description="Issued quote being ordered (its delivery fee)"),
    ] = None,
    use_store_credit: Annotated[
        bool, Query(description="Spend the store credit on the amount due now")
    ] = False,
) -> CheckoutQuoteResponse:
    """The amounts ``POST /cart/checkout`` will bill for the current backend
    cart and these choices — same computation, so the recap is the debit.

    Read-only: nothing is reserved, revalidated or written. An empty cart
    quotes zero rather than failing, so the recap can render early.
    """
    user_id = current_user.id
    cart = await crud_cart.get_active_cart_by_user(session=session, user_id=user_id)
    currency = cart.currency if cart is not None else settings.REFERENCE_CURRENCY
    zero = quantize_amount(Decimal("0"), currency)
    policy = await _deposit_policy(
        session, await resolve_customer_group(session, current_user)
    )
    credit_available = await store_credit.balance(session, user_id)
    if cart is None:
        return CheckoutQuoteResponse(
            currency=currency,
            subtotal_amount=zero,
            shipping_fee_amount=zero,
            payment_fee_amount=zero,
            total_fees_amount=zero,
            total_amount=zero,
            delivery_type=delivery_type,
            payment_plan=choose_plan(policy, payment_plan),
            deposit_available=policy.available,
            deposit_required=policy.required,
            deposit_pct=policy.pct,
            store_credit_available=credit_available,
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    fixed_shipping_fee: Decimal | None = None
    # isinstance: called directly (tests) the FastAPI defaults are Query objects.
    if isinstance(quote_request_id, uuid.UUID):
        issued = await _load_convertible_quote(session, quote_request_id, current_user)
        fixed_shipping_fee = Decimal(
            str((issued.quote_snapshot or {}).get("shipping_fee_amount") or 0)
        )
        # The checkout rebuilds the cart from the quote: the recap prices the
        # quote's lines, not the cart's (a quantity or a mode changed on the
        # cart page since does not reach the debit, so not the recap either).
        items = await _quote_lines_as_items(session, cart_id=cart.id, quote=issued)
    products_by_id: dict[uuid.UUID, Product] = {}
    for item in items:
        products_by_id[item.product_id] = await _get_active_product_or_404(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            # The recap of an issued quote: its articles may be sold on quote.
            allow_quote_only=isinstance(quote_request_id, uuid.UUID),
        )

    applied_discount, refusal = await _quote_discount_throttled(
        session,
        code=discount_code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=currency,
    )
    # An issued quote is billed at its prices: no configuration discount.
    applied_discount, pack_discount, overridden = _settle_discounts(
        applied_discount,
        None
        if fixed_shipping_fee is not None
        else await cart_pack_discounts(session, items, cart.currency),
    )
    quote = await _quote_checkout(
        session,
        user_id=user_id,
        currency=currency,
        items=items,
        products_by_id=products_by_id,
        shipping_address_id=address_id,
        delivery_type=delivery_type,
        payment_method_id=payment_method_id,
        # isinstance: called directly (tests) the FastAPI default is a Query.
        pickup_place_id=(
            pickup_place_id if isinstance(pickup_place_id, uuid.UUID) else None
        ),
        discount=applied_discount,
        deposit_policy=policy,
        payment_plan=payment_plan,
        fixed_shipping_fee=fixed_shipping_fee,
        store_credit_available=credit_available,
        use_store_credit=use_store_credit is True,
        pack_discount=pack_discount,
    )
    return CheckoutQuoteResponse(
        **quote.deposit_terms(),
        currency=quote.currency,
        subtotal_amount=quote.subtotal_amount,
        shipping_fee_amount=quote.shipping_fee_amount,
        customs_declaration_fee=quote.customs_declaration_fee_total,
        payment_fee_amount=quote.payment_fee_amount,
        total_fees_amount=quote.total_fees_amount,
        discount_code=applied_discount.code if applied_discount else None,
        discount_amount=quote.discount_amount,
        discount_label=applied_discount.label if applied_discount else None,
        discount_error=refusal.message if refusal else None,
        pack_discount_amount=quote.pack_discount_amount,
        packs=quote.pack_lines(),
        discount_notice_code=(
            DISCOUNT_OVERRIDDEN_BY_CONFIGURATION if overridden else None
        ),
        discount_error_code=refusal.reason if refusal else None,
        discount_error_details=refusal.params if refusal else None,
        total_amount=quote.total_amount,
        delivery_type=delivery_type,
        shipping_eta_days=quote.shipping_eta_days,
        free_shipping_applied=quote.free_shipping_applied,
        shipping_cost_breakdown=quote.shipping_cost_breakdown,
    )


async def _destination_chain_for_place(
    session: SessionDep, place_id: uuid.UUID | None
) -> list[uuid.UUID]:
    """Destination chain of a zone picked by a visitor (île → ... → pays)."""
    if place_id is None:
        return []
    chain = await crud_place.get_ancestor_chain(session, place_id=place_id)
    return [place.id for place in chain]


async def _priced_last_leg_options(
    session: SessionDep,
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
            products_by_id[item.product_id] = await _get_active_product_or_404(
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

    declared_value, total_weight_kg = _compute_checkout_declared_value_and_weight(
        items=items,
        products_by_id=products_by_id,
    )
    return await _price_last_legs(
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


async def _price_last_legs(
    session: SessionDep,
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
        (fee.amount for fee in await _customs_declaration_fees(session, products)),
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


@router.get("/me/last-leg-options", response_model=LastLegOptionsResponse)
async def get_last_leg_options(
    session: SessionDep,
    current_user: CurrentUser,
    address_id: uuid.UUID | None = Query(
        default=None,
        description=(
            "Shipping address whose destination filters the delivery modes "
            "(must belong to the current user). Without it, only "
            "destination-independent modes are returned."
        ),
    ),
    place_id: uuid.UUID | None = Query(
        default=None,
        description="Destination zone (island) when no address is chosen yet",
    ),
) -> LastLegOptionsResponse:
    """Priced last-leg (zone C) delivery options for the current cart.

    Lets the storefront show each delivery mode's price before checkout. Only
    delivery modes whose route serves the destination appear — plus the
    always-available ones (in-store pickup...).
    """
    cart = await crud_cart.get_active_cart_by_user(
        session=session, user_id=current_user.id
    )
    address = await _load_user_address(
        session, user_id=current_user.id, address_id=address_id
    )
    destination_chain = (
        await _destination_chain_for_address(session, address=address)
        if address is not None
        else await _destination_chain_for_place(
            session, place_id if isinstance(place_id, uuid.UUID) else None
        )
    )
    return await _priced_last_leg_options(
        session, cart=cart, user=current_user, destination_chain=destination_chain
    )


@router.get(
    "/guest/last-leg-options",
    response_model=LastLegOptionsResponse,
    dependencies=[_guest_cart_limit],
)
async def get_guest_last_leg_options(
    session: SessionDep,
    guest_token: GuestCartToken,
    place_id: uuid.UUID | None = Query(
        default=None, description="Destination zone (island) picked by the visitor"
    ),
) -> LastLegOptionsResponse:
    """The delivery price to an island before signing in: the visitor picks
    the island, the delivery modes serving it are priced for their cart —
    « le prix final rendu, avant de commander »."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    destination_chain = await _destination_chain_for_place(
        session, place_id if isinstance(place_id, uuid.UUID) else None
    )
    return await _priced_last_leg_options(
        session, cart=cart, user=None, destination_chain=destination_chain
    )


@router.get(
    "/estimate/product/{product_id}",
    response_model=LastLegOptionsResponse,
    dependencies=[Depends(rate_limited("ship_estimate", limit=60, window_seconds=60))],
)
async def estimate_product_shipping(
    session: SessionDep,
    product_id: uuid.UUID,
    place_id: uuid.UUID | None = Query(
        default=None, description="Destination zone (island) picked by the visitor"
    ),
    quantity: int = Query(default=1, ge=1, le=99),
    service_level: str | None = Query(
        default=None,
        max_length=50,
        description=(
            "Import mode picked on the product page; the default route when "
            "empty or unknown"
        ),
    ),
) -> LastLegOptionsResponse:
    """The delivery price of one product to an island, from its page, before
    anything is in the cart: priced like the cart estimate, at the reference
    price (the checkout bills the real shipment). The delay counts the
    import mode picked on the page (``service_level``), as the cart line
    added from it will."""
    product, quote_only = await _resolve_product(
        session, product_id=product_id, allow_quote_only=True
    )
    weight = (
        Decimal(str(product.weight))
        if product.weight and not is_service_product(product)
        else Decimal("0")
    )
    if quote_only and weight <= 0 and not is_service_product(product):
        # Sold on quote with no weight (published all the same, decision of
        # 01/12/2026): an estimate would price an empty parcel. Only the
        # quote prices its delivery — no option, as for its shipping modes.
        return LastLegOptionsResponse(currency=settings.REFERENCE_CURRENCY)
    # A hidden price (on quote, « Sur devis ») must not be read back from a
    # value rate or a free-shipping threshold: the estimate then goes on the
    # weight alone (the quote prices the real delivery).
    hidden = hides_price((await effective_rules(session, [product]))[product.id])
    declared_value = (
        Decimal("0")
        if hidden or is_service_product(product)
        else product.base_price * quantity
    )
    return await _price_last_legs(
        session,
        products=[product],
        declared_value=declared_value,
        total_weight_kg=(weight * quantity) if weight > 0 else Decimal("0"),
        currency=settings.REFERENCE_CURRENCY,
        destination_chain=await _destination_chain_for_place(session, place_id),
        estimate_lines=[
            EstimateLine(
                product=product,
                quantity=quantity,
                # Called directly (tests), the default is the Query marker.
                service_level=service_level if isinstance(service_level, str) else None,
            )
        ],
    )


async def _order_for_checkout_key(
    session: SessionDep, *, user_id: uuid.UUID, key: str | None
) -> uuid.UUID | None:
    """The order a previous attempt of this submission created, if any."""
    if not key:
        return None
    found = (
        await session.exec(
            select(Order.id).where(
                col(Order.user_id) == user_id, col(Order.checkout_key) == key
            )
        )
    ).first()
    return found if isinstance(found, uuid.UUID) else None


async def _replay_checkout(
    session: SessionDep, *, user_id: uuid.UUID, order_id: uuid.UUID
) -> CheckoutResponse:
    """What a retry of an already placed order gets back: the order, no new
    one, no new payment form (the customer pays from the order page).

    The retry rebuilt the server cart from the browser before asking: that
    cart holds the articles just ordered, so it is emptied — left full, it
    came back at the next sign-in as if nothing had been ordered.
    """
    # populate_existing: after a rollback the instances in the session are
    # expired, and reading one would lazy-load (MissingGreenlet).
    order = (
        await session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if order is None:  # pragma: no cover - the key was just read
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    payment = (
        await session.exec(
            select(Payment)
            .where(col(Payment.order_id) == order_id)
            .order_by(col(Payment.created_at).desc().nulls_last())
            .execution_options(populate_existing=True)
        )
    ).first()
    item_count = (
        await session.exec(
            select(func.count())
            .select_from(OrderLine)
            .where(
                col(OrderLine.order_id) == order_id,
                col(OrderLine.is_active).is_(True),
            )
        )
    ).one()
    deposit = order.payment_plan == "deposit"
    response = CheckoutResponse(
        payment_plan=order.payment_plan or "full",
        deposit_amount=order.deposit_amount or Decimal("0.00"),
        deposit_fee_amount=order.deposit_fee_amount or Decimal("0.00"),
        balance_amount=(
            order.total_amount - (order.deposit_amount or Decimal("0.00"))
            if deposit
            else Decimal("0.00")
        ),
        amount_due_now=(order.deposit_amount if deposit else order.total_amount)
        or Decimal("0.00"),
        order_id=order.id,
        order_number=order.order_number,
        grouped_departure_id=order.grouped_departure_id,
        payment_id=payment.id if payment is not None else order.id,
        payment_status_token=(
            payment_status_token(payment.id) if payment is not None else None
        ),
        cart_id=order.id,
        subtotal_amount=order.subtotal_amount,
        discount_code=order.discount_code,
        discount_amount=order.discount_amount or Decimal("0.00"),
        shipping_fee_amount=order.shipping_fee_amount or Decimal("0.00"),
        payment_fee_amount=order.payment_fee_amount or Decimal("0.00"),
        total_fees_amount=order.total_fees_amount or Decimal("0.00"),
        total_amount=order.total_amount,
        currency=order.currency or settings.REFERENCE_CURRENCY,
        item_count=int(item_count or 0),
        shipping_cost_breakdown=order.shipping_cost_breakdown,
        provider_code=payment.provider_code if payment is not None else None,
        replayed=True,
        message="Order already placed",
    )
    cart = await crud_cart.get_active_cart_by_user(session=session, user_id=user_id)
    if cart is not None:
        cart_id = cart.id
        await crud_cart_item.replace_cart_items(
            session=session, cart_id=cart_id, entries=[]
        )
        await crud_cart.sync_total(session=session, cart_id=cart_id)
        response.cart_id = cart_id
    log_structured_event(
        logger,
        level="info",
        event="checkout_replayed",
        order_id=order_id,
        user_id=user_id,
    )
    return response


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    status_code=status.HTTP_201_CREATED,
    # R8 / U5: a checkout reserves stock and may open a payment; 10 per
    # address and minute is far above a customer, far below a script.
    dependencies=[Depends(rate_limited("checkout", limit=10, window_seconds=60))],
)
async def checkout_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CheckoutRequest,
) -> CheckoutResponse:
    """Execute checkout my cart."""
    checkout_started = perf_counter()
    # session.commit() below expires every instance bound to the session,
    # including current_user. Capture the id up-front so the post-commit logging
    # and error paths don't trigger a sync lazy-load (MissingGreenlet).
    user_id = current_user.id
    checkout_key = payload.idempotency_key
    # A retry of a submission whose order went through (a timeout, a lost
    # response): that order, not a second one (D5, review of 17/11/2026).
    placed = await _order_for_checkout_key(session, user_id=user_id, key=checkout_key)
    if placed is not None:
        return await _replay_checkout(session, user_id=user_id, order_id=placed)
    cart = await crud_cart.get_active_cart_by_user(
        session=session,
        user_id=user_id,
    )
    if cart is None:
        raise AppError(
            code="cart.active.not_found",
            status_code=400,
            message="Your cart is empty.",
            details={"user_id": str(current_user.id)},
        )

    # Ordering an issued quote: the cart is rebuilt from the quote, at the
    # quoted prices, whatever the browser or the catalogue say.
    issued_quote_id: uuid.UUID | None = None
    fixed_shipping_fee: Decimal | None = None
    if payload.quote_request_id is not None:
        issued_quote = await _load_convertible_quote(
            session, payload.quote_request_id, current_user
        )
        # Read everything now: the cart rebuild commits and expires the row.
        issued_quote_id = issued_quote.id
        fixed_shipping_fee = Decimal(
            str((issued_quote.quote_snapshot or {}).get("shipping_fee_amount") or 0)
        )
        cart_id = cart.id
        await _install_quote_in_cart(
            session,
            cart_id=cart_id,
            prices=quoted_prices(issued_quote),
            levels=quoted_levels(issued_quote),
        )
        cart = await crud_cart.get_or_create_active_cart(
            session=session, user_id=user_id
        )
        # The rebuild committed, which expired the account the authentication
        # loaded on this session: the order below reads it again.
        if isinstance(current_user, User):
            await session.refresh(current_user)

    # One checkout per cart. Two submissions at once (double click, two tabs,
    # a retry after a timeout) both read the same open cart and each created
    # an order, its reservations and a payment. The cart row is locked until
    # the order commits; the second request then finds the cart ordered.
    locked_cart = (
        await session.exec(
            select(Cart)
            .where(col(Cart.id) == cart.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if isinstance(locked_cart, Cart) and (
        locked_cart.is_checked_out or not locked_cart.is_active
    ):
        # The other request was the same submission (a double click): its
        # order is the answer.
        placed = await _order_for_checkout_key(
            session, user_id=user_id, key=checkout_key
        )
        if placed is not None:
            await session.rollback()
            return await _replay_checkout(session, user_id=user_id, order_id=placed)
        raise AppError(
            code="cart.already_checked_out",
            status_code=409,
            message="This order has just been placed.",
            details={"cart_id": str(cart.id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    if not items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"cart_id": str(cart.id)},
        )

    products_by_id: dict[uuid.UUID, Product] = {}
    for item in items:
        product = await _get_active_product_or_404(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            # Only the lines of the accepted quote are in the cart now.
            allow_quote_only=issued_quote_id is not None,
        )
        products_by_id[item.product_id] = product

    # Ask the supplier what it actually has, rather than trusting a snapshot
    # that can be two hours old. Best-effort: an unreachable supplier leaves
    # the snapshot in place instead of refusing the sale.
    live_supplier_quantities = await refresh_supplier_availability(
        session, list(products_by_id.values())
    )

    # Server-authoritative amounts: a line whose price moved since it was
    # added stops the checkout (the cart is refreshed so the client sees why).
    # A quote is the price the customer was promised: it is billed as is.
    if issued_quote_id is None:
        await _revalidate_checkout_prices(
            session,
            items=items,
            products_by_id=products_by_id,
            currency=cart.currency,
        )

    applied_discount, _ = await _resolve_checkout_discount(
        session,
        code=payload.discount_code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=cart.currency,
        strict=True,
    )
    # A code the configurations beat on every line is neither recorded nor
    # consumed; one that wins some lines is credited with those only. An
    # issued quote is billed at its prices: no configuration discount.
    applied_discount, pack_discount, _ = _settle_discounts(
        applied_discount,
        None
        if issued_quote_id is not None
        else await cart_pack_discounts(session, items, cart.currency),
    )
    # A delivery is chosen whenever one is offered: when the storefront failed
    # to load the modes, the order left with no delivery_type — no last leg
    # billed, no mode to deliver by (functional audit, November 2026). A
    # quote carries its own shipping fee; an API client names its routes.
    if (
        not payload.delivery_type
        and not payload.shipping_route_ids
        and fixed_shipping_fee is None
        and await _delivery_modes_offered(
            session, user_id=user_id, address_id=payload.shipping_address_id
        )
    ):
        raise AppError(
            code="checkout.delivery_type.required",
            status_code=400,
            message="Choose a delivery mode.",
            details={},
        )
    price_group = await resolve_customer_group(session, current_user)
    # The reference price's margin comes from the default group.
    reference_group = await resolve_default_price_group(session)
    quote = await _quote_checkout(
        session,
        user_id=user_id,
        currency=cart.currency,
        items=items,
        products_by_id=products_by_id,
        shipping_address_id=payload.shipping_address_id,
        delivery_type=payload.delivery_type,
        payment_method_id=payload.payment_method_id,
        pickup_place_id=payload.pickup_place_id,
        shipping_route_ids=payload.shipping_route_ids,
        shipping_preference=payload.shipping_preference,
        discount=applied_discount,
        pack_discount=pack_discount,
        deposit_policy=await _deposit_policy(session, price_group),
        payment_plan=payload.payment_plan,
        fixed_shipping_fee=fixed_shipping_fee,
        store_credit_available=(
            await store_credit.balance(session, user_id)
            if payload.use_store_credit
            else Decimal("0.00")
        ),
        use_store_credit=payload.use_store_credit,
    )
    selected_routes = quote.selected_routes
    priced_routes = quote.priced_routes
    last_leg_route = quote.last_leg_route
    shipping_cost_summary = quote.shipping_cost_summary
    shipping_cost_breakdown_payload = quote.shipping_cost_breakdown
    subtotal_amount = quote.subtotal_amount
    shipping_fee_amount = quote.shipping_fee_amount
    payment_fee_amount = quote.payment_fee_amount
    total_fees_amount = quote.total_fees_amount
    total_amount = quote.total_amount

    if total_amount <= 0:
        raise AppError(
            code="cart.total.invalid",
            status_code=400,
            message="The cart total is zero.",
            details={
                "cart_id": str(cart.id),
                "total_amount": str(total_amount),
                "currency": cart.currency,
            },
        )

    # Acceptation des CGV : refusée ici et pas seulement grisée dans le front,
    # sinon un appel direct à l'API commande sans jamais les accepter.
    # Lue sans cache : la version figée sur la commande est celle en vigueur.
    cgv_version = str(await runtime_settings.get("cgv_version", session, fresh=True))
    if not payload.cgv_accepted:
        raise AppError(
            code="cart.cgv.not_accepted",
            status_code=400,
            message="The terms and conditions of sale must be accepted.",
            details={"cart_id": str(cart.id), "cgv_version": cgv_version},
        )
    cgv_accepted_at = datetime.now(UTC)

    try:
        # Départ groupé ouvert le plus proche (None = boutique classique, ou
        # module « Départs groupés » éteint), du mode d'import de la commande
        # quand toutes ses lignes en portent un seul (audit fonctionnel, D1).
        # Service articles travel with no departure: an order of services
        # only is attached to none (nor, once the stock is reserved below,
        # an order served entirely from local stock).
        shipped_items = [
            item
            for item in items
            if not is_service_product(products_by_id[item.product_id])
        ]
        order_modes = {
            level
            for level in (
                getattr(item, "import_service_level", None) for item in shipped_items
            )
            if level
        }
        departure = (
            await crud_grouped_departure.get_next_open(
                session,
                service_level=order_modes.pop() if len(order_modes) == 1 else None,
            )
            if shipped_items and await module_enabled(session, "grouped_departures")
            else None
        )

        order_status = await _get_or_create_order_pending_status(session)
        address_snapshot, recipient, recipient_phone = await _order_address_snapshot(
            session,
            user_id=user_id,
            address_id=payload.shipping_address_id,
            typed=payload.shipping_address,
        )
        billing_name, billing_address, billing_tax_id = await _billing_snapshot(
            session, user_id=user_id, address_id=payload.billing_address_id
        )
        # Human-readable reference allocated up-front (server-side only — the
        # field is not part of OrderCreate, cf. Order.order_number).
        order_number = await allocate_order_number(session)
        order = await crud_order.create_draft(
            session=session,
            data=OrderCreate(
                user_id=current_user.id,
                order_status_id=order_status.id,
                total_amount=total_amount,
                subtotal_amount=subtotal_amount,
                shipping_fee_amount=shipping_fee_amount,
                payment_fee_amount=payment_fee_amount,
                total_fees_amount=total_fees_amount,
                discount_id=applied_discount.discount_id if applied_discount else None,
                discount_code=applied_discount.code if applied_discount else None,
                discount_amount=quote.discount_amount,
                pack_discount_amount=quote.pack_discount_amount,
                pack_discounts=quote.pack_snapshot(),
                currency=cart.currency,
                shipping_address=address_snapshot,
                shipping_recipient=recipient,
                shipping_phone=recipient_phone,
                billing_name=billing_name,
                billing_address=billing_address,
                billing_tax_id=billing_tax_id,
                shipping_cost_breakdown=shipping_cost_breakdown_payload,
                notes=payload.notes,
                delivery_type=payload.delivery_type,
                grouped_departure_id=departure.id if departure else None,
                cgv_accepted_at=cgv_accepted_at,
                cgv_version=cgv_version,
                locale=request_locale(),
                payment_plan=quote.payment_plan,
                deposit_amount=quote.deposit_amount,
                deposit_fee_amount=quote.deposit_fee_amount,
            ),
            user=current_user,
        )
        order.order_number = order_number
        order.checkout_key = checkout_key
        order.customer_kind = (
            await customer_kind_for(
                session, user_id=current_user.id, billing_tax_id=billing_tax_id
            )
        ).value
        session.add(order)
        if checkout_key:
            # Written now: an attempt of the same submission still running
            # holds the key, so this waits for it and, once it has committed,
            # fails here — before any stock or payment is touched.
            try:
                await session.flush()
            except IntegrityError:
                await session.rollback()
                placed = await _order_for_checkout_key(
                    session, user_id=user_id, key=checkout_key
                )
                if placed is None:
                    raise
                return await _replay_checkout(session, user_id=user_id, order_id=placed)

        # Take the use now, inside the transaction: a refusal (the last use
        # just went to someone else) rolls the whole order back.
        if applied_discount is not None:
            try:
                await consume_coupon(session, discount_id=applied_discount.discount_id)
            except DiscountRefused as exc:
                raise AppError(
                    code="checkout.discount.refused",
                    status_code=409,
                    message=exc.message,
                    details={
                        "discount_code": applied_discount.code,
                        "reason": exc.reason,
                        **exc.params,
                    },
                ) from exc
        line_discounts = quote.line_discounts()

        # Keyed by (segment, origin place) so each distinct origin (own warehouse,
        # supplier A, supplier B…) gets its own tracking with its own first leg.
        segment_totals: dict[tuple[FulfillmentSegment, uuid.UUID | None], Decimal] = {}

        # Reserve on quantities no concurrent checkout is changing.
        await lock_stock_rows(session, products_by_id)
        # The live supplier answer, less the reservations committed meanwhile.
        await settle_live_supplier_quantities(
            session, list(products_by_id.values()), live_supplier_quantities
        )

        for item in items:
            product = products_by_id[item.product_id]
            resolved_tax_rate = await resolve_tax_rate(session, product)
            # Snapshot the *effective* rate: it may come from the category, in
            # which case the product column is NULL and would freeze a wrong 0 —
            # and it is 0 for a domestic origin, whatever the category says.
            resolved_customs_rate_pct = await resolve_effective_customs_rate_pct(
                session, product
            )

            # A service article has no stock to reserve and no supplier to
            # buy from: no allocation, no tracking segment.
            service_line = is_service_product(product)
            line_segments = (
                []
                if service_line
                else await _reserve_stock_for_checkout(
                    session=session,
                    order_id=order.id,
                    product=product,
                    quantity=item.quantity,
                    current_user=current_user,
                )
            )
            line_segments = line_segments or []

            for segment in line_segments:
                key = (segment.segment, segment.origin_place_id)
                segment_totals[key] = (
                    segment_totals.get(key, Decimal("0.00")) + segment.quantity
                )

            line_notes = _format_fulfillment_segments_note(line_segments or [])

            await crud_order_line.create_draft(
                session=session,
                data=OrderLineCreate(
                    order_id=order.id,
                    product_id=item.product_id,
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    discount_amount=line_discounts.get(item.id, Decimal("0.00")),
                    notes=line_notes,
                    tax_rate_id=(
                        resolved_tax_rate.id if resolved_tax_rate is not None else None
                    ),
                    cost_amount_snapshot=getattr(product, "cost_amount", None),
                    cost_currency_snapshot=getattr(product, "cost_currency", None)
                    or settings.REFERENCE_CURRENCY,
                    fx_rate_used=getattr(item, "fx_rate_used", None),
                    customs_rate_pct_snapshot=resolved_customs_rate_pct,
                    # The margin of the reference price (product → category
                    # → default group); the customer's group then applies its
                    # discount or typed price (see group_pricing.py).
                    margin_rate_pct_snapshot=await resolve_margin_rate_pct(
                        session, product, group=reference_group
                    ),
                    price_group_id_snapshot=getattr(price_group, "id", None),
                    unit_cost_snapshot=await _unit_cost_snapshot(
                        session, product, getattr(item, "import_service_level", None)
                    ),
                    # The mode the line is really priced on: the one asked may
                    # no longer be on offer (the price then falls back on the
                    # default route, and the customer re-confirmed it).
                    import_service_level=(
                        None
                        if service_line
                        else await _line_level(
                            session, getattr(item, "import_service_level", None)
                        )
                    ),
                ),
                user=current_user,
            )

        if getattr(order, "grouped_departure_id", None) is not None and all(
            segment is FulfillmentSegment.LOCAL for segment, _place in segment_totals
        ):
            # Served entirely from the shop's own stock: nothing is bought
            # from the supplier, nothing travels with the departure.
            order.grouped_departure_id = None
            session.add(order)

        if selected_routes:
            # The journey ends on the chosen last leg (once), whatever the
            # explicit / preference-selected upstream legs.
            tracking_routes = list(selected_routes)
            if last_leg_route is not None and all(
                route.id != last_leg_route.id for route in tracking_routes
            ):
                tracking_routes.append(last_leg_route)
            # Best effort, in a savepoint (audit 2026-11): a failure used to
            # leave the transaction aborted and the checkout answered 500.
            try:
                async with session.begin_nested():
                    await _link_selected_routes_to_tracking(
                        session=session,
                        order_id=order.id,
                        current_user=current_user,
                        shipping_address=payload.shipping_address,
                        shipping_address_id=payload.shipping_address_id,
                        selected_routes=tracking_routes,
                    )
            except Exception as tracking_exc:
                log_structured_event(
                    logger,
                    level="warning",
                    event="checkout_selected_routes_tracking_linkage_failed",
                    order_id=order.id,
                    error=str(tracking_exc),
                )
        elif segment_totals:
            try:
                async with session.begin_nested():
                    await _link_fulfillment_segments_to_tracking(
                        session=session,
                        order_id=order.id,
                        current_user=current_user,
                        shipping_address=payload.shipping_address,
                        shipping_address_id=payload.shipping_address_id,
                        segment_totals=segment_totals,
                        last_leg_route=last_leg_route,
                    )
            except Exception as tracking_exc:
                log_structured_event(
                    logger,
                    level="warning",
                    event="checkout_tracking_linkage_failed",
                    order_id=order.id,
                    error=str(tracking_exc),
                )

        payment_kind = KIND_DEPOSIT if quote.payment_plan == PLAN_DEPOSIT else KIND_FULL
        payment_init: PaymentInitiationResult | None = None
        credit_payment = None
        if quote.store_credit_applied > 0:
            # The avoir settles its share of the part due now as a payment of
            # its own; its capture event drives the order once the part is
            # fully covered (right away when nothing is left to charge).
            credit_payment = await store_credit.apply_to_order(
                session,
                order=order,
                user=current_user,
                amount=quote.store_credit_applied,
                kind=payment_kind,
            )
        if credit_payment is not None and quote.amount_due_now <= 0:
            payment = credit_payment
        elif payload.payment_method_id is not None:
            # Single-payment flow: create the payment AND run the provider
            # initiation (CB SmartForm / manual / document) in this same
            # transaction. No separate POST /payments/initiate is needed.
            # On a deposit order only the deposit is charged now; the balance
            # is a second payment asked for at reception.
            payment_init = await initiate_payment_for_method(
                session,
                payment_method_id=payload.payment_method_id,
                amount=quote.amount_due_now,
                currency=cart.currency,
                order_id=order.id,
                return_url=payload.return_url,
                metadata=None,
                current_user=current_user,
                kind=payment_kind,
                # The card / PayPal call runs after the commit, out of the
                # stock locks (functional audit, D5): a slow provider held
                # every other checkout of the same products.
                defer_api_call=True,
            )
            payment = payment_init.payment
        else:
            # Backward-compatible fallback: a pending placeholder payment to be
            # initiated later via POST /payments/initiate.
            payment_status = await _get_or_create_payment_pending_status(session)
            payment = await crud_payment.create_draft(
                session=session,
                data=PaymentCreate(
                    amount=quote.amount_due_now,
                    currency=cart.currency,
                    order_id=order.id,
                    user_id=current_user.id,
                ),
                user=current_user,
            )
            payment.payment_status_id = payment_status.id
            payment.kind = payment_kind
            session.add(payment)

        cart.is_checked_out = True
        cart.total_amount = total_amount
        session.add(cart)

        if issued_quote_id is not None:
            # The quote is won: it points at its order and cannot be ordered twice.
            won_quote = await session.get(QuoteRequest, issued_quote_id)
            if won_quote is not None:
                won_quote.order_id = order.id
                won_quote.status = QuoteRequestStatus.WON.value
                won_quote.handled_at = datetime.now(UTC)
                session.add(won_quote)

        for item in items:
            item.is_active = False
            session.add(item)

        await outbox_registry.publish(
            session=session,
            event_type=EVENT_ORDER_CREATED,
            payload={
                "order_id": str(order.id),
                "order_number": order_number,
                "user_id": str(current_user.id),
                "payment_id": str(payment.id),
                "total_amount": str(total_amount),
                "currency": cart.currency,
                "item_count": len(items),
                # How to pay a manual method (cash at the office, cheque,
                # transfer): repeated in the « commande reçue » e-mail.
                "amount_due_now": str(quote.amount_due_now),
                "payment_instructions": (
                    payment_init.instructions if payment_init is not None else None
                ),
            },
            correlation_id=order.id,
        )

        # Capture ORM-derived values for the response/log BEFORE the commit
        # expires these instances (post-commit attribute access triggers a sync
        # lazy-load → MissingGreenlet). selected_routes / shipping_cost_summary
        # are not refreshed below, so they must be read here.
        applied_shipping_route_ids = [route.id for route in priced_routes]
        shipping_eta_days = (
            shipping_cost_summary.eta_days if shipping_cost_summary else None
        )
        shipping_carbon_footprint_kg_co2e = (
            shipping_cost_summary.carbon_footprint_kg_co2e
            if shipping_cost_summary
            else None
        )

        await session.commit()

        await session.refresh(order)
        await session.refresh(payment)
        await session.refresh(cart)

        # Read once, while the instances are fresh: the commit and the rollback
        # below expire them, and reading an expired attribute under asyncio is
        # a lazy load that raises (MissingGreenlet) — a 500 on an order that
        # is already committed.
        order_id = order.id
        order_number_out = order.order_number
        # getattr: the mocked checkouts of the unit suite build a bare order.
        grouped_departure_id = getattr(order, "grouped_departure_id", None)
        payment_id = payment.id
        cart_id = cart.id
        cart_currency = cart.currency

        payment_start_failed = False
        if (
            payment_init is not None
            and getattr(payment_init, "pending_api_request", None) is not None
        ):
            # The order and its reservations are committed: a provider that
            # fails now leaves an unpaid order the customer pays from its page
            # (« Payer »), never a rolled-back checkout with an orphan form.
            try:
                payment_init = await complete_api_initiation(session, payment_init)
                await session.commit()
            except Exception as exc:  # noqa: BLE001 - the order stands
                await session.rollback()
                payment_start_failed = True
                logger.warning(
                    "Payment start failed for order %s after checkout: %s",
                    order_id,
                    exc,
                )

        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=True,
            duration_ms=checkout_duration_ms,
        )
        log_structured_event(
            logger,
            level="info",
            event="checkout_completed",
            order_id=order_id,
            payment_id=payment_id,
            payment_status_token=payment_status_token(payment_id),
            user_id=user_id,
            amount=total_amount,
            currency=cart_currency,
            item_count=len(items),
            duration_ms=checkout_duration_ms,
        )

        return CheckoutResponse(
            **quote.deposit_terms(),
            order_id=order_id,
            order_number=order_number_out,
            grouped_departure_id=grouped_departure_id,
            payment_id=payment_id,
            cart_id=cart_id,
            subtotal_amount=subtotal_amount,
            discount_code=applied_discount.code if applied_discount else None,
            discount_amount=quote.discount_amount,
            shipping_fee_amount=shipping_fee_amount,
            payment_fee_amount=payment_fee_amount,
            total_fees_amount=total_fees_amount,
            total_amount=total_amount,
            currency=cart_currency,
            item_count=len(items),
            applied_shipping_route_ids=applied_shipping_route_ids,
            shipping_eta_days=shipping_eta_days,
            shipping_carbon_footprint_kg_co2e=shipping_carbon_footprint_kg_co2e,
            shipping_cost_breakdown=shipping_cost_breakdown_payload,
            provider_code=payment_init.provider_code if payment_init else None,
            provider_reference=(
                payment_init.provider_reference if payment_init else None
            ),
            form_token=payment_init.form_token if payment_init else None,
            server_url=payment_init.server_url if payment_init else None,
            public_key=payment_init.public_key if payment_init else None,
            redirect_url=payment_init.redirect_url if payment_init else None,
            instructions=payment_init.instructions if payment_init else None,
            payment_start_failed=payment_start_failed,
            message="Checkout completed",
        )

    except AppError as exc:
        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=False,
            duration_ms=checkout_duration_ms,
            error_code=exc.code,
        )
        log_structured_event(
            logger,
            level="warning",
            event="checkout_failed",
            user_id=user_id,
            error_code=exc.code,
            duration_ms=checkout_duration_ms,
        )
        await session.rollback()
        raise
    except Exception as exc:
        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=False,
            duration_ms=checkout_duration_ms,
            error_code="internal_error",
        )
        log_structured_event(
            logger,
            level="error",
            event="checkout_failed",
            user_id=user_id,
            error_code="internal_error",
            error=str(exc),
            duration_ms=checkout_duration_ms,
        )
        await session.rollback()
        raise AppError(
            code="cart.checkout.failed",
            status_code=500,
            message="The order could not be placed. Try again in a moment.",
            details={"reason": type(exc).__name__},
        ) from exc
