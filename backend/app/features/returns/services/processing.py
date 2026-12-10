"""The team's handling of a return (chantier « Retours », lot 3).

* :func:`accept_return` / :func:`reject_return` — the customer service
  decides on a ``requested`` return (a message, or the refusal reason, for
  the customer);
* :func:`receive_return` — the preparer checks the parcel: per line the
  units received and their condition. Resellable units go back to the
  sellable stock (the ``Inventory`` row without a place), damaged or
  defective ones to the after-sales place (:func:`after_sales_place`), which
  no availability ever counts. Each credit is an ``incoming`` stock movement
  with the reference type ``return`` (never ``order``: the reservation code
  reads those);
* :func:`close_return` — closed without a refund (an exchange, a goodwill
  gesture), from ``accepted`` or ``received``;
* :func:`set_staff_note` — the team's own note.

Each change locks the return row, checks its status again under the lock
(``return.status_invalid``, 409, otherwise), publishes its event
(``return.accepted``, ``return.rejected``, ``return.received``,
``return.closed``: the customer's e-mail, sent by the outbox) and commits.
Refunds are lot 4: nothing here touches money.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.inventory.crud import crud_inventory
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import (
    InventoryStockMovement,
    MovementStatus,
    MovementType,
    ReferenceType,
)
from app.features.inventory.services.restock_rearm import rearm_restocked
from app.features.inventory.services.stock_release import lock_stock_rows
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.place.models import Place
from app.features.returns.models import (
    ReturnCondition,
    ReturnRequest,
    ReturnRequestLine,
    ReturnStatus,
)
from app.features.returns.services.iban import erase_iban
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry

EVENT_RETURN_ACCEPTED = "return.accepted"
EVENT_RETURN_REJECTED = "return.rejected"
EVENT_RETURN_RECEIVED = "return.received"
EVENT_RETURN_CLOSED = "return.closed"

#: The after-sales place: damaged and defective returned units wait there.
#: Found by its code; created on first use (no migration seeds it).
AFTER_SALES_PLACE_CODE = "RETURNS_AFTER_SALES"
AFTER_SALES_PLACE_NAME = "SAV / non vendable"
# Serialises the creation of the after-sales place (two receptions at once).
_AFTER_SALES_LOCK_KEY = 0x52455455524E  # "RETURN"

#: Statuses a return may be closed from without a refund.
CLOSABLE_STATUSES: frozenset[str] = frozenset(
    {ReturnStatus.ACCEPTED.value, ReturnStatus.RECEIVED.value}
)


def status_invalid(request: ReturnRequest) -> AppError:
    return AppError(
        code="return.status_invalid",
        status_code=409,
        message="This return cannot be changed in its current state ({status}).",
        details={"return_id": str(request.id), "status": request.status},
    )


def _not_found(return_id: uuid.UUID) -> AppError:
    return AppError(
        code="return.not_found",
        status_code=404,
        message="Return not found.",
        details={"return_id": str(return_id)},
    )


async def _locked(session: AsyncSession, return_id: uuid.UUID) -> ReturnRequest:
    request = (
        await session.exec(
            select(ReturnRequest)
            .where(col(ReturnRequest.id) == return_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if request is None:
        raise _not_found(return_id)
    return request


def _require(request: ReturnRequest, *statuses: str) -> None:
    if request.status not in statuses:
        raise status_invalid(request)


def _clean(value: str | None) -> str | None:
    return (value or "").strip() or None


async def _order_number(session: AsyncSession, order_id: uuid.UUID) -> str | None:
    return (
        await session.exec(
            select(col(Order.order_number)).where(col(Order.id) == order_id)
        )
    ).first()


async def _publish(
    session: AsyncSession,
    event_type: str,
    request: ReturnRequest,
    actor: User,
    **extra: object,
) -> None:
    await outbox_registry.publish(
        session=session,
        event_type=event_type,
        payload={
            "return_id": str(request.id),
            "return_number": request.number,
            "order_id": str(request.order_id),
            "order_number": await _order_number(session, request.order_id),
            "user_id": str(request.user_id),
            "status": request.status,
            "actor_id": str(actor.id),
            **extra,
        },
    )


def _touch(request: ReturnRequest, actor_id: uuid.UUID, now: datetime) -> None:
    request.modify_at = now
    request.modify_by_id = actor_id


# --- Decision -----------------------------------------------------------------


async def accept_return(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor: User,
    message: str | None = None,
    now: datetime | None = None,
) -> None:
    """``requested`` → ``accepted``; the customer gets the return address
    and instructions. Commits."""
    actor_id = actor.id
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.REQUESTED.value)
    request.status = ReturnStatus.ACCEPTED.value
    request.decided_at = moment
    request.decided_by_id = actor_id
    request.decision_message = _clean(message)
    _touch(request, actor_id, moment)
    session.add(request)
    await _publish(session, EVENT_RETURN_ACCEPTED, request, actor)
    await session.commit()


async def reject_return(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor: User,
    reason: str,
    now: datetime | None = None,
) -> None:
    """``requested`` → ``rejected`` with the reason the customer reads. The
    units may be asked for again. Commits."""
    actor_id = actor.id
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.REQUESTED.value)
    request.status = ReturnStatus.REJECTED.value
    request.decided_at = moment
    request.decided_by_id = actor_id
    request.rejection_reason = _clean(reason)
    # No transfer will be made: the account is forgotten.
    erase_iban(request, moment)
    _touch(request, actor_id, moment)
    session.add(request)
    await _publish(session, EVENT_RETURN_REJECTED, request, actor)
    await session.commit()


async def close_return(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor: User,
    note: str | None = None,
    now: datetime | None = None,
) -> None:
    """``accepted`` or ``received`` → ``closed``, without a refund (an
    exchange, a repair, a goodwill gesture). Commits."""
    actor_id = actor.id
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, *CLOSABLE_STATUSES)
    request.status = ReturnStatus.CLOSED.value
    request.closed_at = moment
    request.closed_by_id = actor_id
    request.closing_note = _clean(note)
    # No transfer will be made: the account is forgotten.
    erase_iban(request, moment)
    _touch(request, actor_id, moment)
    session.add(request)
    await _publish(session, EVENT_RETURN_CLOSED, request, actor)
    await session.commit()


async def set_staff_note(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor: User,
    note: str | None,
    now: datetime | None = None,
) -> None:
    """The team's note, in any status (never shown to the customer).
    Commits."""
    actor_id = actor.id
    request = await _locked(session, return_id)
    request.staff_note = _clean(note)
    _touch(request, actor_id, now or utcnow())
    session.add(request)
    await session.commit()


# --- Reception ----------------------------------------------------------------


@dataclass(frozen=True)
class ReceivedLine:
    order_line_id: uuid.UUID
    received_quantity: int
    condition: ReturnCondition | None


def _reception_invalid(
    request: ReturnRequest, order_line_id: uuid.UUID | None, problem: str
) -> AppError:
    return AppError(
        code="return.reception_invalid",
        status_code=422,
        message=(
            "Give, for each line of the return, the units received (at most "
            "the units asked for) and their condition."
        ),
        details={
            "return_id": str(request.id),
            "order_line_id": str(order_line_id) if order_line_id else None,
            "problem": problem,
        },
    )


async def after_sales_place(session: AsyncSession) -> Place:
    """The place holding the damaged and defective returned units, created
    on first use. Not a warehouse (``is_warehouse`` false): it never becomes
    the main warehouse nor a departure point, and the stock on it is never
    sellable (only the row without a place is). Flushes, does not commit."""
    await session.exec(select(func.pg_advisory_xact_lock(_AFTER_SALES_LOCK_KEY)))
    place = (
        await session.exec(
            select(Place)
            .where(col(Place.code) == AFTER_SALES_PLACE_CODE)
            .order_by(col(Place.created_at))
        )
    ).first()
    if place is None:
        place = Place(
            name=AFTER_SALES_PLACE_NAME,
            type="warehouse",
            code=AFTER_SALES_PLACE_CODE,
            is_warehouse=False,
            created_at=utcnow(),
        )
        session.add(place)
        await session.flush()
    return place


async def _credit(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    place_id: uuid.UUID | None,
    quantity: int,
    actor_id: uuid.UUID,
    now: datetime,
) -> None:
    """Add ``quantity`` units to the product's active row at ``place_id``
    (created when there is none). Call it with the stock rows locked."""
    # The active row, as the checkout and the stock release read it: an
    # inactive one is never counted, so units put there would be lost.
    inventory = await crud_inventory.get_by_product_and_place(
        session, product_id=product_id, place_id=place_id
    )
    if inventory is None:
        inventory = Inventory(
            product_id=product_id,
            place_id=place_id,
            quantity=Decimal(quantity),
            compute_from_movements=False,
            created_at=now,
            created_by_id=actor_id,
        )
    else:
        inventory.quantity += Decimal(quantity)
        inventory.modify_at = now
        inventory.modify_by_id = actor_id
    session.add(inventory)


async def receive_return(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor: User,
    lines: Sequence[ReceivedLine],
    now: datetime | None = None,
) -> None:
    """``accepted`` → ``received``: record what came back and put it in
    stock (see the module docstring). Every line of the return is given
    once; 0 received is allowed (a partial reception). Commits."""
    actor_id = actor.id
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.ACCEPTED.value)

    rows = (
        await session.exec(
            select(ReturnRequestLine, OrderLine)
            .join(OrderLine, col(OrderLine.id) == col(ReturnRequestLine.order_line_id))
            .where(col(ReturnRequestLine.return_request_id) == request.id)
            .order_by(col(OrderLine.id))
        )
    ).all()
    by_line = {line.order_line_id: (line, order_line) for line, order_line in rows}
    given: dict[uuid.UUID, ReceivedLine] = {}
    for received in lines:
        if received.order_line_id in given:
            raise _reception_invalid(request, received.order_line_id, "duplicate")
        if received.order_line_id not in by_line:
            raise _reception_invalid(request, received.order_line_id, "unknown")
        line, _ = by_line[received.order_line_id]
        if not 0 <= received.received_quantity <= line.quantity:
            raise _reception_invalid(request, received.order_line_id, "quantity")
        if received.received_quantity > 0 and received.condition is None:
            raise _reception_invalid(request, received.order_line_id, "condition")
        given[received.order_line_id] = received
    missing = [line_id for line_id in by_line if line_id not in given]
    if missing:
        raise _reception_invalid(request, missing[0], "missing")

    credited = [
        (by_line[line_id][1].product_id, received)
        for line_id, received in given.items()
        if received.received_quantity > 0
    ]
    after_sales: Place | None = None
    if any(r.condition is not ReturnCondition.RESELLABLE for _, r in credited):
        after_sales = await after_sales_place(session)
    # Products then inventory rows, in id order: the checkout's order.
    await lock_stock_rows(session, (product_id for product_id, _ in credited))

    restocked: list[uuid.UUID] = []
    for product_id, received in credited:
        resellable = received.condition is ReturnCondition.RESELLABLE
        place_id = None if resellable else after_sales.id if after_sales else None
        await _credit(
            session,
            product_id=product_id,
            place_id=place_id,
            quantity=received.received_quantity,
            actor_id=actor_id,
            now=moment,
        )
        session.add(
            InventoryStockMovement(
                movement_type=MovementType.INCOMING.value,
                reference_type=ReferenceType.RETURN.value,
                reference_id=request.id,
                from_place_id=None,
                to_place_id=place_id,
                product_id=product_id,
                quantity=Decimal(received.received_quantity),
                reason=f"Return {request.number}: {received.condition}",
                notes=f"order_line={received.order_line_id}",
                status=MovementStatus.COMPLETED.value,
                processed_at=moment,
                created_at=moment,
                created_by_id=actor_id,
            )
        )
        if resellable:
            restocked.append(product_id)

    for line_id, received in given.items():
        line, _ = by_line[line_id]
        line.received_quantity = received.received_quantity
        line.condition = (
            received.condition.value
            if received.received_quantity > 0 and received.condition
            else None
        )
        session.add(line)
    request.status = ReturnStatus.RECEIVED.value
    request.received_at = moment
    request.received_by_id = actor_id
    _touch(request, actor_id, moment)
    session.add(request)
    if restocked:
        # Back above its restock threshold: its next crossing is e-mailed.
        await rearm_restocked(session, restocked)
    await _publish(
        session,
        EVENT_RETURN_RECEIVED,
        request,
        actor,
        units=sum(r.received_quantity for r in given.values()),
    )
    await session.commit()


__all__ = [
    "AFTER_SALES_PLACE_CODE",
    "AFTER_SALES_PLACE_NAME",
    "CLOSABLE_STATUSES",
    "EVENT_RETURN_ACCEPTED",
    "EVENT_RETURN_CLOSED",
    "EVENT_RETURN_RECEIVED",
    "EVENT_RETURN_REJECTED",
    "ReceivedLine",
    "accept_return",
    "after_sales_place",
    "close_return",
    "receive_return",
    "reject_return",
    "set_staff_note",
    "status_invalid",
]
