"""The rules between an order and the legs of its journey.

* A parcel leaves, moves on or is delivered only once its order is paid
  (:func:`require_paid_order`).
* « Deliver » closes the last leg, once the goods it carries have arrived
  (:func:`delivery_blocker`).
* The last parcel delivered delivers the order
  (:func:`deliver_order_if_complete`); an order moved by hand or by its
  departure closes the legs it has left behind (:func:`align_legs_with_order`).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from enum import StrEnum

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.base.status import get_or_create_status
from app.features.order.models.order import Order
from app.features.shipping.crud.status import crud_status_definition
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
    ShippingRouteTrackingLogs,
)
from app.features.shipping.models.status import StatusDefinition
from app.features.shipping.services.cancellation import (
    CODE_CANCELLED,
    ENDED_ORDER_STATUSES,
    ENTITY_CONSOLIDATION,
    ENTITY_TRACKING,
    FINISHED_TRACKING_CODES,
    order_status_names,
)

#: ``change_type`` of a leg closed (or reopened) because its order moved.
CHANGE_TYPE_ORDER_STATUS = "order_status"

CODE_PENDING = "pending"
CODE_IN_PROGRESS = "in_progress"
CODE_SHIPPED = "shipped"
CODE_COMPLETED = "completed"
CODE_DELIVERED = "delivered"

#: Order statuses at which the goods are at the shop: the legs that brought
#: them there are over.
_ARRIVED_ORDER_STATUSES = frozenset({"Received", "ReadyForPickup"})
_ON_THE_WAY_ORDER_STATUSES = frozenset({"InTransit", "AtCustoms"})
_ORDER_DELIVERED = "Delivered"


class DeliveryBlocker(StrEnum):
    """Why a leg cannot be delivered now."""

    NOT_LAST_LEG = "not_last_leg"
    NOT_ARRIVED = "not_arrived"


_BLOCKER_ERRORS: dict[DeliveryBlocker, tuple[str, str]] = {
    DeliveryBlocker.NOT_LAST_LEG: (
        "shipping.deliver.not_last_leg",
        "This leg does not reach the customer: use “Next leg”.",
    ),
    DeliveryBlocker.NOT_ARRIVED: (
        "shipping.deliver.not_arrived",
        "The goods have not arrived yet: finish the previous legs first.",
    ),
}


async def leg_codes(
    session: AsyncSession, legs: Iterable[ShippingRouteTracking]
) -> dict[uuid.UUID, str]:
    """``leg id → status code``."""
    legs = list(legs)
    if not legs:
        return {}
    rows = await session.exec(
        select(StatusDefinition.id, StatusDefinition.code).where(
            col(StatusDefinition.id).in_({leg.status_id for leg in legs})
        )
    )
    code_by_status = {row[0]: row[1] for row in rows.all()}
    return {leg.id: code_by_status.get(leg.status_id, "") for leg in legs}


def is_over(code: str | None) -> bool:
    """The leg is finished or cancelled: nothing is left to do on it."""
    return code in FINISHED_TRACKING_CODES or code == CODE_CANCELLED


def delivery_blocker(
    leg: ShippingRouteTracking,
    *,
    journey: Sequence[ShippingRouteTracking],
    codes: dict[uuid.UUID, str],
    to_customer: set[uuid.UUID],
) -> DeliveryBlocker | None:
    """Why ``leg`` cannot be delivered, None when it can.

    ``journey``: the active legs of its order; ``codes``: their status codes;
    ``to_customer``: the ids of the routes reaching the customer. The last
    leg is one of those, or the end of a journey that has none (a delivery
    the shop arranges itself). A parcel sent straight by a supplier waits
    for no other leg.
    """
    last = max((other.sequence_order for other in journey), default=0)
    if leg.route_id not in to_customer and leg.sequence_order < last:
        return DeliveryBlocker.NOT_LAST_LEG
    if any(
        other.route_id in to_customer and other.sequence_order > leg.sequence_order
        for other in journey
    ):
        # A supplier's own delivery: the one from the shop always closes the
        # journey, and is the one that waits for the goods.
        return None
    for other in journey:
        if (
            other.sequence_order < leg.sequence_order
            and other.route_id not in to_customer
            and not is_over(codes.get(other.id))
        ):
            return DeliveryBlocker.NOT_ARRIVED
    return None


async def delivery_blockers(
    session: AsyncSession, legs: Sequence[ShippingRouteTracking]
) -> dict[uuid.UUID, DeliveryBlocker | None]:
    """:func:`delivery_blocker` of each of ``legs``, whatever their number of
    orders (three queries)."""
    if not legs:
        return {}
    rows = await session.exec(
        select(ShippingRouteTracking).where(
            col(ShippingRouteTracking.order_id).in_({leg.order_id for leg in legs}),
            col(ShippingRouteTracking.is_active).is_(True),
        )
    )
    journeys: dict[uuid.UUID, list[ShippingRouteTracking]] = {}
    for other in rows.all():
        journeys.setdefault(other.order_id, []).append(other)
    everything = [leg for journey in journeys.values() for leg in journey]
    codes = await leg_codes(session, everything)
    to_customer = await _routes_to_customer(session, everything)
    return {
        leg.id: delivery_blocker(
            leg,
            journey=journeys.get(leg.order_id, []),
            codes=codes,
            to_customer=to_customer,
        )
        for leg in legs
    }


async def _routes_to_customer(
    session: AsyncSession, legs: Iterable[ShippingRouteTracking]
) -> set[uuid.UUID]:
    route_ids = {leg.route_id for leg in legs}
    if not route_ids:
        return set()
    rows = await session.exec(
        select(ShippingRoute.id).where(
            col(ShippingRoute.id).in_(route_ids),
            col(ShippingRoute.is_to_customer).is_(True),
        )
    )
    return set(rows.all())


def blocker_error(blocker: DeliveryBlocker, tracking_id: uuid.UUID) -> AppError:
    """The refusal of a delivery."""
    code, message = _BLOCKER_ERRORS[blocker]
    return AppError(
        code=code,
        status_code=409,
        message=message,
        details={"tracking_id": str(tracking_id)},
    )


async def require_deliverable(
    session: AsyncSession, leg: ShippingRouteTracking
) -> None:
    """Refuse the delivery of a leg that is not the last one, or whose goods
    have not arrived."""
    blocker = (await delivery_blockers(session, [leg]))[leg.id]
    if blocker is not None:
        raise blocker_error(blocker, leg.id)


async def unpaid_order_ids(
    session: AsyncSession, order_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Those of ``order_ids`` still waiting for their money."""
    from app.features.order.services.status import AWAITING_MONEY_STATUSES

    names = await order_status_names(session, order_ids)
    return {
        order_id for order_id, name in names.items() if name in AWAITING_MONEY_STATUSES
    }


def order_unpaid_error(order_ids: Iterable[uuid.UUID]) -> AppError:
    """The refusal to move the parcel of an order not paid yet."""
    return AppError(
        code="shipping.tracking.order_unpaid",
        status_code=409,
        message="This order is not paid yet: its parcel cannot leave.",
        details={"order_ids": sorted(str(order_id) for order_id in order_ids)},
    )


async def require_paid_order(session: AsyncSession, *, order_id: uuid.UUID) -> None:
    """Refuse to ship, move on or deliver a parcel nobody has paid for."""
    unpaid = await unpaid_order_ids(session, {order_id})
    if unpaid:
        raise order_unpaid_error(unpaid)


async def _journey(
    session: AsyncSession, order_id: uuid.UUID, *, lock: bool = False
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


async def deliver_order_if_complete(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    changed_by_id: uuid.UUID | None,
) -> bool:
    """Move the order to « Delivered » once none of its legs is left to do.

    Returns whether the order is delivered: the customer is then told by the
    order's own e-mail, once (a second click on « Deliver » sends no other).
    A cancelled or refunded order stays as it is. No commit."""
    from app.features.order.services.status import set_order_status

    order = (
        await session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if order is None:
        return False
    status_name = (await order_status_names(session, {order_id})).get(order_id)
    if status_name in ENDED_ORDER_STATUSES:
        return False
    if status_name == _ORDER_DELIVERED:
        return True
    legs = await _journey(session, order_id)
    codes = await leg_codes(session, legs)
    if CODE_DELIVERED not in codes.values() or not all(map(is_over, codes.values())):
        return False
    return await set_order_status(
        session,
        order=order,
        status_name=_ORDER_DELIVERED,
        changed_by_id=changed_by_id,
        reason="parcel_delivered",
    )


async def align_legs_with_order(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    old_status: str | None,
    new_status: str,
    changed_by: str,
) -> None:
    """The order moved: its legs follow.

    * in transit, at customs — the first leg to the shop is under way;
    * received, ready — the legs to the shop are over, the delivery is next;
    * delivered — every leg is over;
    * no longer delivered (a mistake undone) — the delivery is to do again.

    No event: the customer is told by the order's own e-mail. No commit.
    """
    undone = old_status == _ORDER_DELIVERED and new_status in (
        _ARRIVED_ORDER_STATUSES
        | _ON_THE_WAY_ORDER_STATUSES
        | {"OrderedFromSupplier", "Backordered"}
    )
    if (
        new_status
        not in _ARRIVED_ORDER_STATUSES | _ON_THE_WAY_ORDER_STATUSES | {_ORDER_DELIVERED}
        and not undone
    ):
        return
    legs = await _journey(session, order_id, lock=True)
    if not legs:
        return
    codes = await leg_codes(session, legs)
    to_customer = await _routes_to_customer(session, legs)
    inbound = [leg for leg in legs if leg.route_id not in to_customer]
    last_legs = [leg for leg in legs if leg.route_id in to_customer]

    async def move(leg: ShippingRouteTracking, code: str) -> None:
        target = await get_or_create_status(
            session, crud_status_definition, (ENTITY_TRACKING, code)
        )
        session.add(
            ShippingRouteTrackingLogs(
                tracking_id=leg.id,
                from_status_id=leg.status_id,
                to_status_id=target.id,
                change_type=CHANGE_TYPE_ORDER_STATUS,
                consolidation_id=leg.consolidation_id,
                changed_by=changed_by,
                reason=f"Order: {new_status}",
            )
        )
        leg.status_id = target.id
        leg.last_status_update = datetime.now(UTC)
        session.add(leg)
        codes[leg.id] = code

    if undone:
        # The latest delivery is the one that delivered the order; a parcel
        # a supplier delivered before it stays delivered.
        latest = max(
            (leg for leg in last_legs if codes[leg.id] == CODE_DELIVERED),
            key=lambda leg: leg.last_status_update or leg.selected_at,
            default=None,
        )
        if latest is not None:
            if latest.consolidation_id is not None:
                # Its lot was closed with it: left there, the leg would be
                # listed nowhere in « Expéditions ».
                lot = await session.get(
                    ShippingRouteTrackingConsolidation, latest.consolidation_id
                )
                if lot is not None:
                    lot.total_orders = max(lot.total_orders - 1, 0)
                    session.add(lot)
                latest.consolidation_id = None
            await move(latest, CODE_SHIPPED if latest.tracking_ref else CODE_PENDING)

    if new_status in _ON_THE_WAY_ORDER_STATUSES:
        under_way = next((leg for leg in inbound if not is_over(codes[leg.id])), None)
        if under_way is not None and codes[under_way.id] == CODE_PENDING:
            await move(under_way, CODE_IN_PROGRESS)
    elif new_status in _ARRIVED_ORDER_STATUSES | {_ORDER_DELIVERED}:
        for leg in inbound:
            if not is_over(codes[leg.id]):
                await move(leg, CODE_COMPLETED)
        for leg in last_legs:
            code = codes[leg.id]
            if new_status == _ORDER_DELIVERED and not is_over(code):
                await move(leg, CODE_DELIVERED)
            elif new_status in _ARRIVED_ORDER_STATUSES and code == CODE_PENDING:
                await move(leg, CODE_IN_PROGRESS)
    await close_finished_lots(
        session, {leg.consolidation_id for leg in legs if leg.consolidation_id}
    )


async def close_finished_lots(session: AsyncSession, lot_ids: set[uuid.UUID]) -> None:
    """A lot none of whose parcels is left to move is over. No commit."""
    if not lot_ids:
        return
    await session.flush()
    rows = await session.exec(
        select(ShippingRouteTracking).where(
            col(ShippingRouteTracking.consolidation_id).in_(lot_ids),
            col(ShippingRouteTracking.is_active).is_(True),
        )
    )
    legs = list(rows.all())
    codes = await leg_codes(session, legs)
    still_open = {leg.consolidation_id for leg in legs if not is_over(codes[leg.id])}
    done = {leg.consolidation_id for leg in legs} - still_open
    if not done:
        return
    lots = (
        await session.exec(
            select(ShippingRouteTrackingConsolidation)
            .where(col(ShippingRouteTrackingConsolidation.id).in_(done))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()
    delivered = await get_or_create_status(
        session, crud_status_definition, (ENTITY_CONSOLIDATION, CODE_DELIVERED)
    )
    for lot in lots:
        lot.status_id = delivered.id
        session.add(lot)
