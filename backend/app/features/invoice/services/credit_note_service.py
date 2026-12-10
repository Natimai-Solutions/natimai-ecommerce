"""Issue the credit note that corrects an invoice after a refund (Z2).

A refund changed a payment status and nothing else: the money went back while
the invoice stayed in the books claiming a sale that no longer held. An issued
invoice is immutable and its sequence gap-free, so the correction cannot be an
edit — it is a second document pointing at the first.

The tax split is taken **from the original invoice**, not recomputed from the
catalogue: crediting at today's rate a sale taxed at last year's would not tie
out. On a partial refund the invoice's breakdown is applied pro rata, and the
last rate group absorbs the rounding remainder so that
``excl + tax == refunded amount`` holds exactly, as it does on the invoice.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.invoice.models.credit_note import CreditNote, CreditNotePublic
from app.features.invoice.models.invoice import Invoice
from app.features.invoice.services.integrity import seal_document
from app.features.invoice.services.numbering import (
    allocate_credit_note_number,
    fiscal_year_of,
)
from app.features.payment.models.refund import Refund
from app.utils.money import quantize_amount, split_incl_tax

logger = logging.getLogger(__name__)

_ZERO = Decimal("0")


def credit_note_to_public(credit_note: CreditNote) -> CreditNotePublic:
    """API view of a credit note; references come from the frozen snapshot."""
    snapshot: dict[str, Any] = getattr(credit_note, "snapshot", None) or {}
    order_snapshot = snapshot.get("order") or {}
    invoice_snapshot = snapshot.get("invoice") or {}
    return CreditNotePublic(
        id=credit_note.id,
        credit_note_number=credit_note.credit_note_number,
        fiscal_year=credit_note.fiscal_year,
        invoice_id=credit_note.invoice_id,
        order_id=credit_note.order_id,
        issued_at=credit_note.issued_at,
        currency=credit_note.currency,
        total_excl_tax=credit_note.total_excl_tax,
        total_tax=credit_note.total_tax,
        total_incl_tax=credit_note.total_incl_tax,
        reason=credit_note.reason,
        order_number=order_snapshot.get("number") or None,
        invoice_number=invoice_snapshot.get("number") or None,
        return_number=(snapshot.get("return_request") or {}).get("number") or None,
    )


class InvoiceNotIssuedError(RuntimeError):
    """The order has no invoice *yet*: it is issued asynchronously after the
    capture, and a quick refund can overtake it (audit 2026-11)."""


class CreditNoteIssuanceError(RuntimeError):
    """Raised when a credit note cannot be issued for a refund."""


class CreditNoteDeferred(CreditNoteIssuanceError):
    """The refund belongs to a return: the return's own note credits it
    (one note per return, :func:`issue_credit_note_for_return`)."""


async def get_credit_note_for_refund(
    session: AsyncSession, *, refund_id: uuid.UUID
) -> CreditNote | None:
    """Return the credit note already issued for ``refund_id``, if any."""
    result = await session.exec(
        select(CreditNote).where(CreditNote.refund_id == refund_id)
    )
    return result.first()


async def get_credit_notes_for_order(
    session: AsyncSession, *, order_id: uuid.UUID
) -> list[CreditNote]:
    """Every credit note issued against ``order_id``, oldest first."""
    result = await session.exec(
        select(CreditNote)
        .where(CreditNote.order_id == order_id)
        .order_by(CreditNote.issued_at)  # type: ignore[arg-type]
    )
    return list(result.all())


def _prorated_breakdown(
    *,
    invoice_breakdown: list[dict[str, str]],
    invoice_total_incl: Decimal,
    credited_incl: Decimal,
    currency: str,
) -> tuple[list[dict[str, str]], Decimal, Decimal]:
    """Split ``credited_incl`` across the invoice's tax groups, pro rata.

    Returns ``(breakdown, total_excl, total_tax)``. The remainder left by
    rounding each group is carried on the last one, so the three totals always
    reconcile to the amount actually refunded.
    """
    usable = [
        row for row in invoice_breakdown if Decimal(row["total_incl_tax"]) != _ZERO
    ]
    if not usable or invoice_total_incl == _ZERO:
        raise CreditNoteIssuanceError(
            "Original invoice carries no tax breakdown to credit against"
        )

    rows: list[dict[str, str]] = []
    allocated_incl = _ZERO
    for index, row in enumerate(usable):
        is_last = index == len(usable) - 1
        if is_last:
            incl = credited_incl - allocated_incl
        else:
            share = Decimal(row["total_incl_tax"]) / invoice_total_incl
            incl = quantize_amount(credited_incl * share, currency)
        allocated_incl += incl

        excl, tax = split_incl_tax(incl, Decimal(row["rate_pct"]), currency)
        rows.append(
            {
                "rate_pct": row["rate_pct"],
                "base_excl_tax": str(excl),
                "tax_amount": str(tax),
                "total_incl_tax": str(incl),
            }
        )

    total_excl = sum((Decimal(row["base_excl_tax"]) for row in rows), _ZERO)
    total_tax = sum((Decimal(row["tax_amount"]) for row in rows), _ZERO)
    return rows, total_excl, total_tax


def build_credit_note_snapshot(
    *, invoice: Invoice, refund: Refund, breakdown: list[dict[str, str]]
) -> dict[str, Any]:
    """Freeze what the credit note prints, reusing the invoice's identities."""
    invoice_snapshot = dict(invoice.snapshot)
    return {
        "seller": invoice_snapshot.get("seller", {}),
        "buyer": invoice_snapshot.get("buyer", {}),
        "order": invoice_snapshot.get("order", {}),
        "invoice": {
            "id": str(invoice.id),
            "number": invoice.invoice_number,
            "issued_at": invoice.issued_at.isoformat(),
            "total_incl_tax": str(invoice.total_incl_tax),
        },
        "currency": invoice.currency,
        "reason": refund.reason or "",
        "tax_breakdown": breakdown,
        "is_full_refund": quantize_amount(refund.amount, invoice.currency)
        == quantize_amount(invoice.total_incl_tax, invoice.currency),
    }


async def issue_credit_note_for_refund(
    session: AsyncSession,
    *,
    refund_id: uuid.UUID,
    issued_at: datetime | None = None,
    commit: bool = True,
) -> CreditNote:
    """Issue the credit note for a completed refund (idempotent).

    Returns the existing document when the refund already has one, so a
    replayed ``payment.refunded`` never produces a second one.
    """
    existing = await get_credit_note_for_refund(session, refund_id=refund_id)
    if existing is not None:
        logger.info(
            "Credit note %s already issued for refund %s — reusing",
            existing.credit_note_number,
            refund_id,
        )
        return existing

    refund = await session.get(Refund, refund_id)
    if refund is None:
        raise CreditNoteIssuanceError(f"Refund {refund_id} not found")
    if refund.return_id is not None:
        raise CreditNoteDeferred(
            f"Refund {refund_id} belongs to return {refund.return_id}: "
            "credited by the return's note"
        )
    if refund.order_id is None:
        raise CreditNoteIssuanceError(
            f"Refund {refund_id} is not linked to an order — nothing to credit"
        )

    result = await session.exec(
        select(Invoice).where(Invoice.order_id == refund.order_id)
    )
    invoice = result.first()
    if invoice is None:
        raise InvoiceNotIssuedError(f"Order {refund.order_id} has no invoice yet")

    currency = invoice.currency
    credited_incl = quantize_amount(refund.amount, currency)
    if credited_incl <= _ZERO:
        raise CreditNoteIssuanceError(f"Refund {refund_id} has a non-positive amount")

    already_credited = sum(
        (
            note.total_incl_tax
            for note in await get_credit_notes_for_order(
                session, order_id=refund.order_id
            )
        ),
        _ZERO,
    )
    if already_credited + credited_incl > invoice.total_incl_tax:
        raise CreditNoteIssuanceError(
            f"Crediting {credited_incl} on top of {already_credited} would exceed "
            f"invoice {invoice.invoice_number} total {invoice.total_incl_tax}"
        )

    breakdown, total_excl, total_tax = _prorated_breakdown(
        invoice_breakdown=list(invoice.snapshot.get("tax_breakdown", [])),
        invoice_total_incl=invoice.total_incl_tax,
        credited_incl=credited_incl,
        currency=currency,
    )

    issuance_date = issued_at or datetime.now(UTC)
    number, sequence_number = await allocate_credit_note_number(
        session, fiscal_year=fiscal_year_of(issuance_date)
    )

    credit_note = CreditNote(
        credit_note_number=number,
        fiscal_year=fiscal_year_of(issuance_date),
        sequence_number=sequence_number,
        invoice_id=invoice.id,
        refund_id=refund.id,
        order_id=refund.order_id,
        user_id=invoice.user_id,
        issued_at=issuance_date,
        currency=currency,
        total_excl_tax=total_excl,
        total_tax=total_tax,
        total_incl_tax=credited_incl,
        reason=refund.reason,
        snapshot=build_credit_note_snapshot(
            invoice=invoice, refund=refund, breakdown=breakdown
        ),
    )
    # Under the year's counter lock taken by the allocation above.
    await seal_document(session, credit_note)
    session.add(credit_note)

    # Read what the log needs BEFORE the commit: a commit expires every loaded
    # instance, and touching `invoice` afterwards would trigger a synchronous
    # lazy-load (MissingGreenlet) in the async session.
    invoice_number = invoice.invoice_number

    if commit:
        await session.commit()
        await session.refresh(credit_note)

    logger.info(
        "Credit note %s issued for refund %s against invoice %s (%s %s)",
        number,
        refund_id,
        invoice_number,
        credited_incl,
        currency,
    )
    return credit_note


# --- One credit note per return (chantier « Retours », lot 4) -------------------


def _line_breakdown(
    groups: dict[str, Decimal], currency: str
) -> tuple[list[dict[str, str]], Decimal, Decimal]:
    """The tax breakdown of amounts already grouped by rate: each group
    split on its own rate, so ``excl + tax`` of the note equals its total
    exactly. Zero groups are left out."""
    rows: list[dict[str, str]] = []
    for key in sorted(groups, key=Decimal):
        incl = quantize_amount(groups[key], currency)
        if incl == _ZERO:
            continue
        excl, tax = split_incl_tax(incl, Decimal(key), currency)
        rows.append(
            {
                "rate_pct": key,
                "base_excl_tax": str(excl),
                "tax_amount": str(tax),
                "total_incl_tax": str(incl),
            }
        )
    total_excl = sum((Decimal(row["base_excl_tax"]) for row in rows), _ZERO)
    total_tax = sum((Decimal(row["tax_amount"]) for row in rows), _ZERO)
    return rows, total_excl, total_tax


async def return_anchor_refund(
    session: AsyncSession, return_id: uuid.UUID
) -> Refund | None:
    """The refund a return's note is keyed on: its first completed one."""
    return (
        await session.exec(
            select(Refund)
            .where(Refund.return_id == return_id, Refund.status == "completed")
            .order_by(
                col(Refund.created_at).asc().nulls_last(),
                col(Refund.id),
            )
            .limit(1)
        )
    ).first()


async def issue_credit_note_for_return(
    session: AsyncSession,
    *,
    return_id: uuid.UUID,
    issued_at: datetime | None = None,
    commit: bool = True,
) -> CreditNote | None:
    """Issue the one credit note of a refunded return (idempotent).

    A credit note corrects a sale — which goods, at which tax rate — not the
    means by which the money went back: one note per return lists its lines
    (the units received, their deduction), the fees given back on their own
    line, and the tax per line rate. Its total is what the return credits,
    without the return postage reimbursed (never invoiced). Keyed on the
    return's first completed refund. None when the return credits nothing
    (only postage reimbursed).
    """
    from app.features.order.models.order_line import OrderLine
    from app.features.product.models.product import Product
    from app.features.returns.models import (
        ReturnRequest,
        ReturnRequestLine,
        ReturnStatus,
    )
    from app.features.returns.services.refunds import _match_invoice_line, rate_key

    request = await session.get(ReturnRequest, return_id)
    if request is None:
        raise CreditNoteIssuanceError(f"Return {return_id} not found")
    if request.status != ReturnStatus.REFUNDED.value:
        raise CreditNoteIssuanceError(f"Return {request.number} is not refunded yet")
    credited = Decimal(request.credited_amount or 0)
    if credited <= _ZERO:
        return None
    anchor = await return_anchor_refund(session, request.id)
    if anchor is None:
        raise CreditNoteIssuanceError(
            f"Return {request.number} has no completed refund"
        )
    existing = await get_credit_note_for_refund(session, refund_id=anchor.id)
    if existing is not None:
        return existing

    invoice = (
        await session.exec(select(Invoice).where(Invoice.order_id == request.order_id))
    ).first()
    if invoice is None:
        raise InvoiceNotIssuedError(f"Order {request.order_id} has no invoice yet")
    currency = invoice.currency
    credited = quantize_amount(credited, currency)
    already_credited = sum(
        (
            note.total_incl_tax
            for note in await get_credit_notes_for_order(
                session, order_id=request.order_id
            )
        ),
        _ZERO,
    )
    if already_credited + credited > invoice.total_incl_tax:
        raise CreditNoteIssuanceError(
            f"Crediting {credited} on top of {already_credited} would exceed "
            f"invoice {invoice.invoice_number} total {invoice.total_incl_tax}"
        )

    rows = (
        await session.exec(
            select(ReturnRequestLine, OrderLine, Product)
            .join(OrderLine, col(OrderLine.id) == col(ReturnRequestLine.order_line_id))
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(
                col(ReturnRequestLine.return_request_id) == request.id,
                col(ReturnRequestLine.refund_amount).is_not(None),
            )
            .order_by(col(OrderLine.id))
        )
    ).all()
    groups: dict[str, Decimal] = {}
    lines: list[dict[str, Any]] = []
    invoice_lines: list[dict[str, Any]] = list(
        (invoice.snapshot or {}).get("lines") or []
    )
    for line, order_line, product in rows:
        received = int(line.received_quantity or 0)
        if received <= 0:
            continue
        # The wording of the invoice it corrects, not the catalogue's today
        # (a product renamed since); the product's only for an old invoice
        # line not matched.
        invoiced = _match_invoice_line(
            invoice_lines, order_line, product.name, currency
        )
        if invoiced is not None:
            description = str(invoiced.get("description") or product.name)
            reference = str(invoiced.get("reference") or "")
        else:
            description = product.name
            reference = getattr(product, "vendor_part_number", None) or ""
        net = quantize_amount(Decimal(line.refund_amount or 0), currency)
        deduction = quantize_amount(Decimal(line.deduction_amount or 0), currency)
        key = rate_key(Decimal(line.tax_rate_pct or 0))
        groups[key] = groups.get(key, _ZERO) + net
        excl, tax = split_incl_tax(net, Decimal(key), currency)
        lines.append(
            {
                "order_line_id": str(order_line.id),
                "description": description,
                "reference": reference,
                "quantity": received,
                "unit_price_incl_tax": str(
                    quantize_amount(Decimal(line.unit_price_incl_tax or 0), currency)
                ),
                "amount_incl_tax": str(net + deduction),
                "deduction_incl_tax": str(deduction),
                "net_incl_tax": str(net),
                "tax_rate_pct": key,
                "excl_tax": str(excl),
                "tax_amount": str(tax),
            }
        )
    fees = quantize_amount(Decimal(request.fees_amount or 0), currency)
    fees_line: dict[str, str] | None = None
    if fees > _ZERO:
        fees_rate = Decimal(
            str(((invoice.snapshot or {}).get("fees") or {}).get("tax_rate_pct") or 0)
        )
        fees_key = rate_key(fees_rate)
        groups[fees_key] = groups.get(fees_key, _ZERO) + fees
        fees_excl, fees_tax = split_incl_tax(fees, fees_rate, currency)
        fees_line = {
            "description_key": "fees",
            "net_incl_tax": str(fees),
            "tax_rate_pct": fees_key,
            "excl_tax": str(fees_excl),
            "tax_amount": str(fees_tax),
        }
    if quantize_amount(sum(groups.values(), _ZERO), currency) != credited:
        raise CreditNoteIssuanceError(
            f"Return {request.number}: lines and fees do not add up to {credited}"
        )
    breakdown, total_excl, total_tax = _line_breakdown(groups, currency)

    reason = f"Return {request.number}"
    snapshot = build_credit_note_snapshot(
        invoice=invoice, refund=anchor, breakdown=breakdown
    )
    # Every value a string, an int or a bool: the snapshot is hashed before
    # it is stored and must read back identical (integrity chain).
    snapshot.update(
        {
            "reason": reason,
            "is_full_refund": credited
            == quantize_amount(invoice.total_incl_tax, currency),
            "return_request": {
                "id": str(request.id),
                "number": request.number,
                "reason": request.reason,
            },
            "lines": lines,
            "fees_line": fees_line,
            "deduction_reason": request.deduction_reason or None,
            "breakdown_mode": "lines",
        }
    )

    issuance_date = issued_at or datetime.now(UTC)
    number, sequence_number = await allocate_credit_note_number(
        session, fiscal_year=fiscal_year_of(issuance_date)
    )
    credit_note = CreditNote(
        credit_note_number=number,
        fiscal_year=fiscal_year_of(issuance_date),
        sequence_number=sequence_number,
        invoice_id=invoice.id,
        refund_id=anchor.id,
        order_id=request.order_id,
        user_id=invoice.user_id,
        issued_at=issuance_date,
        currency=currency,
        total_excl_tax=total_excl,
        total_tax=total_tax,
        total_incl_tax=credited,
        reason=reason,
        snapshot=snapshot,
    )
    await seal_document(session, credit_note)
    session.add(credit_note)
    # Identifiers only in the log: the numbers and amounts are in the note.
    note_id, return_id, invoice_id = credit_note.id, request.id, invoice.id
    if commit:
        await session.commit()
        await session.refresh(credit_note)
    logger.info(
        "Credit note %s issued for return %s against invoice %s",
        note_id,
        return_id,
        invoice_id,
    )
    return credit_note
