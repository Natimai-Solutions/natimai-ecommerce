"""Customer-facing invoice endpoints (authenticated user — own documents only).

Phase 5a / M3: listing and PDF download of the invoices issued for the
customer's paid orders. Z2 adds the credit notes correcting them after a
refund — a customer who has been refunded is entitled to the document that
says so, not just to the money.
"""

from __future__ import annotations

import uuid
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Response
from sqlmodel import col, select

from app.api.deps import CurrentUser, SessionDep
from app.api.pagination import Pagination, fetch_page, pagination
from app.core.errors import AppError
from app.features.invoice.models.credit_note import CreditNote, CreditNotePublic
from app.features.invoice.models.invoice import (
    Invoice,
    InvoicePublic,
    InvoicesPublic,
)
from app.features.invoice.services.credit_note_service import (
    credit_note_to_public,
)
from app.features.invoice.services.pdf import (
    PdfRenderingUnavailableError,
    credit_note_pdf_filename,
    invoice_pdf_filename,
    render_credit_note_pdf,
    render_invoice_pdf,
)
from app.features.order.models.order import Order

router = APIRouter(prefix="/invoices", tags=["invoice"])


def _to_public(invoice: Invoice) -> InvoicePublic:
    """Expose an invoice, with the order number read from its snapshot."""
    order_snapshot = invoice.snapshot.get("order", {})
    return InvoicePublic(
        id=invoice.id,
        invoice_number=invoice.invoice_number,
        fiscal_year=invoice.fiscal_year,
        order_id=invoice.order_id,
        issued_at=invoice.issued_at,
        currency=invoice.currency,
        total_excl_tax=invoice.total_excl_tax,
        total_tax=invoice.total_tax,
        total_incl_tax=invoice.total_incl_tax,
        order_number=(order_snapshot.get("number") or None),
    )


async def _load_own_invoice(
    session: SessionDep, *, invoice_id: uuid.UUID, user_id: uuid.UUID
) -> Invoice:
    """Load an invoice owned by ``user_id``.

    A foreign invoice is reported as missing so ids cannot be probed.
    """
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.user_id != user_id:
        raise AppError(
            code="invoice.not_found",
            status_code=404,
            message="Invoice not found.",
            details={"invoice_id": str(invoice_id)},
        )
    return invoice


@router.get("/me", response_model=InvoicesPublic)
async def list_my_invoices(
    session: SessionDep,
    current_user: CurrentUser,
    page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
) -> InvoicesPublic:
    """List the authenticated customer's invoices, most recent first."""
    invoices, count = await fetch_page(
        session,
        select(Invoice).where(Invoice.user_id == current_user.id),
        page,
        (col(Invoice.issued_at).desc(), col(Invoice.id)),
    )
    return InvoicesPublic(
        data=[_to_public(invoice) for invoice in invoices], count=count
    )


@router.get("/me/by-order/{order_id}", response_model=InvoicePublic)
async def get_my_invoice_for_order(
    session: SessionDep,
    order_id: uuid.UUID,
    current_user: CurrentUser,
) -> InvoicePublic:
    """Return the invoice issued for one of the customer's orders."""
    order = await session.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise AppError(
            code="invoice.order_not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )

    result = await session.exec(select(Invoice).where(Invoice.order_id == order_id))
    invoice = result.first()
    if invoice is None:
        raise AppError(
            code="invoice.not_issued",
            status_code=404,
            message="No invoice has been issued for this order yet.",
            details={"order_id": str(order_id)},
        )
    return _to_public(invoice)


@router.get("/me/{invoice_id}/pdf")
async def download_my_invoice_pdf(
    session: SessionDep,
    invoice_id: uuid.UUID,
    current_user: CurrentUser,
) -> Response:
    """Download the PDF of one of the customer's invoices."""
    invoice = await _load_own_invoice(
        session, invoice_id=invoice_id, user_id=current_user.id
    )
    try:
        pdf = await anyio.to_thread.run_sync(render_invoice_pdf, invoice)
    except PdfRenderingUnavailableError as exc:
        raise AppError(
            code="invoice.pdf.unavailable",
            status_code=503,
            message="The invoice PDF is unavailable on this server.",
            details={"invoice_id": str(invoice_id)},
        ) from exc

    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{invoice_pdf_filename(invoice)}"'
            )
        },
    )


async def _load_own_credit_note(
    session: SessionDep, *, credit_note_id: uuid.UUID, user_id: uuid.UUID
) -> CreditNote:
    """Load a credit note owned by ``user_id`` (404 on a foreign one)."""
    credit_note = await session.get(CreditNote, credit_note_id)
    if credit_note is None or credit_note.user_id != user_id:
        raise AppError(
            code="credit_note.not_found",
            status_code=404,
            message="Credit note not found.",
            details={"credit_note_id": str(credit_note_id)},
        )
    return credit_note


@router.get("/me/credit-notes", response_model=list[CreditNotePublic])
async def list_my_credit_notes(
    session: SessionDep,
    current_user: CurrentUser,
    page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
) -> list[CreditNotePublic]:
    """List the authenticated customer's credit notes, most recent first."""
    statement = (
        select(CreditNote)
        .where(CreditNote.user_id == current_user.id)
        .order_by(col(CreditNote.issued_at).desc(), col(CreditNote.id))
    )
    result = await session.exec(page.apply(statement))
    return [credit_note_to_public(note) for note in result.all()]


@router.get(
    "/me/credit-notes/by-order/{order_id}", response_model=list[CreditNotePublic]
)
async def list_my_credit_notes_for_order(
    session: SessionDep,
    order_id: uuid.UUID,
    current_user: CurrentUser,
) -> list[CreditNotePublic]:
    """Credit notes issued against one of the customer's orders.

    A list, not a single document: a partial refund can be followed by another,
    each producing its own credit note.
    """
    order = await session.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise AppError(
            code="invoice.order_not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )

    result = await session.exec(
        select(CreditNote)
        .where(CreditNote.order_id == order_id)
        .order_by(col(CreditNote.issued_at).asc())
    )
    return [credit_note_to_public(note) for note in result.all()]


@router.get("/me/credit-notes/{credit_note_id}/pdf")
async def download_my_credit_note_pdf(
    session: SessionDep,
    credit_note_id: uuid.UUID,
    current_user: CurrentUser,
) -> Response:
    """Download the PDF of one of the customer's credit notes."""
    credit_note = await _load_own_credit_note(
        session, credit_note_id=credit_note_id, user_id=current_user.id
    )
    try:
        pdf = await anyio.to_thread.run_sync(render_credit_note_pdf, credit_note)
    except PdfRenderingUnavailableError as exc:
        raise AppError(
            code="credit_note.pdf.unavailable",
            status_code=503,
            message="The credit note PDF is unavailable on this server.",
            details={"credit_note_id": str(credit_note_id)},
        ) from exc

    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{credit_note_pdf_filename(credit_note)}"'
            )
        },
    )
