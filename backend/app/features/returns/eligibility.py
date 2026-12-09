"""Who may return what: one rule for the storefront, the API and the back
office.

Three reasons (:class:`ReturnReason`):

* **withdrawal** (rétractation): a consumer only (``Order.customer_kind``),
  within ``return_withdrawal_days`` of the delivery (``Order.delivered_at``),
  on an article that is returnable (``Product.returnable``, its parent's too
  for a variant);
* **defect**: anyone, while the unit is under warranty when the warranty end
  is known (the reception date plus the article's warranty);
* **wrong_item** (a delivery error): anyone, the team checks it.

Services (nothing ships) and gift cards are never returned. The order must be
delivered and not closed (cancelled, refunded). Refusals are stable codes the
interfaces translate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from app.features.order.models.order import CustomerKind


class ReturnReason(StrEnum):
    WITHDRAWAL = "withdrawal"
    DEFECT = "defect"
    WRONG_ITEM = "wrong_item"


#: Order statuses after which nothing is returned any more.
CLOSED_ORDER_STATUSES = frozenset({"Cancelled", "Refunded"})


@dataclass(frozen=True)
class OrderFacts:
    status: str | None
    delivered_at: datetime | None
    customer_kind: str


@dataclass(frozen=True)
class LineFacts:
    quantity: int
    #: Units already in a return that was not refused.
    already_returned: int
    is_service: bool
    is_gift_card: bool
    #: The article's own flag and, for a variant, its parent's.
    returnable: bool
    warranty_until: date | None


def withdrawal_deadline(delivered_at: datetime | None, days: int) -> datetime | None:
    """Last moment of the withdrawal period, None when there is none."""
    if delivered_at is None or days <= 0:
        return None
    return delivered_at + timedelta(days=days)


def order_refusal(
    order: OrderFacts, reason: ReturnReason, *, now: datetime, withdrawal_days: int
) -> str | None:
    """Why no line of the order can be returned for ``reason`` (None: some
    may)."""
    if order.status in CLOSED_ORDER_STATUSES:
        return "closed"
    if order.delivered_at is None:
        return "not_delivered"
    if reason is ReturnReason.WITHDRAWAL:
        if order.customer_kind == CustomerKind.PROFESSIONAL.value:
            return "professional"
        deadline = withdrawal_deadline(order.delivered_at, withdrawal_days)
        if deadline is None:
            return "no_withdrawal"
        if now > deadline:
            return "expired"
    return None


def returnable_quantity(line: LineFacts) -> int:
    return max(line.quantity - line.already_returned, 0)


def line_refusal(line: LineFacts, reason: ReturnReason, *, today: date) -> str | None:
    """Why this line cannot be returned for ``reason`` (the order already
    passed :func:`order_refusal`)."""
    if line.is_service or line.is_gift_card:
        return "not_returnable"
    if returnable_quantity(line) <= 0:
        return "already_returned"
    if reason is ReturnReason.WITHDRAWAL and not line.returnable:
        return "not_returnable"
    if (
        reason is ReturnReason.DEFECT
        and line.warranty_until is not None
        and today > line.warranty_until
    ):
        return "out_of_warranty"
    return None


__all__ = [
    "CLOSED_ORDER_STATUSES",
    "LineFacts",
    "OrderFacts",
    "ReturnReason",
    "line_refusal",
    "order_refusal",
    "returnable_quantity",
    "withdrawal_deadline",
]
