"""The journey of a new order: one tracking per leg, created at checkout.

Built from the routes the checkout selected, or from the order's fulfillment
segments (local stock, supplier direct, via the main warehouse), ending on
the last leg the customer chose. Only writes; the checkout runs it in a
savepoint, as a best effort.
"""

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.features.order.services.fulfillment import FulfillmentSegment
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
from app.features.shipping.services.origin import get_main_warehouse
from app.features.user.crud.address import crud_address
from app.features.user.models.address import Address, AddressCreate
from app.features.user.models.user import User

logger = logging.getLogger(__name__)


_FULFILLMENT_SEGMENT_PRIORITY: dict[FulfillmentSegment, int] = {
    FulfillmentSegment.LOCAL: 1,
    FulfillmentSegment.SUPPLIER_DIRECT: 2,
    FulfillmentSegment.VIA_MAIN_WAREHOUSE: 2,
}


async def _resolve_tracking_address_for_checkout(
    session: AsyncSession,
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
    session: AsyncSession,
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


async def _get_main_warehouse_place_id(session: AsyncSession) -> uuid.UUID | None:
    """The main warehouse flagged in the database (``Place.is_main_warehouse``),
    with the historical fallbacks — see shipping/services/origin.py."""
    warehouse = await get_main_warehouse(session)
    return warehouse.id if warehouse is not None else None


async def _resolve_tracking_path_for_segment(
    session: AsyncSession,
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
    session: AsyncSession,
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


async def link_fulfillment_segments_to_tracking(
    session: AsyncSession,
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
    session: AsyncSession, *, origin_place_id: uuid.UUID | None
) -> ShippingRoute | None:
    """Customer-delivery route leaving the supplier's place (dropshipping)."""
    if origin_place_id is None:
        return None
    routes = await crud_shipping_route.get_customer_routes(
        session=session, from_place_id=origin_place_id
    )
    return routes[0] if routes else None


async def link_selected_routes_to_tracking(
    session: AsyncSession,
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
