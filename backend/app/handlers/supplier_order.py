"""Outbox handler: supplier_order.shipped → advance tracking to 'shipped'.

When a supplier confirms a shipment, the legs leaving **that supplier** move to
'shipped'. The others do not: the notice used to mark the whole journey,
delivery to the customer included, while the goods were still at the
supplier's. If the transition is not allowed
(e.g. already shipped, or the tracking is in a different state), we log a
warning and skip gracefully — the admin can update manually.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.integrations.models.supplier import Supplier
from app.features.order.models.order_line import OrderLine
from app.features.order.services.fulfillment import (
    FulfillmentSegment,
    parse_fulfillment_segments_note,
)
from app.features.shipping.crud import (
    crud_shipping_route_tracking,
    crud_status_definition,
)
from app.features.shipping.models.route_tracking import ShippingRouteTracking
from app.outbox.decorators import outbox_handler

logger = logging.getLogger(__name__)

_SHIPPED_STATUS_CODE = "shipped"


async def _has_direct_goods(session: AsyncSession, order_id: uuid.UUID) -> bool:
    """A line of the order goes straight from a supplier to the customer."""
    notes = await session.exec(
        select(OrderLine.notes).where(col(OrderLine.order_id) == order_id)
    )
    return any(
        name == FulfillmentSegment.SUPPLIER_DIRECT.value
        for note in notes.all()
        for name, _quantity in parse_fulfillment_segments_note(note) or []
    )


async def _legs_from_supplier(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    supplier_name: str | None,
    trackings: list[ShippingRouteTracking],
) -> list[ShippingRouteTracking]:
    """The legs of the journey that carry this supplier's goods away.

    Those leaving the supplier's place; else the first leg towards the shop
    (the import route may leave another place than the supplier's own); else,
    for goods sent straight to the customer on the mode they chose, the
    first leg. None when nothing tells which one it is."""
    origin_id = None
    if supplier_name:
        origin_id = (
            await session.exec(
                select(Supplier.origin_place_id).where(
                    col(Supplier.code) == supplier_name
                )
            )
        ).first()
    if origin_id is not None:
        leaving = [t for t in trackings if t.route.from_place_id == origin_id]
        if leaving:
            return leaving
    inbound = [t for t in trackings if not t.route.is_to_customer]
    if inbound:
        return inbound[:1]
    if await _has_direct_goods(session, order_id):
        return trackings[:1]
    return []


@outbox_handler("supplier_order.shipped")
async def on_supplier_order_shipped(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Advance route tracking to 'shipped' when Ingram confirms the order."""
    local_order_id_raw = payload.get("local_order_id")
    if not local_order_id_raw:
        logger.warning("supplier_order.shipped: missing local_order_id in payload")
        return

    try:
        order_id = uuid.UUID(str(local_order_id_raw))
    except (TypeError, ValueError):
        logger.warning(
            "supplier_order.shipped: invalid local_order_id %r", local_order_id_raw
        )
        return

    # Find the 'shipped' status definition
    shipped_status = await crud_status_definition.get_by_code(
        session, entity="route_tracking", code=_SHIPPED_STATUS_CODE
    )
    if shipped_status is None:
        logger.warning(
            "supplier_order.shipped: no StatusDefinition with code=%r for entity=route_tracking — cannot advance",
            _SHIPPED_STATUS_CODE,
        )
        return

    # Find all trackings for this order
    trackings = await crud_shipping_route_tracking.get_trackings_by_order_sequence(
        session=session, order_id=order_id
    )
    if not trackings:
        logger.info(
            "supplier_order.shipped: no trackings found for order %s — nothing to advance",
            order_id,
        )
        return

    legs = await _legs_from_supplier(
        session,
        order_id=order_id,
        supplier_name=payload.get("supplier_name"),
        trackings=trackings,
    )
    if not legs:
        logger.warning(
            "supplier_order.shipped: no leg of order %s leaves supplier %s — "
            "to be updated by hand",
            order_id,
            payload.get("supplier_name"),
        )
        return
    # Plain values: each update commits and expires the rows.
    shipped_status_id = shipped_status.id
    pending = [leg.id for leg in legs if leg.status_id != shipped_status_id]

    advanced = 0
    for tracking_id in pending:
        try:
            await crud_shipping_route_tracking.update_status(
                session=session,
                tracking_id=tracking_id,
                new_status_id=shipped_status_id,
                changed_by="supplier_webhook",
                reason=f"Auto-advanced by supplier webhook: {payload.get('supplier_status_label')}",
            )
            advanced += 1
        except Exception as exc:
            logger.warning(
                "supplier_order.shipped: could not advance tracking %s to 'shipped': %s",
                tracking_id,
                exc,
            )

    if advanced:
        logger.info(
            "supplier_order.shipped: advanced %d tracking(s) to 'shipped' for order %s",
            advanced,
            order_id,
        )
