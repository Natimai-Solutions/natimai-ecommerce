"""Back office of the returns (chantier « Retours et rétractation », lot 3).

* ``GET   /admin/returns`` — the queue (filters, search, one page and the
  count) and ``GET /admin/returns/count`` (the menu badge);
* ``GET   /admin/returns/{id}`` — one return: lines, customer, photos,
  masked bank details, declaration, timeline, the team's note;
* ``POST  /admin/returns/{id}/accept`` | ``/reject`` | ``/close`` — the
  customer service (and the superusers);
* ``POST  /admin/returns/{id}/receive`` — the preparer (and the
  superusers): units received, condition, stock;
* ``PATCH /admin/returns/{id}`` — the team's note;
* refund (lot 4, the accountant and the superusers):
  ``GET /admin/returns/{id}/refund-proposal``, ``POST …/refund``,
  ``POST …/refunds/retry`` (to the payments again or to the wallet),
  ``POST …/refunds/confirm`` (provider refunds left pending),
  ``POST …/refunds/confirm-transfer`` (the transfer made by hand),
  ``POST …/refunds/{refund_id}/mark-failed`` (a pending refund that never
  happened) and ``GET …/iban`` (the bank details in clear while a transfer is
  to make; each reading audited).

Readers: superusers, customer service, preparer, accountant. The whole
router is off with the module ``returns``. Every mutating request is
journaled by the admin audit log (``record_admin_request``); the return also
keeps who decided, received, closed and refunded it.
"""

from __future__ import annotations

import datetime
import urllib.parse
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func
from sqlmodel import col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import (
    CurrentReturnsDecider,
    CurrentReturnsReader,
    CurrentReturnsReceiver,
    CurrentReturnsRefunder,
    SessionDep,
    module_required,
)
from app.core.errors import AppError
from app.features.invoice.models.credit_note import CreditNote
from app.features.messaging import attachments as files
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.payment.models.payment import Payment
from app.features.payment.models.refund import Refund
from app.features.product.models.product import Product
from app.features.returns.eligibility import ReturnReason
from app.features.returns.models import (
    CUSTOMER_MESSAGE_MAX,
    STAFF_NOTE_MAX,
    ReturnCondition,
    ReturnRequest,
    ReturnRequestLine,
    ReturnRequestPhoto,
    ReturnStatus,
    return_shipping_payer,
)
from app.features.returns.services import refunds as refunding
from app.features.returns.services.photos import read_photo
from app.features.returns.services.processing import (
    CLOSABLE_STATUSES,
    ReceivedLine,
    accept_return,
    close_return,
    receive_return,
    reject_return,
    set_staff_note,
    status_invalid,
)
from app.features.system.models.audit_log import AdminAuditEntry
from app.features.user.models.user import User
from app.features.user.staff import has_role

router = APIRouter(
    prefix="/admin/returns",
    tags=["admin-returns"],
    dependencies=[Depends(module_required("returns"))],
)


# --- Schemas ------------------------------------------------------------------


class AdminReturnListItem(BaseModel):
    id: uuid.UUID
    number: str
    order_id: uuid.UUID
    order_number: str | None = None
    user_id: uuid.UUID
    customer_name: str | None = None
    customer_email: str | None = None
    reason: str
    status: str
    units: int = 0
    requested_at: datetime.datetime
    decided_at: datetime.datetime | None = None
    received_at: datetime.datetime | None = None
    closed_at: datetime.datetime | None = None


class AdminReturnsPage(BaseModel):
    """One page of the returns and how many the filters match."""

    data: list[AdminReturnListItem]
    count: int


class AdminReturnCounts(BaseModel):
    """The work queues: returns to decide, parcels to receive, returns to
    refund and refunds under way."""

    requested: int
    accepted: int
    received: int = 0
    refund_pending: int = 0


class AdminReturnLine(BaseModel):
    order_line_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    sku: str | None = None
    #: Units bought on the order line.
    quantity_bought: int
    #: Units in this return.
    quantity: int
    unit_price: str
    discount_amount: str
    serial_numbers: list[str] = Field(default_factory=list)
    #: On reception: :class:`ReturnCondition`, and the units received.
    condition: str | None = None
    received_quantity: int | None = None
    #: Frozen at the refund: credited for the received units (after the
    #: deduction) and the deduction.
    refund_amount: Decimal | None = None
    deduction_amount: Decimal | None = None


class AdminReturnRefund(BaseModel):
    """One refund of the return (one per payment drawn on, plus retries)."""

    id: uuid.UUID
    payment_id: uuid.UUID
    provider_code: str | None = None
    #: provider | manual (a transfer to make by hand) | store_credit
    kind: str
    amount: Decimal
    #: processing | pending | completed | failed
    status: str
    created_at: datetime.datetime | None = None
    processed_at: datetime.datetime | None = None


class AdminReturnCreditNote(BaseModel):
    id: uuid.UUID
    credit_note_number: str
    total_incl_tax: Decimal


class AdminReturnPhoto(BaseModel):
    id: uuid.UUID
    filename: str
    mime: str
    size: int
    created_at: datetime.datetime


class AdminReturnDetail(AdminReturnListItem):
    order_status: str | None = None
    order_currency: str | None = None
    comment: str | None = None
    #: ``FR76 **** **** 1234``: the IBAN never leaves the server in clear.
    iban_masked: str | None = None
    iban_holder: str | None = None
    declaration_text: str | None = None
    declaration_version: str | None = None
    declared_at: datetime.datetime | None = None
    #: ``customer`` (withdrawal) or ``shop`` (defect, delivery error).
    return_shipping_paid_by: str
    decision_message: str | None = None
    rejection_reason: str | None = None
    closing_note: str | None = None
    staff_note: str | None = None
    decided_by: str | None = None
    received_by: str | None = None
    closed_by: str | None = None
    #: What the signed-in user may do now: accept, reject, receive, close,
    #: refund, retry_refund, confirm_refund, confirm_transfer,
    #: mark_refund_failed, reveal_iban.
    actions: list[str] = Field(default_factory=list)
    lines: list[AdminReturnLine] = Field(default_factory=list)
    photos: list[AdminReturnPhoto] = Field(default_factory=list)
    # Refund (lot 4), once asked.
    currency: str | None = None
    lines_amount: Decimal | None = None
    deduction_amount: Decimal | None = None
    deduction_reason: str | None = None
    fees_amount: Decimal | None = None
    return_shipping_amount: Decimal | None = None
    #: The return postage credited to the wallet beyond what the payments
    #: could still give back (part of ``refund_amount``, no payment refund).
    postage_wallet_amount: Decimal | None = None
    #: What the credit note credits (without the return postage reimbursed).
    credited_amount: Decimal | None = None
    #: What goes back to the customer.
    refund_amount: Decimal | None = None
    #: Still to refund (failed refunds to retry).
    outstanding_amount: Decimal | None = None
    refund_requested_at: datetime.datetime | None = None
    refund_requested_by: str | None = None
    refunded_at: datetime.datetime | None = None
    refunded_by: str | None = None
    iban_erased_at: datetime.datetime | None = None
    refunds: list[AdminReturnRefund] = Field(default_factory=list)
    credit_note: AdminReturnCreditNote | None = None


class AdminRefundProposalLine(BaseModel):
    order_line_id: uuid.UUID
    product_name: str
    quantity_bought: int
    received_quantity: int
    condition: str | None = None
    unit_price_incl_tax: Decimal
    #: Worth of the received units, before any deduction.
    amount: Decimal
    tax_rate_pct: Decimal
    #: ``invoice`` or ``order`` (computed from the order line).
    source: str


class AdminRefundPlannedPayment(BaseModel):
    payment_id: uuid.UUID
    provider_code: str
    #: provider | manual | store_credit
    kind: str
    amount: Decimal


class AdminRefundProposal(BaseModel):
    """What refunding the return would give; amounts computed server side."""

    currency: str
    lines: list[AdminRefundProposalLine]
    lines_amount: Decimal
    whole_order_returned: bool
    fees_available: Decimal
    #: Whether the fees are given back unless the accountant says otherwise.
    fees_default: bool
    return_shipping_allowed: bool
    #: What the order's payments can still give back.
    refundable: Decimal
    #: Refunds of the order made outside any return.
    other_refunds: Decimal
    #: What the invoice can still credit; None before the invoice.
    invoice_available: Decimal | None = None
    #: Total with no deduction and the default fees.
    default_total: Decimal
    payments: list[AdminRefundPlannedPayment]
    #: Every payment the refund can draw on, in allocation order, with what
    #: it can still give back (``amount``): the screen spreads a total that
    #: differs from the default the same way the server will.
    sources: list[AdminRefundPlannedPayment] = Field(default_factory=list)
    #: A deposit order whose balance is unpaid comes back whole: only what was
    #: collected goes back, less what the shop keeps (deduction, fees kept).
    balance_given_up: bool = False
    #: Given-up balance, other returns of the order still to refund: this
    #: return gives back this share of its worth (the last one, the rest).
    balance_share_ratio: Decimal | None = None
    #: Error codes that would stop the refund (translated by the screen).
    blockers: list[str]


class LineDeductionIn(BaseModel):
    order_line_id: uuid.UUID
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class ReturnRefundIn(BaseModel):
    #: Deduction (« décote ») per line, for a damaged article.
    line_deductions: list[LineDeductionIn] = Field(default_factory=list, max_length=200)
    #: Required with a deduction.
    deduction_reason: str | None = Field(default=None, max_length=1000)
    #: None: the default (withdrawal of the whole order); True / False forces.
    include_fees: bool | None = None
    #: The customer's return postage reimbursed (defect, delivery error).
    return_shipping_amount: Decimal = Field(
        default=Decimal("0"), ge=0, max_digits=12, decimal_places=2
    )
    #: The total the screen showed: refused if the refund changed since.
    expected_total: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )


class RetryRefundIn(BaseModel):
    #: ``original``: the order's payments again (card first);
    #: ``store_credit``: the customer's wallet instead.
    method: refunding.RetryMethod = "original"


class ConfirmTransferIn(BaseModel):
    #: The bank's reference of the transfer (optional).
    transfer_reference: str | None = Field(default=None, max_length=255)


class ReturnIbanOut(BaseModel):
    iban: str
    holder: str | None = None


class AcceptReturnIn(BaseModel):
    #: Shown to the customer in the acceptance e-mail (optional).
    message: str | None = Field(default=None, max_length=CUSTOMER_MESSAGE_MAX)


class RejectReturnIn(BaseModel):
    #: Why the return is refused: sent to the customer. Trimmed before its
    #: length is checked, so a blank reason is refused (422).
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=3, max_length=CUSTOMER_MESSAGE_MAX
        ),
    ]


class CloseReturnIn(BaseModel):
    #: What was done instead of a refund (exchange, repair…): sent to the
    #: customer (optional).
    note: str | None = Field(default=None, max_length=CUSTOMER_MESSAGE_MAX)


class ReceivedLineIn(BaseModel):
    order_line_id: uuid.UUID
    received_quantity: int = Field(ge=0, le=10_000)
    #: Required when units were received.
    condition: ReturnCondition | None = None


class ReceiveReturnIn(BaseModel):
    #: Every line of the return, once.
    lines: list[ReceivedLineIn] = Field(min_length=1, max_length=200)


class ReturnNoteIn(BaseModel):
    staff_note: str | None = Field(default=None, max_length=STAFF_NOTE_MAX)


# --- Helpers ------------------------------------------------------------------

#: Columns the list may be sorted on.
RETURN_SORTS: dict[str, Any] = {
    "requested_at": ReturnRequest.requested_at,
    "decided_at": ReturnRequest.decided_at,
    "received_at": ReturnRequest.received_at,
    "number": ReturnRequest.number,
}


def _not_found(return_id: uuid.UUID) -> AppError:
    return AppError(
        code="return.not_found",
        status_code=404,
        message="Return not found.",
        details={"return_id": str(return_id)},
    )


def _units_subquery() -> Any:
    return (
        select(func.coalesce(func.sum(col(ReturnRequestLine.quantity)), 0))
        .where(col(ReturnRequestLine.return_request_id) == col(ReturnRequest.id))
        .correlate(ReturnRequest)
        .scalar_subquery()
    )


def _filters(
    statement: Any,
    *,
    status: ReturnStatus | None,
    reason: ReturnReason | None,
    search: str | None,
    order_id: uuid.UUID | None,
) -> Any:
    if status is not None:
        statement = statement.where(col(ReturnRequest.status) == status.value)
    if reason is not None:
        statement = statement.where(col(ReturnRequest.reason) == reason.value)
    if order_id is not None:
        statement = statement.where(col(ReturnRequest.order_id) == order_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                col(ReturnRequest.number).ilike(like),
                col(Order.order_number).ilike(like),
                col(User.email).ilike(like),
                col(User.full_name).ilike(like),
            )
        )
    return statement


def _list_item(
    request: ReturnRequest, order: Order | None, user: User | None, units: int
) -> AdminReturnListItem:
    return AdminReturnListItem(
        id=request.id,
        number=request.number,
        order_id=request.order_id,
        order_number=order.order_number if order else None,
        user_id=request.user_id,
        customer_name=user.full_name if user else None,
        customer_email=user.email if user else None,
        reason=request.reason,
        status=request.status,
        units=int(units or 0),
        requested_at=request.requested_at,
        decided_at=request.decided_at,
        received_at=request.received_at,
        closed_at=request.closed_at,
    )


@dataclass(frozen=True)
class _Viewer:
    """Who reads the detail, read before an action commits (the session
    then expires the user row)."""

    is_superuser: bool
    staff_role: str | None


def _viewer(user: User) -> _Viewer:
    return _Viewer(bool(user.is_superuser), user.staff_role)


def _actions(
    request: ReturnRequest, user: _Viewer, refunds: list[Refund] | None = None
) -> list[str]:
    actions: list[str] = []
    decider = has_role(user, "customer_service")
    refunder = has_role(user, "accountant")
    if request.status == ReturnStatus.REQUESTED.value and decider:
        actions += ["accept", "reject"]
    if request.status == ReturnStatus.ACCEPTED.value and has_role(user, "preparer"):
        actions.append("receive")
    if request.status in CLOSABLE_STATUSES and decider:
        actions.append("close")
    if request.status == ReturnStatus.RECEIVED.value and refunder:
        actions.append("refund")
    if request.status == ReturnStatus.REFUND_PENDING.value and refunder:
        rows = refunds or []
        under_way = any(r.status == "processing" for r in rows)
        if refunding.outstanding(request, rows) > 0 and not under_way:
            actions.append("retry_refund")
        if any(r.status == "pending" and r.kind == "provider" for r in rows):
            actions.append("confirm_refund")
        if any(r.status == "pending" and r.kind == "manual" for r in rows):
            actions.append("confirm_transfer")
            if request.iban_encrypted:
                # A purchase order is refunded by hand without an IBAN.
                actions.append("reveal_iban")
        if any(r.status == "pending" for r in rows):
            actions.append("mark_refund_failed")
    return actions


async def _names(
    session: AsyncSession, ids: set[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = (
        await session.exec(
            select(col(User.id), col(User.full_name), col(User.email)).where(
                col(User.id).in_(wanted)
            )
        )
    ).all()
    return {uid: (name or email or str(uid)) for uid, name, email in rows}


async def _detail(
    session: AsyncSession, return_id: uuid.UUID, user: _Viewer
) -> AdminReturnDetail:
    request = await session.get(ReturnRequest, return_id)
    if request is None:
        raise _not_found(return_id)
    await session.refresh(request)
    order = await session.get(Order, request.order_id)
    customer = await session.get(User, request.user_id)
    status = (
        await session.get(OrderStatus, order.order_status_id)
        if order and order.order_status_id
        else None
    )
    line_rows = (
        await session.exec(
            select(ReturnRequestLine, OrderLine, Product)
            .join(OrderLine, col(OrderLine.id) == col(ReturnRequestLine.order_line_id))
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(col(ReturnRequestLine.return_request_id) == request.id)
            .order_by(col(OrderLine.id))
        )
    ).all()
    photos = (
        await session.exec(
            select(ReturnRequestPhoto)
            .where(col(ReturnRequestPhoto.return_request_id) == request.id)
            .order_by(col(ReturnRequestPhoto.created_at))
        )
    ).all()
    names = await _names(
        session,
        {
            request.decided_by_id,
            request.received_by_id,
            request.closed_by_id,
            request.refund_requested_by_id,
            request.refunded_by_id,
        },
    )
    refund_rows = await refunding.return_refunds(session, request.id)
    providers = (
        dict(
            (
                await session.exec(
                    select(col(Payment.id), col(Payment.provider_code)).where(
                        col(Payment.id).in_({r.payment_id for r in refund_rows})
                    )
                )
            ).all()
        )
        if refund_rows
        else {}
    )
    note = (
        (
            await session.exec(
                select(CreditNote).where(
                    col(CreditNote.refund_id).in_([r.id for r in refund_rows])
                )
            )
        ).first()
        if refund_rows
        else None
    )
    lines = [
        AdminReturnLine(
            order_line_id=line.order_line_id,
            product_id=product.id,
            product_name=product.name,
            sku=product.supplier_sku,
            quantity_bought=int(order_line.quantity),
            quantity=line.quantity,
            unit_price=str(order_line.unit_price),
            discount_amount=str(order_line.discount_amount or 0),
            serial_numbers=list(order_line.serial_numbers or []),
            condition=line.condition,
            received_quantity=line.received_quantity,
            refund_amount=line.refund_amount,
            deduction_amount=(
                line.deduction_amount if line.refund_amount is not None else None
            ),
        )
        for line, order_line, product in line_rows
    ]
    asked = request.refund_amount is not None
    item = _list_item(request, order, customer, sum(line.quantity for line in lines))
    return AdminReturnDetail(
        **item.model_dump(),
        order_status=status.name if status else None,
        order_currency=order.currency if order else None,
        comment=request.comment,
        iban_masked=request.iban_masked,
        iban_holder=request.iban_holder,
        declaration_text=request.declaration_text,
        declaration_version=request.declaration_version,
        declared_at=request.declared_at,
        return_shipping_paid_by=return_shipping_payer(request.reason).value,
        decision_message=request.decision_message,
        rejection_reason=request.rejection_reason,
        closing_note=request.closing_note,
        staff_note=request.staff_note,
        decided_by=names.get(request.decided_by_id) if request.decided_by_id else None,
        received_by=(
            names.get(request.received_by_id) if request.received_by_id else None
        ),
        closed_by=names.get(request.closed_by_id) if request.closed_by_id else None,
        actions=_actions(request, user, refund_rows),
        lines=lines,
        currency=request.currency,
        lines_amount=request.lines_amount,
        deduction_amount=request.deduction_amount if asked else None,
        deduction_reason=request.deduction_reason,
        fees_amount=request.fees_amount if asked else None,
        return_shipping_amount=request.return_shipping_amount if asked else None,
        postage_wallet_amount=request.postage_wallet_amount if asked else None,
        credited_amount=request.credited_amount,
        refund_amount=request.refund_amount,
        outstanding_amount=(
            refunding.outstanding(request, refund_rows) if asked else None
        ),
        refund_requested_at=request.refund_requested_at,
        refund_requested_by=(
            names.get(request.refund_requested_by_id)
            if request.refund_requested_by_id
            else None
        ),
        refunded_at=request.refunded_at,
        refunded_by=(
            names.get(request.refunded_by_id) if request.refunded_by_id else None
        ),
        iban_erased_at=request.iban_erased_at,
        refunds=[
            AdminReturnRefund(
                id=r.id,
                payment_id=r.payment_id,
                provider_code=providers.get(r.payment_id),
                kind=r.kind,
                amount=r.amount,
                status=r.status,
                created_at=r.created_at,
                processed_at=r.processed_at,
            )
            for r in refund_rows
        ],
        credit_note=(
            AdminReturnCreditNote(
                id=note.id,
                credit_note_number=note.credit_note_number,
                total_incl_tax=note.total_incl_tax,
            )
            if note is not None
            else None
        ),
        photos=[
            AdminReturnPhoto(
                id=photo.id,
                filename=photo.filename,
                mime=photo.mime,
                size=photo.size,
                created_at=photo.created_at,
            )
            for photo in photos
        ],
    )


# --- Routes -------------------------------------------------------------------


@router.get("", response_model=AdminReturnsPage)
async def list_returns(
    session: SessionDep,
    _staff: CurrentReturnsReader,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    status: ReturnStatus | None = None,
    reason: ReturnReason | None = None,
    order_id: uuid.UUID | None = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    sort_by: str = "requested_at",
    descending: bool = True,
) -> AdminReturnsPage:
    """One page of the returns, most recent request first by default.
    ``search``: return number, order number, customer e-mail or name."""
    if sort_by not in RETURN_SORTS:
        raise AppError(
            code="query.order_by_not_allowed",
            status_code=400,
            message="Sorting not allowed on this field.",
            details={"sort_by": sort_by, "allowed": sorted(RETURN_SORTS)},
        )
    filters: dict[str, Any] = {
        "status": status,
        "reason": reason,
        "search": search,
        "order_id": order_id,
    }

    def joined(statement: Any) -> Any:
        return statement.join(Order, col(Order.id) == col(ReturnRequest.order_id)).join(
            User, col(User.id) == col(ReturnRequest.user_id)
        )

    count = (
        await session.exec(
            _filters(joined(select(func.count()).select_from(ReturnRequest)), **filters)
        )
    ).one()
    sort_column = col(RETURN_SORTS[sort_by])
    statement = _filters(
        joined(select(ReturnRequest, Order, User, _units_subquery())), **filters
    ).order_by(
        sort_column.desc().nulls_last() if descending else sort_column.asc(),
        col(ReturnRequest.id),
    )
    rows = (await session.exec(statement.offset(skip).limit(limit))).all()
    return AdminReturnsPage(
        data=[_list_item(r, o, u, units) for r, o, u, units in rows],
        count=int(count),
    )


@router.get("/count", response_model=AdminReturnCounts)
async def count_returns(
    session: SessionDep, _staff: CurrentReturnsReader
) -> AdminReturnCounts:
    """Returns waiting for a decision and parcels waiting for reception."""
    rows = (
        await session.exec(
            select(col(ReturnRequest.status), func.count())
            .where(
                col(ReturnRequest.status).in_(
                    [
                        ReturnStatus.REQUESTED.value,
                        ReturnStatus.ACCEPTED.value,
                        ReturnStatus.RECEIVED.value,
                        ReturnStatus.REFUND_PENDING.value,
                    ]
                )
            )
            .group_by(col(ReturnRequest.status))
        )
    ).all()
    counts = {status: int(n) for status, n in rows}
    return AdminReturnCounts(
        requested=counts.get(ReturnStatus.REQUESTED.value, 0),
        accepted=counts.get(ReturnStatus.ACCEPTED.value, 0),
        received=counts.get(ReturnStatus.RECEIVED.value, 0),
        refund_pending=counts.get(ReturnStatus.REFUND_PENDING.value, 0),
    )


@router.get("/{return_id}", response_model=AdminReturnDetail)
async def get_return(
    return_id: uuid.UUID, session: SessionDep, staff: CurrentReturnsReader
) -> AdminReturnDetail:
    return await _detail(session, return_id, _viewer(staff))


@router.get("/{return_id}/photos/{photo_id}")
async def get_return_photo(
    return_id: uuid.UUID,
    photo_id: uuid.UUID,
    session: SessionDep,
    _staff: CurrentReturnsReader,
) -> Response:
    """Download one of the return's photos (never rendered inline)."""
    photo = await session.get(ReturnRequestPhoto, photo_id)
    if photo is None or photo.return_request_id != return_id:
        raise AppError(
            code="return.photo_not_found",
            status_code=404,
            message="File not found.",
            details={},
        )
    quoted = urllib.parse.quote(photo.filename)
    return Response(
        content=await read_photo(photo),
        media_type=photo.mime,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{files.ascii_filename(photo.filename)}"; '
                f"filename*=UTF-8''{quoted}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{return_id}/accept", response_model=AdminReturnDetail)
async def accept(
    return_id: uuid.UUID,
    body: AcceptReturnIn,
    session: SessionDep,
    staff: CurrentReturnsDecider,
) -> AdminReturnDetail:
    """Accept a requested return: the customer gets the return address, the
    instructions and who pays the shipping."""
    viewer = _viewer(staff)
    await accept_return(session, return_id, actor=staff, message=body.message)
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/reject", response_model=AdminReturnDetail)
async def reject(
    return_id: uuid.UUID,
    body: RejectReturnIn,
    session: SessionDep,
    staff: CurrentReturnsDecider,
) -> AdminReturnDetail:
    """Refuse a requested return, with the reason the customer reads. Its
    units may be asked for again."""
    viewer = _viewer(staff)
    await reject_return(session, return_id, actor=staff, reason=body.reason)
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/receive", response_model=AdminReturnDetail)
async def receive(
    return_id: uuid.UUID,
    body: ReceiveReturnIn,
    session: SessionDep,
    staff: CurrentReturnsReceiver,
) -> AdminReturnDetail:
    """Record the parcel of an accepted return: per line the units received
    and their condition. Resellable units go back to the sellable stock,
    damaged or defective ones to the after-sales place."""
    viewer = _viewer(staff)
    await receive_return(
        session,
        return_id,
        actor=staff,
        lines=[
            ReceivedLine(
                order_line_id=line.order_line_id,
                received_quantity=line.received_quantity,
                condition=line.condition,
            )
            for line in body.lines
        ],
    )
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/close", response_model=AdminReturnDetail)
async def close(
    return_id: uuid.UUID,
    body: CloseReturnIn,
    session: SessionDep,
    staff: CurrentReturnsDecider,
) -> AdminReturnDetail:
    """Close an accepted or received return without a refund (an exchange,
    a repair, a goodwill gesture)."""
    viewer = _viewer(staff)
    await close_return(session, return_id, actor=staff, note=body.note)
    return await _detail(session, return_id, viewer)


@router.patch("/{return_id}", response_model=AdminReturnDetail)
async def update_note(
    return_id: uuid.UUID,
    body: ReturnNoteIn,
    session: SessionDep,
    staff: CurrentReturnsReader,
) -> AdminReturnDetail:
    """The team's note (never shown to the customer)."""
    viewer = _viewer(staff)
    await set_staff_note(session, return_id, actor=staff, note=body.staff_note)
    return await _detail(session, return_id, viewer)


# --- Refund (lot 4) ---------------------------------------------------------------


@router.get("/{return_id}/refund-proposal", response_model=AdminRefundProposal)
async def get_refund_proposal(
    return_id: uuid.UUID, session: SessionDep, _staff: CurrentReturnsRefunder
) -> AdminRefundProposal:
    """What refunding a received return would give: per line the worth of
    the units received, the fees, what the payments can give back, how it
    would be spread, and what would stop it (error codes). Reads only."""
    request = await session.get(ReturnRequest, return_id)
    if request is None:
        raise _not_found(return_id)
    if request.status != ReturnStatus.RECEIVED.value:
        raise status_invalid(request)
    proposal = await refunding.build_refund_proposal(session, request)
    return AdminRefundProposal(
        currency=proposal.currency,
        lines=[
            AdminRefundProposalLine(
                order_line_id=line.order_line_id,
                product_name=line.product_name,
                quantity_bought=line.quantity_bought,
                received_quantity=line.received_quantity,
                condition=line.condition,
                unit_price_incl_tax=line.unit_price_incl_tax,
                amount=line.amount,
                tax_rate_pct=line.tax_rate_pct,
                source=line.source,
            )
            for line in proposal.lines
        ],
        lines_amount=proposal.lines_amount,
        whole_order_returned=proposal.whole_order_returned,
        fees_available=proposal.fees_available,
        fees_default=proposal.fees_default,
        return_shipping_allowed=proposal.return_shipping_allowed,
        refundable=proposal.refundable,
        other_refunds=proposal.other_refunds,
        invoice_available=proposal.invoice_available,
        default_total=proposal.default_total,
        payments=[
            AdminRefundPlannedPayment(
                payment_id=p.payment_id,
                provider_code=p.provider_code,
                kind=p.kind,
                amount=p.amount,
            )
            for p in proposal.payments
        ],
        sources=[
            AdminRefundPlannedPayment(
                payment_id=c.payment.id,
                provider_code=c.payment.provider_code,
                kind=c.kind,
                amount=c.remaining,
            )
            for c in proposal.candidates
            if c.remaining > 0
        ],
        balance_given_up=proposal.balance_given_up,
        balance_share_ratio=proposal.balance_share_ratio,
        blockers=list(dict.fromkeys(proposal.blockers)),
    )


@router.post("/{return_id}/refund", response_model=AdminReturnDetail)
async def refund(
    return_id: uuid.UUID,
    body: ReturnRefundIn,
    session: SessionDep,
    staff: CurrentReturnsRefunder,
) -> AdminReturnDetail:
    """Refund a received return: the amounts are frozen and spread over the
    order's payments (card and PayPal first, then the manual payments — a
    transfer to make —, then the store credit). Answers the detail even when
    a provider failed: its refund shows « failed », to retry."""
    viewer = _viewer(staff)
    deductions: dict[uuid.UUID, Decimal] = {}
    for item in body.line_deductions:
        deductions[item.order_line_id] = (
            deductions.get(item.order_line_id, Decimal("0")) + item.amount
        )
    await refunding.refund_return(
        session,
        return_id,
        actor_id=staff.id,
        line_deductions=deductions,
        deduction_reason=body.deduction_reason,
        include_fees=body.include_fees,
        return_shipping_amount=body.return_shipping_amount,
        expected_total=body.expected_total,
    )
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/refunds/retry", response_model=AdminReturnDetail)
async def retry_refund(
    return_id: uuid.UUID,
    session: SessionDep,
    staff: CurrentReturnsRefunder,
    body: RetryRefundIn | None = None,
) -> AdminReturnDetail:
    """Refund again what failed (only the outstanding amount): to the
    order's payments again, or to the customer's wallet."""
    viewer = _viewer(staff)
    await refunding.retry_refund(
        session,
        return_id,
        actor_id=staff.id,
        method=(body.method if body is not None else "original"),
    )
    return await _detail(session, return_id, viewer)


@router.post(
    "/{return_id}/refunds/{refund_id}/mark-failed", response_model=AdminReturnDetail
)
async def mark_refund_failed(
    return_id: uuid.UUID,
    refund_id: uuid.UUID,
    session: SessionDep,
    staff: CurrentReturnsRefunder,
) -> AdminReturnDetail:
    """A pending refund that never happened (checked at the provider or the
    bank): failed, its amount outstanding again."""
    viewer = _viewer(staff)
    await refunding.mark_refund_failed(session, return_id, refund_id, actor_id=staff.id)
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/refunds/confirm", response_model=AdminReturnDetail)
async def confirm_refunds(
    return_id: uuid.UUID, session: SessionDep, staff: CurrentReturnsRefunder
) -> AdminReturnDetail:
    """The refunds the provider left pending were done (PayZen back
    office): completed."""
    viewer = _viewer(staff)
    await refunding.confirm_provider_refunds(session, return_id, actor_id=staff.id)
    return await _detail(session, return_id, viewer)


@router.post("/{return_id}/refunds/confirm-transfer", response_model=AdminReturnDetail)
async def confirm_transfer(
    return_id: uuid.UUID,
    body: ConfirmTransferIn,
    session: SessionDep,
    staff: CurrentReturnsRefunder,
) -> AdminReturnDetail:
    """The team made the transfer to the customer's account: the manual
    refunds are completed, the credit note follows and the bank details are
    erased."""
    viewer = _viewer(staff)
    await refunding.confirm_transfer(
        session,
        return_id,
        actor_id=staff.id,
        transfer_reference=body.transfer_reference,
    )
    return await _detail(session, return_id, viewer)


@router.get("/{return_id}/iban", response_model=ReturnIbanOut)
async def reveal_iban(
    return_id: uuid.UUID,
    session: SessionDep,
    staff: CurrentReturnsRefunder,
    response: Response,
) -> ReturnIbanOut:
    """The customer's IBAN in clear, to make the transfer: only while a
    transfer refund of the return is pending. Each reading is audited."""
    staff_id = staff.id
    staff_email = staff.email
    revealed = await refunding.reveal_iban(session, return_id)
    request = await session.get(ReturnRequest, return_id)
    # Written and committed before the IBAN leaves, and never best-effort
    # (unlike ``audit.record``): no trace, no IBAN.
    session.add(
        AdminAuditEntry(
            event="return.iban_revealed",
            actor_id=staff_id,
            actor_email=(staff_email or None) and staff_email[:255],
            method="GET",
            path=f"/admin/returns/{return_id}/iban",
            status_code=200,
            details={
                "return_id": str(return_id),
                "number": request.number if request else None,
            },
        )
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return ReturnIbanOut(iban=revealed.iban, holder=revealed.holder)
