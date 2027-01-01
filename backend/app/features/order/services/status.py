"""Order status lifecycle (spec « Communication client »).

One order status conflates payment and fulfilment. The payment statuses are
set by the payment handlers; the fulfilment statuses below are set by the
admin — one order at a time from its detail page, or all the orders of a
grouped departure at once when the departure moves to its next step. Every
change publishes ``order.status_changed`` (customer e-mail, later the balance
request).
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.status import get_or_create_status
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.outbox.registry import outbox_registry

logger = logging.getLogger(__name__)

EVENT_ORDER_STATUS_CHANGED = "order.status_changed"

#: Set by the payment flow (checkout, IPN, manual validation, refund).
PAYMENT_STATUSES: tuple[str, ...] = (
    "Pending",
    "AwaitingPayment",
    "PartiallyPaid",
    "Paid",
    "DepositPaid",
    "PaymentFailed",
    "PaymentReview",
    "Refunded",
    "PartiallyRefunded",
)
#: Set by the admin, in this order along the grouped-departure journey.
FULFILLMENT_STATUSES: tuple[str, ...] = (
    "OrderedFromSupplier",
    "InTransit",
    "AtCustoms",
    "Received",
    "ReadyForPickup",
    "Delivered",
    "Backordered",
    "Cancelled",
)
ALL_ORDER_STATUSES: tuple[str, ...] = PAYMENT_STATUSES + FULFILLMENT_STATUSES

#: Closed: nothing moves an order out of these (functional audit, November
#: 2026: « Cancelled → Paid » revived an order whose stock and coupon were
#: given back, without taking them again). A cancelled order is ordered again.
TERMINAL_STATUSES: frozenset[str] = frozenset({"Cancelled", "Refunded"})
#: The order still waits for its money. Once it was paid or set on its way,
#: going back here (« Delivered → Pending ») made it payable a second time.
BEFORE_PAYMENT_STATUSES: frozenset[str] = frozenset(
    {"Pending", "AwaitingPayment", "PaymentFailed", "PartiallyPaid"}
)

#: Nothing may leave for the customer: unpaid, or a payment in doubt.
AWAITING_MONEY_STATUSES: frozenset[str] = BEFORE_PAYMENT_STATUSES | {"PaymentReview"}


class OrderStatusTransitionError(ValueError):
    """A move the order's lifecycle does not allow."""

    def __init__(self, old: str | None, new: str) -> None:
        self.old, self.new = old, new
        super().__init__(f"order status '{old}' cannot move to '{new}'")


def check_status_transition(old: str | None, new: str) -> None:
    """Raise :class:`OrderStatusTransitionError` when ``old → new`` is not
    allowed. Unknown or missing old statuses (data written before the
    statuses existed) are let through."""
    if old is None or old == new:
        return
    if old in TERMINAL_STATUSES:
        raise OrderStatusTransitionError(old, new)
    # « PaymentReview » is an order whose payment is in doubt (amount
    # mismatch): once the wrong payment is refunded, it is to be paid again.
    if new in BEFORE_PAYMENT_STATUSES and old not in (
        BEFORE_PAYMENT_STATUSES | {"PaymentReview"}
    ):
        raise OrderStatusTransitionError(old, new)


#: Orders that follow their departure's progress: paid, or already on the way.
DEPARTURE_FOLLOWER_STATUSES: frozenset[str] = frozenset(
    {"Paid", "DepositPaid", "OrderedFromSupplier", "InTransit", "AtCustoms", "Received"}
)
#: Orders whose goods are bought from the supplier: the money is in and the
#: order still stands, wherever it has got to since. One set for the purchase
#: order of a departure, its close, its goods receipt and its dashboard, so
#: that the quantity ordered is the quantity expected. (An order is no longer
#: moved to « PartiallyRefunded »; older ones still carry it.)
SUPPLIER_PURCHASE_STATUSES: frozenset[str] = DEPARTURE_FOLLOWER_STATUSES | {
    "Backordered",
    "ReadyForPickup",
    "Delivered",
    "PartiallyRefunded",
}
#: « Commandes à préparer » (admin dashboard): paid, in full or by deposit,
#: and no fulfilment step taken yet — the next move (ordering from the
#: supplier) is the admin's.
ORDERS_TO_PROCESS_STATUSES: frozenset[str] = frozenset({"Paid", "DepositPaid"})
#: Departure status → status pushed to its orders.
DEPARTURE_TO_ORDER_STATUS: dict[str, str] = {
    "ordered": "OrderedFromSupplier",
    "in_transit": "InTransit",
    "at_customs": "AtCustoms",
    "received": "Received",
    "distributed": "ReadyForPickup",
}


ORDER_STATUS_CANCELLED = "Cancelled"
ORDER_STATUS_DELIVERED = "Delivered"

#: Back to one of these, the order is no longer delivered (a mistake undone).
_BEFORE_DELIVERY_STATUSES: frozenset[str] = frozenset(
    {
        "OrderedFromSupplier",
        "InTransit",
        "AtCustoms",
        "Received",
        "ReadyForPickup",
        "Backordered",
    }
)


async def release_cancelled_order_holds(
    session: AsyncSession,
    *,
    order: Order,
    changed_by_id: uuid.UUID | None = None,
) -> int:
    """What a cancelled order gives back: its pending stock reservations and
    the use of its promo code (audit 2026-11, B1), and its shipments that
    have not left (:func:`~app.features.shipping.services.cancellation.cancel_order_shipments`;
    a parcel already with a carrier is kept, and the operator alerted), and
    its place in a grouped departure not closed yet
    (:func:`~app.features.departure.detach.detach_from_open_departure`).

    Called by :func:`set_order_status` on the move to ``Cancelled`` — the
    customer's cancellation, the admin's, any other path — and only on the
    move itself, so the coupon use comes back once. A paid order's stock
    (movements already COMPLETED) is not touched: it is returned by hand.
    Returns the number of reservations released. No commit.
    """
    from sqlalchemy import update

    from app.features.departure.detach import detach_from_open_departure
    from app.features.discount.models import Discount
    from app.features.inventory.services.stock_release import release_order_stock
    from app.features.shipping.services.cancellation import cancel_order_shipments

    released = await release_order_stock(session, order_id=order.id)
    if order.discount_id is not None:
        await session.exec(
            update(Discount)
            .where(
                col(Discount.id) == order.discount_id, col(Discount.current_uses) > 0
            )
            .values(current_uses=Discount.current_uses - 1)
        )
    await _close_pending_payments(session, order_id=order.id)
    await cancel_order_shipments(
        session,
        order_id=order.id,
        changed_by=str(changed_by_id) if changed_by_id else "system",
    )
    await detach_from_open_departure(session, order=order)
    return released


async def _close_pending_payments(
    session: AsyncSession, *, order_id: uuid.UUID
) -> None:
    """The card or PayPal payments still « Pending » of a cancelled order are
    closed: the customer's cancellation did it, the admin's did not, and the
    return page (``/payments/confirm``) then captured PayPal for an order
    cancelled meanwhile. A transfer waiting for validation is left to the
    admin, who rejects it."""
    from sqlmodel import select

    from app.features.payment.crud.payment import crud_payment
    from app.features.payment.crud.payment_status import crud_payment_status
    from app.features.payment.models.payment import Payment

    pending = [
        payment
        for payment, status_name in await crud_payment.list_with_status_by_order_id(
            session, order_id=order_id
        )
        if status_name in (None, "Pending")
    ]
    if not pending:
        return
    cancelled = await get_or_create_status(session, crud_payment_status, "Cancelled")
    for payment in pending:
        locked = (
            await session.exec(
                select(Payment)
                .where(col(Payment.id) == payment.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one()
        # Decided on the locked row: a notification may have settled it.
        if locked.payment_status_id == payment.payment_status_id:
            locked.payment_status_id = cancelled.id
            session.add(locked)


async def set_order_status(
    session: AsyncSession,
    *,
    order: Order,
    status_name: str,
    changed_by_id: uuid.UUID | None,
    reason: str | None = None,
) -> bool:
    """Move ``order`` to ``status_name`` and publish the change.

    Returns False (and does nothing) when the order is already there. Does not
    commit: the caller owns the transaction. A move to ``Cancelled`` also
    releases what the order held (:func:`release_cancelled_order_holds`); a
    fulfilment step closes the legs of the journey it leaves behind
    (:func:`~app.features.shipping.services.progress.align_legs_with_order`).
    """
    from app.features.shipping.services.progress import align_legs_with_order

    if status_name not in ALL_ORDER_STATUSES:
        raise ValueError(f"unknown order status '{status_name}'")
    if status_name == ORDER_STATUS_CANCELLED:
        # Read the status again under the row lock: two cancellations at the
        # same time (double click, admin and customer) both read « Pending »
        # and each gave the promo code's use back.
        await session.refresh(order, with_for_update=True)
    current = await session.get(OrderStatus, order.order_status_id)
    old_name = current.name if current else None
    if old_name == status_name:
        return False
    check_status_transition(old_name, status_name)

    if status_name == ORDER_STATUS_CANCELLED:
        await release_cancelled_order_holds(
            session, order=order, changed_by_id=changed_by_id
        )

    target = await get_or_create_status(session, crud_order_status, status_name)
    order.order_status_id = target.id
    if status_name == ORDER_STATUS_DELIVERED:
        # The start of the withdrawal period: the last time it was delivered
        # (an order marked delivered by mistake and back gets the real date).
        order.delivered_at = datetime.now(UTC)
    elif status_name in _BEFORE_DELIVERY_STATUSES:
        order.delivered_at = None
    session.add(order)
    await align_legs_with_order(
        session,
        order_id=order.id,
        old_status=old_name,
        new_status=status_name,
        changed_by=str(changed_by_id) if changed_by_id else "system",
    )

    payload: dict[str, Any] = {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "user_id": str(order.user_id),
        "old_status": old_name,
        "new_status": status_name,
        "grouped_departure_id": (
            str(order.grouped_departure_id) if order.grouped_departure_id else None
        ),
        "reason": reason,
        "changed_by_id": str(changed_by_id) if changed_by_id else None,
    }
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_ORDER_STATUS_CHANGED,
        payload=payload,
        correlation_id=order.id,
    )
    return True


async def propagate_departure_status(
    session: AsyncSession,
    *,
    departure_id: uuid.UUID,
    departure_status: str,
    changed_by_id: uuid.UUID | None,
) -> int:
    """Push the departure's step to every order that follows it.

    Only paid orders (or orders already on the way) move; unpaid, refunded,
    delivered or cancelled ones are left alone. Returns the number of orders
    changed. Does not commit.
    """
    target = DEPARTURE_TO_ORDER_STATUS.get(departure_status)
    if target is None:
        return 0
    follower_ids = select(OrderStatus.id).where(
        col(OrderStatus.name).in_(DEPARTURE_FOLLOWER_STATUSES)
    )
    orders = (
        await session.exec(
            select(Order).where(
                col(Order.grouped_departure_id) == departure_id,
                col(Order.is_active).is_(True),
                col(Order.order_status_id).in_(follower_ids),
            )
        )
    ).all()
    changed = 0
    for order in orders:
        if await set_order_status(
            session,
            order=order,
            status_name=target,
            changed_by_id=changed_by_id,
            reason=f"departure:{departure_status}",
        ):
            changed += 1
    logger.info(
        "Departure %s → %s: %d order(s) moved to %s",
        departure_id,
        departure_status,
        changed,
        target,
    )
    return changed
