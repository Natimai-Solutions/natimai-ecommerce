"""Invoice issuance (M3).

An invoice is issued once a payment is captured. Issuance is idempotent (one
invoice per order) and freezes everything the document shows into
``Invoice.snapshot``.

Tax handling — the prices stored on ``OrderLine.unit_price`` are **tax
inclusive** (``calculate_sale_price`` multiplies by ``1 + tax_rate``), so the
invoice works backwards from the amount actually charged:

    HT = TTC / (1 + taux)      taxe = TTC - HT

The ventilation is computed **per rate group**, which guarantees the printed
breakdown adds up exactly to the order total the customer paid: rounding
happens once per group, and the tax is the remainder rather than a second
independent rounding.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.operator_messages import alert
from app.features.invoice.models.invoice import Invoice
from app.features.invoice.services.integrity import seal_document
from app.features.invoice.services.numbering import (
    allocate_invoice_number,
    fiscal_year_of,
)
from app.features.invoice.services.pdf import DEFAULT_LANG as INVOICE_LANG
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.payment.models.payment import Payment
from app.features.product.models.product import Product
from app.features.product.models.tax_rate import TaxRate
from app.features.product.services.pack_discounts import snapshot_name
from app.features.product.services.tax_settings import load_tax_codes
from app.features.system.legal_identity import load_legal_identity
from app.features.user.models.address import Address
from app.features.user.models.user import User
from app.utils.money import quantize_amount, split_incl_tax

logger = logging.getLogger(__name__)

_ZERO = Decimal("0.00")


class InvoiceIssuanceError(RuntimeError):
    """Raised when an invoice cannot be issued for an order."""


async def get_invoice_for_order(
    session: AsyncSession, *, order_id: uuid.UUID
) -> Invoice | None:
    """Return the invoice already issued for ``order_id``, if any."""
    result = await session.exec(select(Invoice).where(Invoice.order_id == order_id))
    return result.first()


async def _resolve_order_currency(session: AsyncSession, order: Order) -> str:
    """Currency the order was billed in.

    ``Order.currency`` is set at checkout; orders predating that column fall
    back to the currency of their payment, then to the reference currency.
    """
    if order.currency:
        return order.currency

    result = await session.exec(
        select(Payment).where(Payment.order_id == order.id).limit(1)
    )
    payment = result.first()
    if payment is not None and payment.currency:
        return str(payment.currency)
    return settings.REFERENCE_CURRENCY


async def _resolve_fees_tax_rate_pct(session: AsyncSession) -> Decimal:
    """Rate applied to shipping/payment fees for the tax breakdown.

    Falls back to 0 % when the configured code has no active rate — the
    invoice then shows the fees untaxed, which is visible on the document
    rather than silently wrong in the totals.
    """
    fees_code = (await load_tax_codes(session)).fees_code
    statement = (
        select(TaxRate)
        .where(
            TaxRate.code == fees_code,
            col(TaxRate.is_active).is_(True),
        )
        .order_by(col(TaxRate.valid_from).desc())
        .limit(1)
    )
    result = await session.exec(statement)
    tax_rate = result.first()
    if tax_rate is None:
        logger.warning(
            "No active TaxRate '%s' — invoice fees will be reported untaxed",
            fees_code,
        )
        return _ZERO
    return Decimal(str(tax_rate.rate_pct))


def _split_incl_tax(
    amount_incl: Decimal, rate_pct: Decimal, currency: str
) -> tuple[Decimal, Decimal]:
    """Split a tax-inclusive amount into ``(excl_tax, tax)`` — the shared
    rule of :func:`app.utils.money.split_incl_tax`."""
    return split_incl_tax(amount_incl, rate_pct, currency)


async def _seller_identity(session: AsyncSession) -> dict[str, str]:
    """Seller block printed on the invoice.

    Read from the back-office legal identity first, falling back to the
    ``INVOICE_SELLER_*`` environment values. Those are deployment data, not
    code: keeping a second copy in the environment is how an invoice and the
    published mentions légales end up announcing different addresses. The
    fallback only covers a deployment whose settings have not been filled in
    yet — the seed in ``initial_data`` primes them from the same variables.
    """
    legal = await load_legal_identity(session)
    identity = {
        "name": legal.get("legal_trading_name") or settings.INVOICE_SELLER_NAME,
        "address": (
            legal.get("legal_head_office_address") or settings.INVOICE_SELLER_ADDRESS
        ),
        "registration": (
            legal.get("legal_tahiti_number") or settings.INVOICE_SELLER_REGISTRATION
        ),
        "email": legal.get("legal_contact_email") or settings.INVOICE_SELLER_EMAIL,
        "phone": legal.get("legal_contact_phone") or settings.INVOICE_SELLER_PHONE,
        "legal_footer": str(
            await runtime_settings.get("invoice_legal_footer", session) or ""
        ),
    }
    missing = [key for key in ("name", "address", "registration") if not identity[key]]
    if not missing:
        return identity

    message = (
        f"Invoice seller identity incomplete ({', '.join(missing)}). A document "
        "without a trading name, an address and a registration number is not a "
        "valid accounting invoice. Fill it in the back-office (Réglages / "
        "identité légale) or set INVOICE_SELLER_* in the environment."
    )
    if settings.ENVIRONMENT == "local":
        # A dev stack has no reason to carry a real company's details.
        logger.warning("%s (tolerated in local development)", message)
        return identity

    # Fail closed. Issuing a non-compliant document is worse than not issuing
    # one: the order stays payable and invoiceable once the identity is filled,
    # whereas a bad invoice has already burned a number in a legally gap-free
    # sequence and cannot be edited or deleted.
    logger.error(message)
    await alert(
        "invoice.identity_incomplete", source="invoice", missing=", ".join(missing)
    )
    raise InvoiceIssuanceError(message)


async def _build_buyer_identity(
    session: AsyncSession, *, order: Order, user: User | None
) -> dict[str, Any]:
    """Buyer block: the billing identity chosen at checkout (a company, its
    tax id), else the account identity at the shipping address."""
    # getattr: orders built before the columns (and lightweight test orders).
    billed_at = getattr(order, "billing_address", None)
    if billed_at:
        return {
            "name": getattr(order, "billing_name", None)
            or (user.full_name if user else None)
            or "",
            "email": (user.email if user else None) or "",
            "address": billed_at,
            "tax_id": getattr(order, "billing_tax_id", None) or "",
        }
    billing_address = order.shipping_address or ""
    if not billing_address:
        # Fall back to the user's first known address (orders placed through
        # flows that do not copy the address into the order).
        result = await session.exec(
            select(Address).where(Address.user_id == order.user_id).limit(1)
        )
        address = result.first()
        if address is not None:
            billing_address = ", ".join(
                part
                for part in (
                    address.street,
                    address.postal_code,
                    address.city,
                    address.country,
                )
                if part
            )

    return {
        "name": (user.full_name if user else None) or "",
        "email": (user.email if user else None) or "",
        "address": billing_address,
    }


async def _build_lines_snapshot(
    session: AsyncSession, *, order: Order, currency: str
) -> tuple[list[dict[str, Any]], dict[str, Decimal]]:
    """Return the invoice lines and the tax-inclusive total per rate.

    Rates are keyed by their string form so the mapping survives the JSON
    round-trip in ``Invoice.snapshot``.
    """
    result = await session.exec(
        select(OrderLine)
        .where(OrderLine.order_id == order.id)
        .order_by(col(OrderLine.id))
    )
    order_lines = list(result.all())

    lines: list[dict[str, Any]] = []
    incl_by_rate: dict[str, Decimal] = {}

    for order_line in order_lines:
        product = await session.get(Product, order_line.product_id)
        tax_rate = (
            await session.get(TaxRate, order_line.tax_rate_id)
            if order_line.tax_rate_id
            else None
        )
        rate_pct = Decimal(str(tax_rate.rate_pct)) if tax_rate is not None else _ZERO

        gross_incl = quantize_amount(
            order_line.unit_price * order_line.quantity, currency
        )
        # A promo discount is carried by the line (allocated at checkout): the
        # tax base is what the customer actually paid for it.
        line_discount = quantize_amount(
            getattr(order_line, "discount_amount", None) or _ZERO, currency
        )
        line_incl = quantize_amount(gross_incl - line_discount, currency)
        excl, tax = _split_incl_tax(line_incl, rate_pct, currency)

        lines.append(
            {
                # Which order line it bills: a return credits its own lines
                # (lot 4). Invoices issued before carry no id.
                "order_line_id": str(order_line.id),
                "product_id": str(order_line.product_id),
                "description": (
                    getattr(product, "name", None) or f"Produit {order_line.product_id}"
                ),
                "reference": getattr(product, "vendor_part_number", None) or "",
                "quantity": order_line.quantity,
                "unit_price_incl_tax": str(order_line.unit_price),
                "total_incl_tax": str(gross_incl),
                "discount_amount": str(line_discount),
                "net_incl_tax": str(line_incl),
                "total_excl_tax": str(excl),
                "tax_amount": str(tax),
                "tax_rate_pct": str(rate_pct),
                "tax_label": tax_rate.label if tax_rate is not None else "",
            }
        )
        key = str(rate_pct)
        incl_by_rate[key] = incl_by_rate.get(key, _ZERO) + line_incl

    return lines, incl_by_rate


async def build_invoice_snapshot(
    session: AsyncSession, *, order: Order, user: User | None
) -> dict[str, Any]:
    """Build the immutable snapshot printed on the invoice."""
    currency = await _resolve_order_currency(session, order)
    lines, incl_by_rate = await _build_lines_snapshot(
        session, order=order, currency=currency
    )

    lines_incl_total = sum(incl_by_rate.values(), _ZERO)
    fees_rate_pct = await _resolve_fees_tax_rate_pct(session)

    # The order total is what the customer actually paid: it is authoritative.
    # Reconcile any drift between the line sum and the stored subtotal onto the
    # fees rate group so the invoice always balances against the order.
    order_discount = quantize_amount(
        getattr(order, "discount_amount", None) or _ZERO, currency
    )
    # The configurations' part of it (lot D2), never more than the total.
    pack_discount = min(
        quantize_amount(
            getattr(order, "pack_discount_amount", None) or _ZERO, currency
        ),
        order_discount,
    )
    subtotal_drift = quantize_amount(
        order.subtotal_amount - order_discount, currency
    ) - quantize_amount(lines_incl_total, currency)
    if subtotal_drift != _ZERO:
        logger.warning(
            "Order %s: line sum (%s) differs from stored subtotal (%s) — "
            "difference carried on the fees tax group so the invoice balances",
            order.id,
            lines_incl_total,
            order.subtotal_amount,
        )

    deposit_fee = Decimal(getattr(order, "deposit_fee_amount", None) or 0)
    fees_incl = quantize_amount(
        order.shipping_fee_amount
        + order.payment_fee_amount
        + deposit_fee
        + subtotal_drift,
        currency,
    )
    fees_key = str(fees_rate_pct)
    if fees_incl != _ZERO:
        incl_by_rate[fees_key] = incl_by_rate.get(fees_key, _ZERO) + fees_incl

    tax_breakdown: list[dict[str, str]] = []
    total_excl = _ZERO
    total_tax = _ZERO
    for rate_key in sorted(incl_by_rate, key=lambda value: Decimal(value)):
        incl = quantize_amount(incl_by_rate[rate_key], currency)
        if incl == _ZERO:
            continue
        excl, tax = _split_incl_tax(incl, Decimal(rate_key), currency)
        total_excl += excl
        total_tax += tax
        tax_breakdown.append(
            {
                "rate_pct": rate_key,
                "base_excl_tax": str(excl),
                "tax_amount": str(tax),
                "total_incl_tax": str(incl),
            }
        )

    total_incl = quantize_amount(total_excl + total_tax, currency)
    order_total = quantize_amount(order.total_amount, currency)
    if total_incl != order_total:
        # Should not happen (the drift above absorbs line/subtotal mismatches);
        # refuse to issue rather than print a document that does not tie out.
        raise InvoiceIssuanceError(
            f"Invoice total {total_incl} does not match order total {order_total} "
            f"for order {order.id}"
        )

    return {
        "seller": await _seller_identity(session),
        "buyer": await _build_buyer_identity(session, order=order, user=user),
        "order": {
            "id": str(order.id),
            "number": order.order_number or "",
            "delivery_type": order.delivery_type or "",
        },
        "currency": currency,
        "lines": lines,
        # Two rows: what the promo code took off, and what the configurations
        # bought whole took off (named). An invoice issued before the split
        # has only « discount », its amount the total.
        "discount": {
            "code": getattr(order, "discount_code", None) or "",
            "amount": str(order_discount - pack_discount),
        },
        "pack_discount": {
            "amount": str(pack_discount),
            "names": [
                snapshot_name(entry, INVOICE_LANG)
                for entry in (getattr(order, "pack_discounts", None) or [])
            ],
        },
        "fees": {
            "shipping_incl_tax": str(
                quantize_amount(order.shipping_fee_amount, currency)
            ),
            "payment_incl_tax": str(
                quantize_amount(order.payment_fee_amount, currency)
            ),
            "deposit_incl_tax": str(quantize_amount(deposit_fee, currency)),
            "tax_rate_pct": str(fees_rate_pct),
        },
        # A deposit order is invoiced once, at the balance: the document shows
        # the deposit already received and the balance that settled it.
        "deposit": (
            {
                "amount": str(quantize_amount(order.deposit_amount, currency)),
                "balance": str(
                    quantize_amount(order.total_amount - order.deposit_amount, currency)
                ),
            }
            if getattr(order, "payment_plan", "full") == "deposit"
            else None
        ),
        "tax_breakdown": tax_breakdown,
        "totals": {
            "excl_tax": str(total_excl),
            "tax": str(total_tax),
            "incl_tax": str(total_incl),
        },
    }


async def issue_invoice_for_order(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    issued_at: datetime | None = None,
    commit: bool = True,
) -> Invoice:
    """Issue the invoice for a paid order (idempotent).

    Returns the existing invoice when the order already has one, so a replayed
    ``payment.captured`` event never produces a duplicate accounting document.
    """
    existing = await get_invoice_for_order(session, order_id=order_id)
    if existing is not None:
        logger.info(
            "Invoice %s already issued for order %s — reusing",
            existing.invoice_number,
            order_id,
        )
        return existing

    order = await session.get(Order, order_id)
    if order is None:
        raise InvoiceIssuanceError(f"Order {order_id} not found")

    user = await session.get(User, order.user_id)
    issuance_date = issued_at or datetime.now(UTC)
    snapshot = await build_invoice_snapshot(session, order=order, user=user)

    invoice_number, sequence_number = await allocate_invoice_number(
        session, fiscal_year=fiscal_year_of(issuance_date)
    )

    totals = snapshot["totals"]
    invoice = Invoice(
        invoice_number=invoice_number,
        fiscal_year=fiscal_year_of(issuance_date),
        sequence_number=sequence_number,
        order_id=order.id,
        user_id=order.user_id,
        issued_at=issuance_date,
        currency=snapshot["currency"],
        total_excl_tax=Decimal(totals["excl_tax"]),
        total_tax=Decimal(totals["tax"]),
        total_incl_tax=Decimal(totals["incl_tax"]),
        snapshot=snapshot,
    )
    # Under the year's counter lock taken by the allocation above.
    await seal_document(session, invoice)
    session.add(invoice)

    if commit:
        await session.commit()
        await session.refresh(invoice)

    logger.info(
        "Invoice %s issued for order %s (%s %s)",
        invoice_number,
        order_id,
        totals["incl_tax"],
        snapshot["currency"],
    )
    return invoice
