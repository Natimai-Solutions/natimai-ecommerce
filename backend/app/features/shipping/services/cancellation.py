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

Once the parcel with a carrier is recovered or stopped, staff cancel its leg
by hand (:func:`cancel_leg_by_hand`, « Annuler l'expédition »).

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

from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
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
#: ``change_type`` of a leg cancelled by hand once its order ended (the
#: parcel was recovered or stopped).
CHANGE_TYPE_CANCELLED_BY_HAND = "cancelled_by_hand"
#: Orders whose remaining parcels may be cancelled by hand.
ENDED_ORDER_STATUSES: frozenset[str] = frozenset({"Cancelled", "Refunded"})
#: Leg statuses that are history: never cancelled, by hand or otherwise.
FINISHED_TRACKING_CODES: frozenset[str] = frozenset({"completed", "delivered"})
_CANCELLED_NAME = "Annulée"
_REASON = "Order cancelled"
_REASON_BY_HAND = "Parcel recovered or stopped"


class TrackingCancelledError(ValueError):
    """A shipping action was asked of a leg cancelled with its order."""

    def __init__(self, tracking_id: uuid.UUID) -> None:
        super().__init__(f"Leg {tracking_id} was cancelled with its order")
        self.tracking_id = tracking_id


class HandCancelRefusedError(ValueError):
    """A leg may not be cancelled by hand. ``reason``: ``order_active`` (its
    order is neither cancelled nor refunded) or ``finished`` (delivered or
    completed, or in a lot that is)."""

    def __init__(self, tracking_id: uuid.UUID, reason: str) -> None:
        super().__init__(f"Leg {tracking_id} cannot be cancelled by hand: {reason}")
        self.tracking_id = tracking_id
        self.reason = reason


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


def _cancel_leg(
    session: AsyncSession,
    leg: ShippingRouteTracking,
    *,
    lots: dict[uuid.UUID, ShippingRouteTrackingConsolidation],
    cancelled: StatusDefinition,
    change_type: str,
    changed_by: str,
    reason: str,
    now: datetime,
) -> uuid.UUID | None:
    """Move ``leg`` to ``cancelled`` and out of its lot (one parcel fewer),
    with its history line. Returns the lot it left, if any. ``lots`` holds
    the leg's lot, row-locked by the caller."""
    old_lot_id = leg.consolidation_id
    if old_lot_id is not None:
        lot = lots[old_lot_id]
        lot.total_orders = max(lot.total_orders - 1, 0)
        session.add(lot)
    session.add(
        ShippingRouteTrackingLogs(
            tracking_id=leg.id,
            from_status_id=leg.status_id,
            to_status_id=cancelled.id,
            change_type=change_type,
            consolidation_id=old_lot_id,
            changed_by=changed_by,
            reason=reason,
        )
    )
    leg.status_id = cancelled.id
    leg.consolidation_id = None
    leg.last_status_update = now
    session.add(leg)
    return old_lot_id


async def _cancel_emptied_lots(
    session: AsyncSession,
    lot_ids: set[uuid.UUID],
    *,
    lots: dict[uuid.UUID, ShippingRouteTrackingConsolidation],
) -> None:
    """Cancel those of ``lot_ids`` left without an active leg."""
    if not lot_ids:
        return
    await session.flush()
    remaining = await session.exec(
        select(
            ShippingRouteTracking.consolidation_id,
            func.count(col(ShippingRouteTracking.id)),
        )
        .where(
            col(ShippingRouteTracking.consolidation_id).in_(lot_ids),
            col(ShippingRouteTracking.is_active).is_(True),
        )
        .group_by(col(ShippingRouteTracking.consolidation_id))
    )
    still_holding = {row[0] for row in remaining.all() if row[1]}
    lot_cancelled: StatusDefinition | None = None
    for lot_id in lot_ids - still_holding:
        if lot_cancelled is None:
            lot_cancelled = await cancelled_status(session, entity=ENTITY_CONSOLIDATION)
        lot = lots[lot_id]
        lot.status_id = lot_cancelled.id
        session.add(lot)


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
        lot_id = _cancel_leg(
            session,
            leg,
            lots=lots,
            cancelled=tracking_cancelled,
            change_type=CHANGE_TYPE_ORDER_CANCELLED,
            changed_by=changed_by,
            reason=_REASON,
            now=now,
        )
        if lot_id is not None:
            emptied.add(lot_id)
        result.cancelled.append(leg.id)

    await _cancel_emptied_lots(session, emptied, lots=lots)
    return result


async def order_status_names(
    session: AsyncSession, order_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The status name of each of ``order_ids`` (« Cancelled », « Paid »…)."""
    if not order_ids:
        return {}
    rows = await session.exec(
        select(Order.id, OrderStatus.name)
        .join(OrderStatus, col(OrderStatus.id) == col(Order.order_status_id))
        .where(col(Order.id).in_(order_ids))
    )
    return {row[0]: row[1] for row in rows.all()}


async def cancel_leg_by_hand(
    session: AsyncSession,
    leg: ShippingRouteTracking,
    *,
    changed_by: str,
    reason: str | None = None,
) -> bool:
    """Cancel one leg of a cancelled or refunded order by hand, whatever its
    progress short of the end — also a parcel already with a carrier, or in
    a lot on its way: the staff member says it was recovered or stopped,
    which :func:`cancel_order_shipments` cannot know.

    ``leg`` is row-locked by the caller. The leg leaves its lot (a lot left
    without a parcel is cancelled) and its history records who did it and
    why. Returns False when the leg was already cancelled (nothing to do).
    Raises :class:`HandCancelRefusedError` for an order still running or a
    finished leg. No commit, no customer notification (the order's own
    e-mail told them)."""
    leg_status = await session.get(StatusDefinition, leg.status_id)
    leg_code = leg_status.code if leg_status else None
    if leg_code == CODE_CANCELLED:
        return False
    statuses = await order_status_names(session, {leg.order_id})
    if statuses.get(leg.order_id) not in ENDED_ORDER_STATUSES:
        raise HandCancelRefusedError(leg.id, "order_active")
    if leg_code in FINISHED_TRACKING_CODES or (
        leg_status is not None and leg_status.is_terminal
    ):
        raise HandCancelRefusedError(leg.id, "finished")
    lots = await _lots(
        session,
        {leg.consolidation_id} if leg.consolidation_id else set(),
        lock=True,
    )
    lot = lots.get(leg.consolidation_id) if leg.consolidation_id else None
    if lot is not None:
        lot_status = await session.get(StatusDefinition, lot.status_id)
        if lot_status is not None and lot_status.code in FINISHED_TRACKING_CODES:
            raise HandCancelRefusedError(leg.id, "finished")

    cancelled = await cancelled_status(session, entity=ENTITY_TRACKING)
    lot_id = _cancel_leg(
        session,
        leg,
        lots=lots,
        cancelled=cancelled,
        change_type=CHANGE_TYPE_CANCELLED_BY_HAND,
        changed_by=changed_by,
        reason=reason.strip() if reason and reason.strip() else _REASON_BY_HAND,
        now=datetime.now(UTC),
    )
    await _cancel_emptied_lots(
        session, {lot_id} if lot_id is not None else set(), lots=lots
    )
    return True


async def tracking_is_cancelled(
    session: AsyncSession, tracking: ShippingRouteTracking
) -> bool:
    """True when the leg was cancelled (with its order)."""
    status = await session.get(StatusDefinition, tracking.status_id)
    return status is not None and status.code == CODE_CANCELLED


__all__ = [
    "CANCELLABLE_TRACKING_CODES",
    "CHANGE_TYPE_CANCELLED_BY_HAND",
    "CHANGE_TYPE_ORDER_CANCELLED",
    "CODE_CANCELLED",
    "ENDED_ORDER_STATUSES",
    "FINISHED_TRACKING_CODES",
    "HandCancelRefusedError",
    "ShipmentCancellation",
    "TrackingCancelledError",
    "cancel_leg_by_hand",
    "cancel_order_shipments",
    "cancelled_status",
    "order_has_shipped_parcels",
    "order_status_names",
    "parcels_with_carrier",
    "tracking_is_cancelled",
]
