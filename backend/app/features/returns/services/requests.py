"""The customer's return request (lot 2): what may be returned, and asking.

* :func:`order_eligibility` — for one order: per line the units bought, the
  units already in a return that was not refused, what is left, and the
  refusal for each reason (``app.features.returns.eligibility``, the single
  rule); the withdrawal deadline, the reasons open, whether bank details are
  needed (an order paid by transfer, cheque or cash).
* :func:`create_return_request` — locks the order row, checks everything
  again under the lock (two requests at once cannot ask for more than was
  bought), stores the request and publishes ``return.requested`` (e-mails to
  the customer and the team, sent by the outbox: a mail failure never fails
  the request). Commits.

Nothing here moves the order's status or its money: the team accepts the
return (lot 3) and the refund follows the reception (lot 4).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.departure.reception import customer_lines
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.services.store_credit import SETTLED_PAYMENT_STATUSES
from app.features.product.models.product import Product
from app.features.returns.declaration import (
    DECLARATION_VERSION,
    declaration_intro,
    declaration_text,
)
from app.features.returns.eligibility import (
    LineFacts,
    OrderFacts,
    ReturnReason,
    line_refusal,
    order_refusal,
    returnable_quantity,
    withdrawal_deadline,
)
from app.features.returns.models import (
    RELEASING_STATUSES,
    ReturnRequest,
    ReturnRequestLine,
    ReturnStatus,
    return_number_seq,
)
from app.features.returns.services.iban import (
    encrypt_iban,
    iban_is_valid,
    mask_iban,
    normalize_iban,
)
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry

EVENT_RETURN_REQUESTED = "return.requested"
RETURN_NUMBER_PREFIX = "RET"
_COUNTER_WIDTH = 5

#: Payment providers whose refund is a transfer made by hand: the customer
#: gives an IBAN.
MANUAL_REFUND_PROVIDERS: frozenset[str] = frozenset(
    {"manual_transfer", "manual_check", "manual_cash"}
)
#: Reasons for which photos may be joined.
PHOTO_REASONS: frozenset[str] = frozenset(
    {ReturnReason.DEFECT.value, ReturnReason.WRONG_ITEM.value}
)
MAX_PHOTOS = 5


def format_return_number(counter: int, *, year: int) -> str:
    return f"{RETURN_NUMBER_PREFIX}-{year}-{counter:0{_COUNTER_WIDTH}d}"


async def allocate_return_number(
    session: AsyncSession, *, now: datetime | None = None
) -> str:
    """Next ``RET-YYYY-NNNNN`` (a global sequence, like the order numbers:
    gaps on rollback are harmless)."""
    result = await session.execute(return_number_seq.next_value().select())
    counter = int(result.scalar_one())
    return format_return_number(counter, year=(now or datetime.now(UTC)).year)


# --- Eligibility --------------------------------------------------------------


@dataclass
class EligibleLine:
    order_line_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    image_url: str | None
    quantity: int
    already_returned: int
    returnable_quantity: int
    warranty_until: datetime | None
    #: Reason → refusal code (None: this line may be returned for it).
    refusals: dict[str, str | None]


@dataclass
class OrderEligibility:
    order: Order
    status_name: str | None
    withdrawal_deadline: datetime | None
    #: Reason → why the whole order is refused for it (None: open).
    order_refusals: dict[str, str | None]
    needs_iban: bool
    lines: list[EligibleLine] = field(default_factory=list)

    @property
    def reasons(self) -> list[str]:
        """Reasons for which at least one line can be returned."""
        return [
            reason.value
            for reason in ReturnReason
            if self.order_refusals[reason.value] is None
            and any(line.refusals[reason.value] is None for line in self.lines)
        ]


async def _status_name(session: AsyncSession, order: Order) -> str | None:
    status = (
        await session.get(OrderStatus, order.order_status_id)
        if order.order_status_id
        else None
    )
    return status.name if status else None


def _order_facts(order: Order, status_name: str | None) -> OrderFacts:
    return OrderFacts(
        status=status_name,
        delivered_at=order.delivered_at,
        customer_kind=order.customer_kind,
    )


async def _withdrawal_days(session: AsyncSession) -> int:
    return int(await runtime_settings.get("return_withdrawal_days", session) or 0)


async def order_refusals(
    session: AsyncSession,
    order: Order,
    *,
    status_name: str | None = None,
    now: datetime | None = None,
) -> dict[str, str | None]:
    """Reason → order-level refusal, without looking at the lines."""
    if status_name is None:
        status_name = await _status_name(session, order)
    facts = _order_facts(order, status_name)
    days = await _withdrawal_days(session)
    moment = now or utcnow()
    return {
        reason.value: order_refusal(facts, reason, now=moment, withdrawal_days=days)
        for reason in ReturnReason
    }


async def can_return(session: AsyncSession, order: Order) -> bool:
    """Flag for the order page: the module is on and at least one line can
    be returned for some reason (the order-level rules first, as they are
    the cheap ones; the lines only when one reason is open)."""
    from app.features.system.modules import module_enabled

    if not await module_enabled(session, "returns"):
        return False
    if not any(v is None for v in (await order_refusals(session, order)).values()):
        return False
    return bool((await order_eligibility(session, order)).reasons)


async def returned_quantities(
    session: AsyncSession, order_id: uuid.UUID
) -> dict[uuid.UUID, int]:
    """Order line → units in this order's returns that were not refused.

    Once a return was received, its line counts the units that came back
    (``received_quantity``), not the ones asked for: the units that never
    arrived may be asked for again, and no stock movement exists for them.
    """
    rows = (
        await session.exec(
            select(
                col(ReturnRequestLine.order_line_id),
                func.sum(
                    func.coalesce(
                        col(ReturnRequestLine.received_quantity),
                        col(ReturnRequestLine.quantity),
                    )
                ),
            )
            .join(
                ReturnRequest,
                col(ReturnRequest.id) == col(ReturnRequestLine.return_request_id),
            )
            .where(
                col(ReturnRequest.order_id) == order_id,
                col(ReturnRequest.status).not_in(RELEASING_STATUSES),
            )
            .group_by(col(ReturnRequestLine.order_line_id))
        )
    ).all()
    return {line_id: int(total or 0) for line_id, total in rows}


async def needs_bank_details(session: AsyncSession, order_id: uuid.UUID) -> bool:
    """Whether money came in by transfer, cheque or cash: its refund is a
    transfer the shop makes, to the account the customer gives."""
    found = (
        await session.exec(
            select(col(Payment.id))
            .join(
                PaymentStatus, col(PaymentStatus.id) == col(Payment.payment_status_id)
            )
            .where(
                col(Payment.order_id) == order_id,
                col(Payment.provider_code).in_(MANUAL_REFUND_PROVIDERS),
                col(PaymentStatus.name).in_(SETTLED_PAYMENT_STATUSES),
            )
            .limit(1)
        )
    ).first()
    return found is not None


async def _line_products(
    session: AsyncSession, order_id: uuid.UUID
) -> list[tuple[OrderLine, Product, bool]]:
    """Active lines of the order with their product and whether it is
    returnable (its own flag and, for a variant, its parent's)."""
    rows = (
        await session.exec(
            select(OrderLine, Product)
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(
                col(OrderLine.order_id) == order_id,
                col(OrderLine.is_active).is_(True),
            )
            .order_by(col(OrderLine.id))
        )
    ).all()
    parent_ids = {p.parent_product_id for _, p in rows if p.parent_product_id}
    parents: dict[uuid.UUID, bool] = {}
    if parent_ids:
        parents = {
            pid: bool(flag)
            for pid, flag in (
                await session.exec(
                    select(col(Product.id), col(Product.returnable)).where(
                        col(Product.id).in_(parent_ids)
                    )
                )
            ).all()
        }
    return [
        (
            line,
            product,
            bool(product.returnable) and parents.get(product.parent_product_id, True)
            if product.parent_product_id
            else bool(product.returnable),
        )
        for line, product in rows
    ]


async def order_eligibility(
    session: AsyncSession, order: Order, *, now: datetime | None = None
) -> OrderEligibility:
    """See the module docstring. Reads only: call it under the order lock to
    decide."""
    moment = now or utcnow()
    today: date = moment.date()
    status_name = await _status_name(session, order)
    refusals = await order_refusals(session, order, status_name=status_name, now=moment)
    returned = await returned_quantities(session, order.id)
    warranties = {
        view.order_line_id: view.warranty_until
        for view in await customer_lines(session, order)
    }
    lines: list[EligibleLine] = []
    for line, product, returnable in await _line_products(session, order.id):
        warranty_until = warranties.get(line.id)
        facts = LineFacts(
            quantity=int(line.quantity),
            already_returned=returned.get(line.id, 0),
            is_service=bool(product.is_service),
            is_gift_card=bool(product.gift_card_amount),
            returnable=returnable,
            warranty_until=warranty_until.date() if warranty_until else None,
        )
        lines.append(
            EligibleLine(
                order_line_id=line.id,
                product_id=product.id,
                product_name=product.name,
                image_url=product.image_url or product.supplier_image_url,
                quantity=facts.quantity,
                already_returned=facts.already_returned,
                returnable_quantity=(
                    0
                    if facts.is_service or facts.is_gift_card
                    else returnable_quantity(facts)
                ),
                warranty_until=warranty_until,
                refusals={
                    reason.value: line_refusal(facts, reason, today=today)
                    for reason in ReturnReason
                },
            )
        )
    return OrderEligibility(
        order=order,
        status_name=status_name,
        withdrawal_deadline=withdrawal_deadline(
            order.delivered_at, await _withdrawal_days(session)
        ),
        order_refusals=refusals,
        needs_iban=await needs_bank_details(session, order.id),
        lines=lines,
    )


def declaration_preview(order: Order) -> str:
    """The sentence the form shows above a withdrawal."""
    return declaration_intro(order.locale)


# --- Asking -------------------------------------------------------------------


@dataclass(frozen=True)
class RequestedLine:
    order_line_id: uuid.UUID
    quantity: int


def _line_refused(
    order_id: uuid.UUID, order_line_id: uuid.UUID, reason: str, available: int = 0
) -> AppError:
    return AppError(
        code="return.line_refused",
        status_code=409,
        message="This article cannot be returned in this quantity.",
        details={
            "order_id": str(order_id),
            "order_line_id": str(order_line_id),
            "reason": reason,
            "available": available,
        },
    )


async def _locked_order(
    session: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> Order:
    order = (
        await session.exec(
            select(Order)
            .where(col(Order.id) == order_id, col(Order.user_id) == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if order is None:
        # Someone else's order reads like an unknown one.
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    return order


async def create_return_request(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    user: User,
    reason: ReturnReason,
    lines: Sequence[RequestedLine],
    comment: str | None = None,
    iban: str | None = None,
    iban_holder: str | None = None,
    now: datetime | None = None,
) -> uuid.UUID:
    """Store the customer's request; returns its id. Commits.

    Errors: ``order.not_found`` (404), ``return.refused`` (409, the order),
    ``return.line_refused`` (409, a line), ``return.iban_required`` /
    ``return.iban_invalid`` (422).
    """
    user_id = user.id
    customer_name = user.full_name or user.email or ""
    moment = now or utcnow()
    order = await _locked_order(session, order_id, user_id)
    eligibility = await order_eligibility(session, order, now=moment)

    refusal = eligibility.order_refusals[reason.value]
    if refusal is not None:
        raise AppError(
            code="return.refused",
            status_code=409,
            message="This order cannot be returned for this reason.",
            details={
                "order_id": str(order_id),
                "reason": refusal,
                "return_reason": reason.value,
            },
        )

    by_id = {line.order_line_id: line for line in eligibility.lines}
    seen: set[uuid.UUID] = set()
    for asked in lines:
        if asked.order_line_id in seen:
            raise _line_refused(order_id, asked.order_line_id, "duplicate")
        seen.add(asked.order_line_id)
        line = by_id.get(asked.order_line_id)
        if line is None:
            raise _line_refused(order_id, asked.order_line_id, "unknown")
        line_refusal_code = line.refusals[reason.value]
        if line_refusal_code is not None:
            raise _line_refused(
                order_id,
                asked.order_line_id,
                line_refusal_code,
                line.returnable_quantity,
            )
        if asked.quantity > line.returnable_quantity:
            raise _line_refused(
                order_id, asked.order_line_id, "quantity", line.returnable_quantity
            )

    iban_encrypted = iban_masked = holder = None
    if eligibility.needs_iban:
        holder = (iban_holder or "").strip()
        if not normalize_iban(iban) or not holder:
            raise AppError(
                code="return.iban_required",
                status_code=422,
                message=(
                    "This order was paid by transfer, cheque or cash: give the "
                    "IBAN and the account holder to be refunded."
                ),
                details={"order_id": str(order_id)},
            )
        if not iban_is_valid(iban):
            raise AppError(
                code="return.iban_invalid",
                status_code=422,
                message="This IBAN is not valid.",
                details={"order_id": str(order_id)},
            )
        iban_encrypted = encrypt_iban(normalize_iban(iban))
        iban_masked = mask_iban(iban)

    number = await allocate_return_number(session, now=moment)
    request = ReturnRequest(
        number=number,
        order_id=order.id,
        user_id=user_id,
        reason=reason.value,
        comment=(comment or "").strip() or None,
        status=ReturnStatus.REQUESTED.value,
        iban_encrypted=iban_encrypted,
        iban_masked=iban_masked,
        iban_holder=holder,
        locale=order.locale,
        requested_at=moment,
        created_at=moment,
        created_by_id=user_id,
    )
    if reason is ReturnReason.WITHDRAWAL:
        request.declaration_text = declaration_text(
            lang=order.locale,
            order_ref=order.order_number or str(order.id),
            ordered_at=order.created_at,
            delivered_at=order.delivered_at,
            lines=[
                (by_id[asked.order_line_id].product_name, asked.quantity)
                for asked in lines
            ],
            customer_name=customer_name,
            declared_at=moment,
        )
        request.declaration_version = DECLARATION_VERSION
        request.declared_at = moment
    session.add(request)
    await session.flush()
    for asked in lines:
        session.add(
            ReturnRequestLine(
                return_request_id=request.id,
                order_line_id=asked.order_line_id,
                quantity=asked.quantity,
            )
        )
    return_id = request.id
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_RETURN_REQUESTED,
        payload={
            "return_id": str(return_id),
            "return_number": number,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "user_id": str(user_id),
            "reason": reason.value,
        },
    )
    await session.commit()
    return return_id


__all__ = [
    "EVENT_RETURN_REQUESTED",
    "MANUAL_REFUND_PROVIDERS",
    "MAX_PHOTOS",
    "PHOTO_REASONS",
    "EligibleLine",
    "OrderEligibility",
    "RequestedLine",
    "allocate_return_number",
    "can_return",
    "create_return_request",
    "declaration_preview",
    "format_return_number",
    "needs_bank_details",
    "order_eligibility",
    "order_refusals",
    "returned_quantities",
]
