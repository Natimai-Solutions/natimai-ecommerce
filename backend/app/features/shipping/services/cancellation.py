"""What a cancelled order does to its shipments (« Expéditions »).

An order's journey is a list of legs (``ShippingRouteTracking``), created
``pending`` at checkout, some of them grouped in lots
(``ShippingRouteTrackingConsolidation``). When the order is cancelled:

* a leg not yet handed to a carrier (``pending``, ``in_progress``) is
  cancelled and taken out of its lot, so it leaves the « à grouper / à
  traiter » lists and a lot shipment no longer carries it; a lot left
  empty is cancelled too;
* a leg already with a carrier (``shipped``, or in a shipped lot) is kept as
  it is: the parcel exists and must be recovered or stopped by hand — the
  operator is alerted (:func:`app.handlers.shipping.on_order_cancelled_alert_parcels`);
* a finished leg (``completed``, ``delivered``) is history and stays.

Called from :func:`app.features.order.services.status.release_cancelled_order_holds`,
on the move to ``Cancelled`` itself, under the order's row lock: every path
(admin, customer) cancels the shipments exactly once. No commit here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
    ShippingRouteTrackingLogs,
)
from app.features.shipping.models.status import StatusDefinition

ENTITY_TRACKING = "route_tracking"
ENTITY_CONSOLIDATION = "consolidation"
CODE_CANCELLED = "cancelled"
#: ``ShippingRouteTrackingLogs.change_type`` of a leg cancelled with its order.
CHANGE_TYPE_ORDER_CANCELLED = "order_cancelled"
#: Legs that have not left: cancelling the order cancels them.
CANCELLABLE_TRACKING_CODES: frozenset[str] = frozenset({"pending", "in_progress"})
#: Legs (or lots) whose parcel is with a carrier.
WITH_CARRIER_CODES: frozenset[str] = frozenset({"shipped"})
#: Legs past the point where the customer may cancel the order themselves.
SHIPPED_TRACKING_CODES: frozenset[str] = frozenset(
    {"shipped", "completed", "delivered"}
)
#: Lots that can still lose a parcel (not on their way).
OPEN_CONSOLIDATION_CODES: frozenset[str] = frozenset({"pending"})
_CANCELLED_NAME = "Annulée"
_REASON = "Order cancelled"


class TrackingCancelledError(ValueError):
    """A shipping action was asked of a leg cancelled with its order."""

    def __init__(self, tracking_id: uuid.UUID) -> None:
        super().__init__(f"Leg {tracking_id} was cancelled with its order")
        self.tracking_id = tracking_id


@dataclass
class ShipmentCancellation:
    """What :func:`cancel_order_shipments` did."""

    cancelled: list[uuid.UUID] = field(default_factory=list)
    with_carrier: list[uuid.UUID] = field(default_factory=list)


async def cancelled_status(session: AsyncSession, *, entity: str) -> StatusDefinition:
    """The ``cancelled`` status of ``entity``. Seeded at every deploy; created
    here (flushed, not committed) when missing, like the other shipping
    statuses."""
    existing = (
        await session.exec(
            select(StatusDefinition).where(
                col(StatusDefinition.entity) == entity,
                col(StatusDefinition.code) == CODE_CANCELLED,
            )
        )
    ).first()
    if existing is not None:
        return existing
    created = StatusDefinition(
        entity=entity,
        code=CODE_CANCELLED,
        name=_CANCELLED_NAME,
        description="Cancelled with its order",
        sequence_order=90,
        is_terminal=True,
        is_error=False,
        ui_color="red",
        ui_icon="block",
    )
    session.add(created)
    await session.flush()
    return created


async def _codes(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.exec(
        select(StatusDefinition.id, StatusDefinition.code).where(
            col(StatusDefinition.id).in_(ids)
        )
    )
    return {row[0]: row[1] for row in rows.all()}


async def _active_legs(
    session: AsyncSession, *, order_id: uuid.UUID, lock: bool
) -> list[ShippingRouteTracking]:
    statement = (
        select(ShippingRouteTracking)
        .where(
            col(ShippingRouteTracking.order_id) == order_id,
            col(ShippingRouteTracking.is_active).is_(True),
        )
        .order_by(col(ShippingRouteTracking.sequence_order).asc())
    )
    if lock:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    return list((await session.exec(statement)).all())


async def _lots(
    session: AsyncSession, ids: set[uuid.UUID], *, lock: bool
) -> dict[uuid.UUID, ShippingRouteTrackingConsolidation]:
    if not ids:
        return {}
    statement = select(ShippingRouteTrackingConsolidation).where(
        col(ShippingRouteTrackingConsolidation.id).in_(ids)
    )
    if lock:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    return {lot.id: lot for lot in (await session.exec(statement)).all()}


def _effective_code(
    leg: ShippingRouteTracking,
    *,
    codes: dict[uuid.UUID, str],
    lots: dict[uuid.UUID, ShippingRouteTrackingConsolidation],
) -> tuple[str | None, str | None]:
    """``(leg code, lot code)``: a lot on its way carries its legs, whatever
    their own status says."""
    lot = lots.get(leg.consolidation_id) if leg.consolidation_id else None
    return codes.get(leg.status_id), (codes.get(lot.status_id) if lot else None)


async def order_has_shipped_parcels(
    session: AsyncSession, *, order_id: uuid.UUID, lock: bool = False
) -> bool:
    """True when a leg of the order left (shipped, finished, or in a lot on
    its way): the customer may no longer cancel it themselves.

    ``lock=True`` reads the legs and their lots row-locked (and fresh): a
    shipment committed meanwhile is waited for and seen, and none can start
    until the caller's transaction ends."""
    legs = await _active_legs(session, order_id=order_id, lock=lock)
    lots = await _lots(
        session,
        {leg.consolidation_id for leg in legs if leg.consolidation_id},
        lock=lock,
    )
    codes = await _codes(
        session,
        {leg.status_id for leg in legs} | {lot.status_id for lot in lots.values()},
    )
    for leg in legs:
        leg_code, lot_code = _effective_code(leg, codes=codes, lots=lots)
        if leg_code in SHIPPED_TRACKING_CODES:
            return True
        if lot_code is not None and lot_code not in OPEN_CONSOLIDATION_CODES | {
            CODE_CANCELLED
        }:
            return True
    return False


async def parcels_with_carrier(
    session: AsyncSession, *, order_id: uuid.UUID
) -> list[ShippingRouteTracking]:
    """The order's legs whose parcel is with a carrier (leg or lot shipped)."""
    legs = await _active_legs(session, order_id=order_id, lock=False)
    lots = await _lots(
        session,
        {leg.consolidation_id for leg in legs if leg.consolidation_id},
        lock=False,
    )
    codes = await _codes(
        session,
        {leg.status_id for leg in legs} | {lot.status_id for lot in lots.values()},
    )
    found: list[ShippingRouteTracking] = []
    for leg in legs:
        leg_code, lot_code = _effective_code(leg, codes=codes, lots=lots)
        if leg_code in WITH_CARRIER_CODES or lot_code in WITH_CARRIER_CODES:
            found.append(leg)
    return found


async def cancel_order_shipments(
    session: AsyncSession, *, order_id: uuid.UUID, changed_by: str
) -> ShipmentCancellation:
    """Cancel the legs of a cancelled order that have not left (see the
    module docstring). Idempotent; no commit, no customer notification (the
    customer is told by the order's own « annulée » e-mail)."""
    result = ShipmentCancellation()
    legs = await _active_legs(session, order_id=order_id, lock=True)
    if not legs:
        return result
    lots = await _lots(
        session,
        {leg.consolidation_id for leg in legs if leg.consolidation_id},
        lock=True,
    )
    codes = await _codes(
        session,
        {leg.status_id for leg in legs} | {lot.status_id for lot in lots.values()},
    )
    now = datetime.now(UTC)
    tracking_cancelled: StatusDefinition | None = None
    emptied: set[uuid.UUID] = set()

    for leg in legs:
        leg_code, lot_code = _effective_code(leg, codes=codes, lots=lots)
        if leg_code in WITH_CARRIER_CODES or lot_code in WITH_CARRIER_CODES:
            result.with_carrier.append(leg.id)
            continue
        if leg_code not in CANCELLABLE_TRACKING_CODES:
            continue  # finished, already cancelled, or an unknown status
        if lot_code is not None and lot_code not in OPEN_CONSOLIDATION_CODES:
            continue  # a lot past « en attente » (delivered…): history
        if tracking_cancelled is None:
            tracking_cancelled = await cancelled_status(session, entity=ENTITY_TRACKING)
        old_lot_id = leg.consolidation_id
        if old_lot_id is not None:
            lot = lots[old_lot_id]
            lot.total_orders = max(lot.total_orders - 1, 0)
            session.add(lot)
            emptied.add(old_lot_id)
        session.add(
            ShippingRouteTrackingLogs(
                tracking_id=leg.id,
                from_status_id=leg.status_id,
                to_status_id=tracking_cancelled.id,
                change_type=CHANGE_TYPE_ORDER_CANCELLED,
                consolidation_id=old_lot_id,
                changed_by=changed_by,
                reason=_REASON,
            )
        )
        leg.status_id = tracking_cancelled.id
        leg.consolidation_id = None
        leg.last_status_update = now
        session.add(leg)
        result.cancelled.append(leg.id)

    if emptied:
        await session.flush()
        remaining = await session.exec(
            select(
                ShippingRouteTracking.consolidation_id,
                func.count(col(ShippingRouteTracking.id)),
            )
            .where(
                col(ShippingRouteTracking.consolidation_id).in_(emptied),
                col(ShippingRouteTracking.is_active).is_(True),
            )
            .group_by(col(ShippingRouteTracking.consolidation_id))
        )
        still_holding = {row[0] for row in remaining.all() if row[1]}
        lot_cancelled: StatusDefinition | None = None
        for lot_id in emptied - still_holding:
            if lot_cancelled is None:
                lot_cancelled = await cancelled_status(
                    session, entity=ENTITY_CONSOLIDATION
                )
            lot = lots[lot_id]
            lot.status_id = lot_cancelled.id
            session.add(lot)
    return result


async def tracking_is_cancelled(
    session: AsyncSession, tracking: ShippingRouteTracking
) -> bool:
    """True when the leg was cancelled (with its order)."""
    status = await session.get(StatusDefinition, tracking.status_id)
    return status is not None and status.code == CODE_CANCELLED


__all__ = [
    "CANCELLABLE_TRACKING_CODES",
    "CHANGE_TYPE_ORDER_CANCELLED",
    "CODE_CANCELLED",
    "ShipmentCancellation",
    "TrackingCancelledError",
    "cancel_order_shipments",
    "cancelled_status",
    "order_has_shipped_parcels",
    "parcels_with_carrier",
    "tracking_is_cancelled",
]
