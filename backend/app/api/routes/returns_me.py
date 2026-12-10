"""Customer-facing returns (chantier « Retours et rétractation », lot 2).

* ``GET  /orders/me/{order_id}/returns/eligibility`` — what the return form
  offers for one order;
* ``POST /orders/me/{order_id}/returns`` — ask for a return;
* ``GET  /returns/me`` and ``GET /returns/me/{return_id}`` — follow them;
* ``POST /returns/me/{return_id}/photos`` and its download.

The signed-in customer's own orders and returns only: anyone else's reads as
missing (404, no existence oracle). The whole router is off with the module
``returns`` (404 ``module.disabled``). The IBAN is never returned in clear.
"""

from __future__ import annotations

import datetime
import urllib.parse
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import col, select

from app.api.deps import CurrentUser, SessionDep, module_required
from app.api.routes.orders_me import _my_order_or_error
from app.core import runtime_settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.core.rate_limit import hit_rate_limit
from app.features.invoice.models.credit_note import CreditNote
from app.features.messaging import attachments as files
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.payment.models.refund import Refund
from app.features.product.models.product import Product
from app.features.returns.eligibility import ReturnReason
from app.features.returns.models import (
    COMMENT_MAX,
    HOLDER_MAX,
    ReturnRequest,
    ReturnRequestLine,
    ReturnRequestPhoto,
    ReturnShippingPayer,
    ReturnStatus,
    return_shipping_payer,
)
from app.features.returns.services.photos import (
    check_photo_allowed,
    delete_photo_files,
    lock_return,
    read_photo,
    store_photo,
)
from app.features.returns.services.requests import (
    MAX_PHOTOS,
    PHOTO_REASONS,
    RequestedLine,
    create_return_request,
    declaration_preview,
    order_eligibility,
)

router = APIRouter(tags=["returns"], dependencies=[Depends(module_required("returns"))])


# --- Schemas ------------------------------------------------------------------


class ReturnEligibilityLine(BaseModel):
    order_line_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    image_url: str | None = None
    quantity: int
    #: Units already in a return that was not refused.
    already_returned: int
    #: Units that may still be asked for.
    returnable_quantity: int
    warranty_until: datetime.datetime | None = None
    #: Reason (withdrawal, defect, wrong_item) → refusal code, None when the
    #: line may be returned for it: not_returnable, already_returned,
    #: out_of_warranty.
    refusals: dict[str, str | None]


class ReturnEligibility(BaseModel):
    order_id: uuid.UUID
    order_number: str | None = None
    #: Reasons for which some line can be returned now.
    reasons: list[str]
    #: Reason → why the whole order is refused for it (closed, not_delivered,
    #: professional, no_withdrawal, expired), None when open.
    order_refusals: dict[str, str | None]
    withdrawal_deadline: datetime.datetime | None = None
    #: Paid by transfer, cheque or cash: the form asks for an IBAN.
    needs_iban: bool
    #: The sentence shown above a withdrawal (kept with the request).
    declaration_text: str
    #: Reasons whose return takes photos, and how many.
    photo_reasons: list[str]
    max_photos: int
    lines: list[ReturnEligibilityLine]


class ReturnLineIn(BaseModel):
    order_line_id: uuid.UUID
    quantity: int = Field(ge=1, le=10_000)


class ReturnRequestIn(BaseModel):
    reason: ReturnReason
    lines: list[ReturnLineIn] = Field(min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=COMMENT_MAX)
    iban: str | None = Field(default=None, max_length=60)
    iban_holder: str | None = Field(default=None, max_length=HOLDER_MAX)


class ReturnLinePublic(BaseModel):
    order_line_id: uuid.UUID
    product_id: uuid.UUID | None = None
    product_name: str
    quantity: int
    condition: str | None = None
    #: Units the team received (None before the parcel arrives).
    received_quantity: int | None = None
    #: Once the refund is decided: what this line gives back, after its
    #: deduction.
    refund_amount: Decimal | None = None
    deduction_amount: Decimal | None = None


class ReturnPhotoPublic(BaseModel):
    id: uuid.UUID
    filename: str
    mime: str
    size: int
    created_at: datetime.datetime


class ReturnRequestSummary(BaseModel):
    id: uuid.UUID
    number: str
    order_id: uuid.UUID
    order_number: str | None = None
    reason: str
    status: str
    requested_at: datetime.datetime
    decided_at: datetime.datetime | None = None
    received_at: datetime.datetime | None = None
    closed_at: datetime.datetime | None = None
    units: int = 0
    #: ``customer`` (withdrawal) or ``shop`` (defect, delivery error).
    return_shipping_paid_by: str = ReturnShippingPayer.SHOP.value
    #: Once accepted: where and how to send the parcel back (the shop's
    #: settings), and the team's message, if any.
    return_address: str | None = None
    return_instructions: str | None = None
    decision_message: str | None = None
    #: Once refused: why.
    rejection_reason: str | None = None
    #: Once closed without a refund: what was done instead.
    closing_note: str | None = None
    #: none (not decided yet) | pending (money on its way) | refunded.
    refund_state: str = "none"
    currency: str | None = None
    #: What goes back to the customer, once decided.
    refund_amount: Decimal | None = None
    deduction_amount: Decimal | None = None
    deduction_reason: str | None = None
    fees_amount: Decimal | None = None
    return_shipping_amount: Decimal | None = None
    refunded_at: datetime.datetime | None = None


class ReturnRequestDetail(ReturnRequestSummary):
    comment: str | None = None
    #: ``FR76 **** **** 1234``: the IBAN itself never leaves the server.
    iban_masked: str | None = None
    iban_holder: str | None = None
    declaration_text: str | None = None
    declared_at: datetime.datetime | None = None
    can_add_photos: bool = False
    max_photos: int = MAX_PHOTOS
    lines: list[ReturnLinePublic] = Field(default_factory=list)
    photos: list[ReturnPhotoPublic] = Field(default_factory=list)
    #: The credit note of the return, once issued (its PDF through
    #: ``/invoices/me/credit-notes/{id}/pdf``).
    credit_note_id: uuid.UUID | None = None


# --- Helpers ------------------------------------------------------------------


def _not_found(return_id: uuid.UUID) -> AppError:
    return AppError(
        code="return.not_found",
        status_code=404,
        message="Return not found.",
        details={"return_id": str(return_id)},
    )


async def _limit(key: str, *, limit: int, window_seconds: int) -> None:
    if await hit_rate_limit(key, limit=limit, window_seconds=window_seconds):
        raise AppError(
            code="return.rate_limited",
            status_code=429,
            message="Too many attempts: try again in a few minutes.",
            details={"window_seconds": window_seconds},
        )


async def _my_return_or_error(
    session: SessionDep, return_id: uuid.UUID, current_user: CurrentUser
) -> ReturnRequest:
    request = await session.get(ReturnRequest, return_id)
    if request is None or request.user_id != current_user.id:
        # Someone else's return reads like an unknown one.
        raise _not_found(return_id)
    return request


async def _order_numbers(
    session: SessionDep, order_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str | None]:
    if not order_ids:
        return {}
    rows = await session.exec(
        select(col(Order.id), col(Order.order_number)).where(
            col(Order.id).in_(order_ids)
        )
    )
    return dict(rows.all())


async def _units(
    session: SessionDep, return_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not return_ids:
        return {}
    rows = await session.exec(
        select(
            col(ReturnRequestLine.return_request_id),
            col(ReturnRequestLine.quantity),
        ).where(col(ReturnRequestLine.return_request_id).in_(return_ids))
    )
    totals: dict[uuid.UUID, int] = {}
    for return_id, quantity in rows.all():
        totals[return_id] = totals.get(return_id, 0) + int(quantity)
    return totals


@dataclass(frozen=True)
class _ReturnSettings:
    address: str | None
    instructions: str | None


async def _return_settings(session: SessionDep) -> _ReturnSettings:
    address = str(await runtime_settings.get("return_address", session) or "")
    instructions = str(await runtime_settings.get("return_instructions", session) or "")
    return _ReturnSettings(address.strip() or None, instructions.strip() or None)


def _summary(
    request: ReturnRequest,
    order_number: str | None,
    units: int,
    shop: _ReturnSettings,
) -> ReturnRequestSummary:
    # The address and the instructions matter while the parcel is expected.
    accepted = request.status == ReturnStatus.ACCEPTED.value
    asked = request.refund_amount is not None
    refund_state = (
        "refunded"
        if request.status == ReturnStatus.REFUNDED.value
        else "pending"
        if request.status == ReturnStatus.REFUND_PENDING.value
        else "none"
    )
    return ReturnRequestSummary(
        id=request.id,
        number=request.number,
        order_id=request.order_id,
        order_number=order_number,
        reason=request.reason,
        status=request.status,
        requested_at=request.requested_at,
        decided_at=request.decided_at,
        received_at=request.received_at,
        closed_at=request.closed_at,
        units=units,
        return_shipping_paid_by=return_shipping_payer(request.reason).value,
        return_address=shop.address if accepted else None,
        return_instructions=shop.instructions if accepted else None,
        decision_message=request.decision_message,
        rejection_reason=request.rejection_reason,
        closing_note=request.closing_note,
        refund_state=refund_state,
        currency=request.currency,
        refund_amount=request.refund_amount,
        deduction_amount=request.deduction_amount if asked else None,
        deduction_reason=request.deduction_reason,
        fees_amount=request.fees_amount if asked else None,
        return_shipping_amount=request.return_shipping_amount if asked else None,
        refunded_at=request.refunded_at,
    )


async def _credit_note_id(
    session: SessionDep, request: ReturnRequest
) -> uuid.UUID | None:
    if request.status != ReturnStatus.REFUNDED.value:
        return None
    refunds = select(col(Refund.id)).where(col(Refund.return_id) == request.id)
    return (
        await session.exec(
            select(col(CreditNote.id)).where(col(CreditNote.refund_id).in_(refunds))
        )
    ).first()


async def _detail(session: SessionDep, request: ReturnRequest) -> ReturnRequestDetail:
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
    order_number = (await _order_numbers(session, {request.order_id})).get(
        request.order_id
    )
    lines = [
        ReturnLinePublic(
            order_line_id=line.order_line_id,
            product_id=product.id,
            product_name=product.name,
            quantity=line.quantity,
            condition=line.condition,
            received_quantity=line.received_quantity,
            refund_amount=line.refund_amount,
            deduction_amount=(
                line.deduction_amount if line.refund_amount is not None else None
            ),
        )
        for line, _, product in line_rows
    ]
    summary = _summary(
        request,
        order_number,
        sum(line.quantity for line in lines),
        await _return_settings(session),
    )
    try:
        check_photo_allowed(request)
        can_add = len(photos) < MAX_PHOTOS
    except AppError:
        can_add = False
    return ReturnRequestDetail(
        **summary.model_dump(),
        comment=request.comment,
        iban_masked=request.iban_masked,
        iban_holder=request.iban_holder,
        declaration_text=request.declaration_text,
        declared_at=request.declared_at,
        can_add_photos=can_add,
        credit_note_id=await _credit_note_id(session, request),
        lines=lines,
        photos=[
            ReturnPhotoPublic(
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


@router.get(
    "/orders/me/{order_id}/returns/eligibility",
    response_model=ReturnEligibility,
    summary="What can be returned from one of my orders",
)
async def get_my_return_eligibility(
    order_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> ReturnEligibility:
    order = await _my_order_or_error(session, order_id, current_user)
    eligibility = await order_eligibility(session, order)
    return ReturnEligibility(
        order_id=order.id,
        order_number=order.order_number,
        reasons=eligibility.reasons,
        order_refusals=eligibility.order_refusals,
        withdrawal_deadline=eligibility.withdrawal_deadline,
        needs_iban=eligibility.needs_iban,
        declaration_text=declaration_preview(order),
        photo_reasons=sorted(PHOTO_REASONS),
        max_photos=MAX_PHOTOS,
        lines=[
            ReturnEligibilityLine(
                order_line_id=line.order_line_id,
                product_id=line.product_id,
                product_name=line.product_name,
                image_url=line.image_url,
                quantity=line.quantity,
                already_returned=line.already_returned,
                returnable_quantity=line.returnable_quantity,
                warranty_until=line.warranty_until,
                refusals=line.refusals,
            )
            for line in eligibility.lines
        ],
    )


@router.post(
    "/orders/me/{order_id}/returns",
    response_model=ReturnRequestDetail,
    status_code=201,
    summary="Ask to return articles of one of my orders",
)
async def create_my_return(
    order_id: uuid.UUID,
    body: ReturnRequestIn,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReturnRequestDetail:
    """A withdrawal, a defect or a delivery error: the team studies it and
    answers by e-mail. Nothing is refunded before the goods come back."""
    user_id = current_user.id
    await _limit(f"return-request:{user_id}", limit=10, window_seconds=3600)
    return_id = await create_return_request(
        session,
        order_id=order_id,
        user=current_user,
        reason=body.reason,
        lines=[
            RequestedLine(order_line_id=line.order_line_id, quantity=line.quantity)
            for line in body.lines
        ],
        comment=body.comment,
        iban=body.iban,
        iban_holder=body.iban_holder,
    )
    request = await session.get(ReturnRequest, return_id)
    if request is None:  # pragma: no cover - just committed
        raise _not_found(return_id)
    return await _detail(session, request)


@router.get(
    "/returns/me",
    response_model=list[ReturnRequestSummary],
    summary="My returns",
)
async def list_my_returns(
    session: SessionDep,
    current_user: CurrentUser,
    order_id: uuid.UUID | None = None,
) -> list[ReturnRequestSummary]:
    """Most recent first; ``order_id`` keeps one order's."""
    statement = select(ReturnRequest).where(
        col(ReturnRequest.user_id) == current_user.id
    )
    if order_id is not None:
        statement = statement.where(col(ReturnRequest.order_id) == order_id)
    requests = (
        await session.exec(statement.order_by(col(ReturnRequest.requested_at).desc()))
    ).all()
    numbers = await _order_numbers(session, {r.order_id for r in requests})
    units = await _units(session, [r.id for r in requests])
    shop = await _return_settings(session)
    return [
        _summary(request, numbers.get(request.order_id), units.get(request.id, 0), shop)
        for request in requests
    ]


@router.get(
    "/returns/me/{return_id}",
    response_model=ReturnRequestDetail,
    summary="One of my returns",
)
async def get_my_return(
    return_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> ReturnRequestDetail:
    request = await _my_return_or_error(session, return_id, current_user)
    return await _detail(session, request)


@router.post(
    "/returns/me/{return_id}/photos",
    response_model=ReturnRequestDetail,
    status_code=201,
    summary="Add a photo to one of my returns (defect, delivery error)",
)
async def add_my_return_photo(
    return_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
    file: Annotated[UploadFile, File()],
) -> ReturnRequestDetail:
    """A photo (JPEG, PNG, WebP, HEIC) or a PDF, while the return is being
    studied; images are stored without their metadata (GPS position…)."""
    request = await _my_return_or_error(session, return_id, current_user)
    check_photo_allowed(request)
    await _limit(f"return-photo:{current_user.id}", limit=20, window_seconds=3600)
    prepared = await files.prepare(await file.read(files.MAX_BYTES + 1))
    # The slow checks are done; lock the return and check again under the
    # lock, so parallel uploads respect the cap and a decided return
    # takes no more photos.
    locked = await lock_return(session, return_id)
    if locked is None or locked.user_id != current_user.id:
        raise _not_found(return_id)
    request = locked
    check_photo_allowed(request)
    photo = await store_photo(
        session, request, filename=file.filename, prepared=prepared, now=utcnow()
    )
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        # The file was stored before the row: do not leave it behind.
        await delete_photo_files([photo.object_key])
        raise
    await session.refresh(request)
    return await _detail(session, request)


@router.get("/returns/me/{return_id}/photos/{photo_id}")
async def get_my_return_photo(
    return_id: uuid.UUID,
    photo_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> Response:
    """Download one of the return's photos (never rendered inline)."""
    await _my_return_or_error(session, return_id, current_user)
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
