"""Refund of a received return (chantier « Retours et rétractation », lot 4).

Once the parcel is received and checked, the accountant refunds it:

* :func:`build_refund_proposal` — what the return is worth: per line the
  invoiced net of the order line (promo-code and configuration discounts
  already in it) prorated on the units received, cumulatively over the
  order's returns so that every unit back credits exactly the line; the fees
  (outbound shipping, payment and deposit fees, once per order), given back
  by default only for a withdrawal of the whole order; what the payments can
  still give back; what would stop the refund (``blockers``: error codes);
* :func:`compute_amounts` — the accountant's choices checked: a deduction
  per line (« décote », with one reason, so it lowers the right tax rate),
  the fees, the customer's return postage reimbursed (defect, delivery
  error only: it is not part of the invoice and stays off the credit note);
* :func:`refund_return` — under the return's lock, then the order's payments
  (by id; never the order row: the payment webhook locks payment then
  order), the amounts are frozen on the rows and spread over the payments:
  card and PayPal first (newest first), then the payments made by transfer,
  cheque, cash or purchase order (a transfer the team makes by hand, to the
  IBAN the customer gave: the refund waits « pending » for its
  confirmation), then the store credit (credited back to the wallet). The
  wallet and the manual refunds are written first, the provider calls last;
  one commit. A provider that fails leaves its refund « failed » and the
  return ``refund_pending`` with an outstanding amount (:func:`retry_refund`
  refunds only that);
* :func:`confirm_provider_refunds` / :func:`confirm_transfer` — the pending
  refunds of the return completed (PayZen back office, transfer made);
* :func:`sync_return_refund_state` — ``refunded`` once every refund is
  completed: the bank details are erased, ``return.refunded`` published (the
  customer's e-mail, the credit note of the whole return).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Literal

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.core.operator_messages import alert
from app.features.invoice.models.credit_note import CreditNote
from app.features.invoice.models.invoice import Invoice
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.models.refund import Refund
from app.features.payment.providers import get_provider
from app.features.payment.providers.base import PaymentProviderError
from app.features.payment.services import store_credit
from app.features.payment.services.deposit import KIND_BALANCE, PLAN_DEPOSIT
from app.features.payment.services.receipts import received_by_payment
from app.features.payment.services.refund_service import (
    _confirm_refunds,
    execute_refund,
)
from app.features.payment.services.store_credit import STORE_CREDIT_PROVIDER
from app.features.product.models.product import Product
from app.features.product.models.tax_rate import TaxRate
from app.features.returns.models import (
    ReturnRequest,
    ReturnRequestLine,
    ReturnShippingPayer,
    ReturnStatus,
    return_shipping_payer,
)
from app.features.returns.services.iban import decrypt_iban, erase_iban
from app.features.returns.services.processing import _locked, _require, _touch
from app.features.returns.services.requests import MANUAL_REFUND_PROVIDERS
from app.outbox.registry import outbox_registry
from app.utils.money import quantize_amount

logger = logging.getLogger(__name__)

EVENT_RETURN_REFUND_REQUESTED = "return.refund_requested"
EVENT_RETURN_REFUNDED = "return.refunded"

_ZERO = Decimal("0")
#: Payment statuses a refund can take money back from.
REFUNDABLE_PAYMENT_STATUSES: frozenset[str] = frozenset(
    {"Completed", "PartiallyRefunded"}
)
#: Payments a manual transfer refunds (no provider involved).
MANUAL_PROVIDERS: frozenset[str] = MANUAL_REFUND_PROVIDERS | {"po_public"}
#: Returns whose amounts are frozen (their lines and fees are taken).
_FROZEN_STATUSES = (ReturnStatus.REFUND_PENDING.value, ReturnStatus.REFUNDED.value)
#: Returns whose received units count towards « the whole order came back »:
#: a closed one (an exchange) means the customer kept goods.
_BACK_STATUSES = (ReturnStatus.RECEIVED.value, *_FROZEN_STATUSES)
#: Waiting balance payments of a deposit order, cancelled when the balance is
#: given up.
_WAITING_PAYMENT_STATUSES = frozenset({"Pending", "AwaitingValidation"})
#: Payments that collected money (the deposit share of a given-up balance).
_COLLECTED_PAYMENT_STATUSES = REFUNDABLE_PAYMENT_STATUSES | {"Refunded"}

#: What the wallet history shows the customer, in the return's language.
_WALLET_REASONS: dict[str, dict[str, str]] = {
    "refund": {
        "en": "Refund of return {number}",
        "fr": "Remboursement du retour {number}",
    },
    "postage": {
        "en": "Return postage of return {number}",
        "fr": "Frais de renvoi du retour {number}",
    },
}


def _customer_reason(kind: str, request: ReturnRequest) -> str:
    texts = _WALLET_REASONS[kind]
    locale = (request.locale or "").split("-")[0].lower()
    return texts.get(locale, texts["fr"]).format(number=request.number)


PaymentKind = Literal["provider", "manual", "store_credit"]


# --- Errors -------------------------------------------------------------------


def _error(code: str, status: int, message: str, **details: Any) -> AppError:
    return AppError(code=code, status_code=status, message=message, details=details)


def blocker_error(code: str, request: ReturnRequest) -> AppError:
    """The error raised for one of the proposal's ``blockers``."""
    details = {"return_id": str(request.id)}
    if code == "return.refund.payment_not_captured":
        return _error(
            code,
            409,
            "A payment of this order is authorised but not captured: capture "
            "it before refunding.",
            **details,
        )
    if code == "return.refund.balance_unpaid":
        return _error(
            code,
            409,
            "The balance of this deposit order is unpaid: collect it, or "
            "return the whole order, before refunding.",
            **details,
        )
    if code == "return.refund.balance_receipts":
        return _error(
            code,
            409,
            "Instalments were already received on the balance of this order: "
            "cancel them or complete the balance before refunding.",
            **details,
        )
    if code == "return.refund.iban_missing":
        return _error(
            code,
            409,
            "No bank details on this return for a refund by transfer.",
            **details,
        )
    return _error(
        "return.refund.nothing_to_refund",
        409,
        "Nothing to refund on this return.",
        **details,
    )


# --- Proposal -----------------------------------------------------------------


@dataclass(frozen=True)
class ProposedLine:
    order_line_id: uuid.UUID
    product_name: str
    reference: str
    quantity_bought: int
    received_quantity: int
    condition: str | None
    #: Invoiced net (incl. tax) of the whole order line.
    net_line_incl: Decimal
    #: Net unit price incl. tax (display).
    unit_price_incl_tax: Decimal
    #: Worth of the received units, before deduction.
    amount: Decimal
    tax_rate_pct: Decimal
    #: ``invoice`` (read from the invoice) or ``order`` (computed from the
    #: order line: no invoice yet, or an old invoice line not matched).
    source: str


@dataclass(frozen=True)
class PlannedPayment:
    payment_id: uuid.UUID
    provider_code: str
    kind: PaymentKind
    amount: Decimal


@dataclass(frozen=True)
class _Candidate:
    payment: Payment
    remaining: Decimal
    kind: PaymentKind


@dataclass
class RefundProposal:
    currency: str
    reason: str
    lines: list[ProposedLine]
    lines_amount: Decimal
    whole_order_returned: bool
    fees_available: Decimal
    fees_default: bool
    fees_tax_rate_pct: Decimal
    return_shipping_allowed: bool
    #: What the order's payments can still give back.
    refundable: Decimal
    #: Refunds of the order made outside any return (a warning for the UI).
    other_refunds: Decimal
    #: What the invoice can still credit; None without an invoice.
    invoice_available: Decimal | None
    #: Default refund amount (no deduction, default fees).
    default_total: Decimal
    payments: list[PlannedPayment]
    blockers: list[str]
    candidates: list[_Candidate] = field(default_factory=list, repr=False)
    has_iban: bool = False
    #: A deposit order whose balance is unpaid comes back whole: the balance
    #: is given up and only what was collected goes back.
    balance_given_up: bool = False
    #: Given-up balance, other returns of the order still to refund: this
    #: return gives back its share of what was collected (this ratio of its
    #: worth); the last one refunded gives back what is left. None otherwise.
    balance_share_ratio: Decimal | None = None


def _q(amount: Decimal, currency: str) -> Decimal:
    return quantize_amount(amount, currency)


def _rate(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return _ZERO


def rate_key(rate: Decimal) -> str:
    """``16`` for 16.000, ``5.5`` for 5.500: the form the invoice uses."""
    text = format(Decimal(rate).normalize(), "f")
    return text if text != "-0" else "0"


def _payment_kind(provider_code: str | None) -> PaymentKind:
    code = (provider_code or "").strip().lower()
    if code == STORE_CREDIT_PROVIDER:
        return "store_credit"
    if code in MANUAL_PROVIDERS:
        return "manual"
    return "provider"


def _match_invoice_line(
    snapshot_lines: list[dict[str, Any]],
    order_line: OrderLine,
    product_name: str,
    currency: str,
) -> dict[str, Any] | None:
    """The invoice line of ``order_line``: by id on a recent invoice, else
    the one line with the same description, quantity and prices; None when
    none or several match."""
    by_id = [
        line
        for line in snapshot_lines
        if line.get("order_line_id") == str(order_line.id)
    ]
    if by_id:
        return by_id[0]
    if any(line.get("order_line_id") for line in snapshot_lines):
        return None
    discount = _q(Decimal(order_line.discount_amount or 0), currency)
    same = [
        line
        for line in snapshot_lines
        if line.get("description") == product_name
        and int(line.get("quantity") or 0) == int(order_line.quantity)
        and _rate(line.get("unit_price_incl_tax")) == Decimal(order_line.unit_price)
        and _q(_rate(line.get("discount_amount")), currency) == discount
    ]
    return same[0] if len(same) == 1 else None


async def _order_rate(session: AsyncSession, order_line: OrderLine) -> Decimal:
    if order_line.tax_rate_id is None:
        return _ZERO
    tax_rate = await session.get(TaxRate, order_line.tax_rate_id)
    return Decimal(str(tax_rate.rate_pct)) if tax_rate is not None else _ZERO


async def _invoice(session: AsyncSession, order_id: uuid.UUID) -> Invoice | None:
    return (
        await session.exec(select(Invoice).where(col(Invoice.order_id) == order_id))
    ).first()


async def _previous_lines(
    session: AsyncSession, request: ReturnRequest
) -> dict[uuid.UUID, tuple[int, Decimal]]:
    """Order line → (units, amount before deduction) already credited by the
    order's other returns."""
    rows = (
        await session.exec(
            select(
                col(ReturnRequestLine.order_line_id),
                func.sum(func.coalesce(col(ReturnRequestLine.received_quantity), 0)),
                func.sum(
                    col(ReturnRequestLine.refund_amount)
                    + col(ReturnRequestLine.deduction_amount)
                ),
            )
            .join(
                ReturnRequest,
                col(ReturnRequest.id) == col(ReturnRequestLine.return_request_id),
            )
            .where(
                col(ReturnRequest.order_id) == request.order_id,
                col(ReturnRequest.id) != request.id,
                col(ReturnRequest.status).in_(_FROZEN_STATUSES),
                col(ReturnRequestLine.refund_amount).is_not(None),
            )
            .group_by(col(ReturnRequestLine.order_line_id))
        )
    ).all()
    return {
        line_id: (int(units or 0), Decimal(amount or 0))
        for line_id, units, amount in rows
    }


async def _units_back(
    session: AsyncSession,
    order_id: uuid.UUID,
    *,
    statuses: Sequence[str] = _BACK_STATUSES,
) -> dict[uuid.UUID, int]:
    rows = (
        await session.exec(
            select(
                col(ReturnRequestLine.order_line_id),
                func.sum(func.coalesce(col(ReturnRequestLine.received_quantity), 0)),
            )
            .join(
                ReturnRequest,
                col(ReturnRequest.id) == col(ReturnRequestLine.return_request_id),
            )
            .where(
                col(ReturnRequest.order_id) == order_id,
                col(ReturnRequest.status).in_(list(statuses)),
            )
            .group_by(col(ReturnRequestLine.order_line_id))
        )
    ).all()
    return {line_id: int(units or 0) for line_id, units in rows}


async def _balance_has_receipts(session: AsyncSession, order_id: uuid.UUID) -> bool:
    """Whether a waiting balance payment already received instalments."""
    waiting = [
        payment.id
        for payment, name in await _payments_with_status(session, order_id)
        if (getattr(payment, "kind", None) or "") == KIND_BALANCE
        and (name is None or name in _WAITING_PAYMENT_STATUSES)
    ]
    received = await received_by_payment(session, waiting)
    return any(amount > 0 for amount in received.values())


async def _collected_ratio(session: AsyncSession, order: Order) -> Decimal:
    """What the order's payments collected, as a share of its total (the
    deposit of a given-up balance), at most 1."""
    collected = sum(
        (
            Decimal(payment.amount)
            for payment, name in await _payments_with_status(session, order.id)
            if payment.is_active and name in _COLLECTED_PAYMENT_STATUSES
        ),
        _ZERO,
    )
    total = Decimal(order.total_amount or 0)
    if total <= 0:
        return Decimal(1)
    return min(Decimal(1), collected / total)


async def _fees_taken(session: AsyncSession, request: ReturnRequest) -> Decimal:
    value = (
        await session.exec(
            select(func.coalesce(func.sum(col(ReturnRequest.fees_amount)), 0)).where(
                col(ReturnRequest.order_id) == request.order_id,
                col(ReturnRequest.id) != request.id,
                col(ReturnRequest.status).in_(_FROZEN_STATUSES),
            )
        )
    ).one()
    return Decimal(value or 0)


async def _payments_with_status(
    session: AsyncSession, order_id: uuid.UUID
) -> list[tuple[Payment, str | None]]:
    rows = (
        await session.exec(
            select(Payment, PaymentStatus.name)
            .join(
                PaymentStatus,
                col(Payment.payment_status_id) == col(PaymentStatus.id),
                isouter=True,
            )
            .where(col(Payment.order_id) == order_id)
            .order_by(col(Payment.id))
        )
    ).all()
    return [(payment, name) for payment, name in rows]


async def _refunded_by_payment(
    session: AsyncSession, payment_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    if not payment_ids:
        return {}
    rows = (
        await session.exec(
            select(col(Refund.payment_id), func.sum(col(Refund.amount)))
            .where(
                col(Refund.payment_id).in_(list(payment_ids)),
                col(Refund.status) != "failed",
                col(Refund.is_active).is_(True),
            )
            .group_by(col(Refund.payment_id))
        )
    ).all()
    return {payment_id: Decimal(total or 0) for payment_id, total in rows}


def _sort_key(candidate: _Candidate) -> tuple[int, float, str]:
    group = {"provider": 0, "manual": 1, "store_credit": 2}[candidate.kind]
    created = candidate.payment.created_at
    # Newest first within a group; the id breaks ties (stable).
    stamp = -created.timestamp() if created is not None else 0.0
    return group, stamp, str(candidate.payment.id)


async def _candidates(
    session: AsyncSession, order: Order
) -> tuple[list[_Candidate], list[str]]:
    """The payments a refund can draw on, in allocation order, and the
    blockers they raise."""
    rows = await _payments_with_status(session, order.id)
    blockers: list[str] = []
    if any(name == "Authorized" and p.is_active for p, name in rows):
        blockers.append("return.refund.payment_not_captured")
    usable = [
        payment
        for payment, name in rows
        if name in REFUNDABLE_PAYMENT_STATUSES and payment.is_active
    ]
    refunded = await _refunded_by_payment(session, [p.id for p in usable])
    currency = order.currency or settings.REFERENCE_CURRENCY
    candidates = [
        _Candidate(
            payment=payment,
            remaining=_q(
                Decimal(payment.amount) - refunded.get(payment.id, _ZERO), currency
            ),
            kind=_payment_kind(payment.provider_code),
        )
        for payment in usable
    ]
    candidates = [c for c in candidates if c.remaining > 0]
    candidates.sort(key=_sort_key)
    return candidates, blockers


def plan_allocation(
    candidates: Sequence[_Candidate], amount: Decimal
) -> list[PlannedPayment]:
    """Spread ``amount`` over the payments, in their order (see the module
    docstring); each takes what it can still give back."""
    planned: list[PlannedPayment] = []
    left = amount
    for candidate in candidates:
        if left <= 0:
            break
        take = min(left, candidate.remaining)
        if take <= 0:
            continue
        planned.append(
            PlannedPayment(
                payment_id=candidate.payment.id,
                provider_code=candidate.payment.provider_code,
                kind=candidate.kind,
                amount=take,
            )
        )
        left -= take
    return planned


async def _other_refunds(session: AsyncSession, order_id: uuid.UUID) -> Decimal:
    value = (
        await session.exec(
            select(func.coalesce(func.sum(col(Refund.amount)), 0)).where(
                col(Refund.order_id) == order_id,
                col(Refund.return_id).is_(None),
                col(Refund.status) != "failed",
            )
        )
    ).one()
    return Decimal(value or 0)


async def _invoice_available(
    session: AsyncSession, request: ReturnRequest, invoice: Invoice
) -> Decimal:
    """What the invoice can still credit: its total, less the notes issued
    and the other returns of the order whose note is still to come."""
    issued = (
        await session.exec(
            select(func.coalesce(func.sum(col(CreditNote.total_incl_tax)), 0)).where(
                col(CreditNote.order_id) == request.order_id
            )
        )
    ).one()
    credited_refunds = select(col(CreditNote.refund_id))
    noted_returns = select(col(Refund.return_id)).where(
        col(Refund.id).in_(credited_refunds), col(Refund.return_id).is_not(None)
    )
    coming = (
        await session.exec(
            select(
                func.coalesce(func.sum(col(ReturnRequest.credited_amount)), 0)
            ).where(
                col(ReturnRequest.order_id) == request.order_id,
                col(ReturnRequest.id) != request.id,
                col(ReturnRequest.status).in_(_FROZEN_STATUSES),
                col(ReturnRequest.id).not_in(noted_returns),
            )
        )
    ).one()
    return Decimal(invoice.total_incl_tax) - Decimal(issued or 0) - Decimal(coming or 0)


async def _fees_rate(session: AsyncSession, invoice: Invoice | None) -> Decimal:
    if invoice is not None:
        fees = (invoice.snapshot or {}).get("fees") or {}
        if fees.get("tax_rate_pct") is not None:
            return _rate(fees.get("tax_rate_pct"))
    from app.features.invoice.services.invoice_service import (
        _resolve_fees_tax_rate_pct,
    )

    return await _resolve_fees_tax_rate_pct(session)


async def build_refund_proposal(
    session: AsyncSession, request: ReturnRequest
) -> RefundProposal:
    """What refunding ``request`` would give (see the module docstring).
    Reads only; the caller holds the locks when it acts on it."""
    order = await session.get(Order, request.order_id)
    if order is None:  # pragma: no cover - FK
        raise blocker_error("return.refund.nothing_to_refund", request)
    invoice = await _invoice(session, order.id)
    currency = (
        (invoice.currency if invoice is not None else None)
        or order.currency
        or settings.REFERENCE_CURRENCY
    )
    snapshot_lines: list[dict[str, Any]] = list(
        ((invoice.snapshot or {}).get("lines") or []) if invoice is not None else []
    )

    rows = (
        await session.exec(
            select(ReturnRequestLine, OrderLine, Product)
            .join(OrderLine, col(OrderLine.id) == col(ReturnRequestLine.order_line_id))
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(col(ReturnRequestLine.return_request_id) == request.id)
            .order_by(col(OrderLine.id))
        )
    ).all()
    previous = await _previous_lines(session, request)
    lines: list[ProposedLine] = []
    for line, order_line, product in rows:
        received = int(line.received_quantity or 0)
        if received <= 0:
            continue
        bought = int(order_line.quantity)
        matched = (
            _match_invoice_line(snapshot_lines, order_line, product.name, currency)
            if invoice is not None
            else None
        )
        if matched is not None:
            net = _q(_rate(matched.get("net_incl_tax")), currency)
            rate = _rate(matched.get("tax_rate_pct"))
            source = "invoice"
        else:
            net = _q(
                _q(Decimal(order_line.unit_price) * bought, currency)
                - _q(Decimal(order_line.discount_amount or 0), currency),
                currency,
            )
            rate = await _order_rate(session, order_line)
            source = "order"
        units_before, amount_before = previous.get(order_line.id, (0, _ZERO))
        units_after = min(units_before + received, bought)
        # Cumulative proration: once every unit is back the line credits
        # exactly its net, whatever the number of returns.
        amount = _q(net * units_after / bought, currency) - amount_before
        amount = max(amount, _ZERO)
        lines.append(
            ProposedLine(
                order_line_id=order_line.id,
                product_name=product.name,
                reference=getattr(product, "vendor_part_number", None) or "",
                quantity_bought=bought,
                received_quantity=received,
                condition=line.condition,
                net_line_incl=net,
                unit_price_incl_tax=_q(net / bought, currency),
                amount=amount,
                tax_rate_pct=rate,
                source=source,
            )
        )
    lines_amount = sum((line.amount for line in lines), _ZERO)

    # Fees: once per order, the whole of what is left.
    if invoice is not None:
        fees = (invoice.snapshot or {}).get("fees") or {}
        fees_total = sum(
            (
                _rate(fees.get(key))
                for key in ("shipping_incl_tax", "payment_incl_tax", "deposit_incl_tax")
            ),
            _ZERO,
        )
    else:
        fees_total = (
            Decimal(order.shipping_fee_amount or 0)
            + Decimal(order.payment_fee_amount or 0)
            + Decimal(order.deposit_fee_amount or 0)
        )
    fees_total = _q(fees_total, currency)
    fees_available = max(_ZERO, fees_total - await _fees_taken(session, request))

    order_lines = (
        await session.exec(select(OrderLine).where(col(OrderLine.order_id) == order.id))
    ).all()
    back = await _units_back(session, order.id)
    whole = bool(order_lines) and all(
        back.get(ol.id, 0) >= int(ol.quantity) for ol in order_lines
    )
    fees_default = whole and request.reason == "withdrawal" and fees_available > 0
    shop_pays = return_shipping_payer(request.reason) is ReturnShippingPayer.SHOP

    candidates, blockers = await _candidates(session, order)
    balance_open = order.payment_plan == PLAN_DEPOSIT and order.balance_paid_at is None
    balance_unpaid = balance_open and order.balance_cancelled_at is None
    if balance_unpaid and not whole:
        blockers.append("return.refund.balance_unpaid")
    given_up = balance_open and (order.balance_cancelled_at is not None or whole)
    if balance_unpaid and whole and await _balance_has_receipts(session, order.id):
        # Money already received on the balance would be stranded on a
        # cancelled payment.
        blockers.append("return.refund.balance_receipts")
    refundable = sum((c.remaining for c in candidates), _ZERO)
    share_ratio: Decimal | None = None
    if given_up:
        # Every unit back must be in this return or in a refunded one for
        # this return to give back what is left of the deposit; otherwise it
        # gives back its share, and the last return the rest (so that each
        # return's deduction is taken on its own goods).
        settled = await _units_back(session, order.id, statuses=_FROZEN_STATUSES)
        for line, _order_line, _product in rows:
            settled[line.order_line_id] = settled.get(line.order_line_id, 0) + int(
                line.received_quantity or 0
            )
        last = all(settled.get(ol.id, 0) >= int(ol.quantity) for ol in order_lines)
        if not last:
            share_ratio = await _collected_ratio(session, order)
    fees_given = fees_available if fees_default else _ZERO
    default_total = lines_amount + fees_given
    if given_up:
        # Only the deposit was collected: it goes back, less what the shop
        # keeps (the fees when they are not given back).
        default_total = (
            max(_ZERO, refundable - (fees_available - fees_given))
            if share_ratio is None
            else min(
                refundable, _q((lines_amount + fees_given) * share_ratio, currency)
            )
        )
    planned = plan_allocation(candidates, min(default_total, refundable))
    has_iban = bool(request.iban_encrypted)
    if not has_iban and any(
        p.kind == "manual" and p.provider_code in MANUAL_REFUND_PROVIDERS
        for p in planned
    ):
        blockers.append("return.refund.iban_missing")
    if lines_amount <= 0 and not fees_default:
        blockers.append("return.refund.nothing_to_refund")

    return RefundProposal(
        currency=currency,
        reason=request.reason,
        lines=lines,
        lines_amount=lines_amount,
        whole_order_returned=whole,
        fees_available=fees_available,
        fees_default=fees_default,
        fees_tax_rate_pct=await _fees_rate(session, invoice),
        return_shipping_allowed=shop_pays,
        refundable=refundable,
        other_refunds=await _other_refunds(session, order.id),
        invoice_available=(
            await _invoice_available(session, request, invoice)
            if invoice is not None
            else None
        ),
        default_total=default_total,
        payments=planned,
        blockers=blockers,
        candidates=candidates,
        has_iban=has_iban,
        balance_given_up=given_up,
        balance_share_ratio=share_ratio,
    )


# --- The accountant's choices ---------------------------------------------------


@dataclass(frozen=True)
class ComputedLine:
    line: ProposedLine
    deduction: Decimal
    refund_amount: Decimal


@dataclass(frozen=True)
class ComputedRefund:
    lines: list[ComputedLine]
    lines_amount: Decimal
    deduction: Decimal
    deduction_reason: str | None
    fees: Decimal
    return_shipping: Decimal
    #: What the credit note credits.
    credited: Decimal
    #: What goes back to the customer.
    refund_amount: Decimal
    #: The part of the return postage the payments cannot give back any
    #: more: credited to the customer's wallet.
    postage_to_wallet: Decimal = _ZERO


def compute_amounts(
    proposal: RefundProposal,
    request: ReturnRequest,
    *,
    line_deductions: Mapping[uuid.UUID, Decimal],
    deduction_reason: str | None,
    include_fees: bool | None,
    return_shipping_amount: Decimal,
) -> ComputedRefund:
    """Check the accountant's choices against the proposal; the amounts."""
    currency = proposal.currency
    details = {"return_id": str(request.id)}
    by_id = {line.order_line_id: line for line in proposal.lines}
    for line_id, amount in line_deductions.items():
        line = by_id.get(line_id)
        if line is None or amount < 0 or _q(amount, currency) > line.amount:
            raise _error(
                "return.refund.deduction_invalid",
                422,
                "A deduction must be between 0 and the amount of its line.",
                order_line_id=str(line_id),
                **details,
            )
    computed = [
        ComputedLine(
            line=line,
            deduction=_q(line_deductions.get(line.order_line_id, _ZERO), currency),
            refund_amount=line.amount
            - _q(line_deductions.get(line.order_line_id, _ZERO), currency),
        )
        for line in proposal.lines
    ]
    deduction = sum((c.deduction for c in computed), _ZERO)
    reason = (deduction_reason or "").strip() or None
    if deduction > 0 and reason is None:
        raise _error(
            "return.refund.deduction_reason_required",
            422,
            "Give the reason for the deduction.",
            **details,
        )
    if deduction == 0:
        reason = None

    if include_fees is None:
        fees = proposal.fees_available if proposal.fees_default else _ZERO
    elif include_fees:
        if proposal.fees_available <= 0:
            raise _error(
                "return.refund.fees_unavailable",
                409,
                "The shipping and payment fees of this order were already refunded.",
                **details,
            )
        fees = proposal.fees_available
    else:
        fees = _ZERO

    shipping = _q(return_shipping_amount, currency)
    if shipping < 0 or (shipping > 0 and not proposal.return_shipping_allowed):
        raise _error(
            "return.refund.return_shipping_refused",
            422,
            "Return shipping is paid by the customer for a withdrawal.",
            **details,
        )

    credited = proposal.lines_amount - deduction + fees
    # What the payments give back for the goods and the fees; the return
    # postage comes on top.
    goods = credited
    if proposal.balance_given_up:
        # Only the deposit was collected (the balance is given up): it goes
        # back less what the shop keeps — the deduction, the fees not given
        # back. No invoice exists yet, hence no credit note.
        if proposal.balance_share_ratio is None:
            kept = deduction + (proposal.fees_available - fees)
            goods = max(_ZERO, proposal.refundable - kept)
        else:
            share = _q(
                (proposal.lines_amount + fees) * proposal.balance_share_ratio,
                currency,
            )
            goods = max(_ZERO, share - deduction)
        goods = min(goods, proposal.refundable)
    total = goods + shipping
    if total <= 0:
        raise blocker_error("return.refund.nothing_to_refund", request)
    if goods > proposal.refundable:
        raise _error(
            "return.refund.exceeds_refundable",
            409,
            "The refund ({requested}) exceeds what can still be refunded on "
            "this order ({refundable}).",
            requested=str(goods),
            refundable=str(proposal.refundable),
            **details,
        )
    # The shop pays the return postage (defect, delivery error) even when
    # the payments have nothing left to give back: that part goes to the
    # wallet (it is no refund of the sale and stays off the credit note).
    postage_to_wallet = max(_ZERO, total - proposal.refundable)
    if proposal.invoice_available is not None and credited > proposal.invoice_available:
        raise _error(
            "return.refund.exceeds_invoice",
            409,
            "The credited amount ({requested}) exceeds what the invoice can "
            "still credit ({available}).",
            requested=str(credited),
            available=str(max(proposal.invoice_available, _ZERO)),
            **details,
        )
    return ComputedRefund(
        lines=computed,
        lines_amount=proposal.lines_amount,
        deduction=deduction,
        deduction_reason=reason,
        fees=fees,
        return_shipping=shipping,
        credited=credited,
        refund_amount=total,
        postage_to_wallet=postage_to_wallet,
    )


# --- Locks and helpers ----------------------------------------------------------


async def _lock_payments(session: AsyncSession, order_id: uuid.UUID) -> list[Payment]:
    """Every payment of the order, locked in id order (the order row is never
    locked here: see the module docstring)."""
    return list(
        (
            await session.exec(
                select(Payment)
                .where(col(Payment.order_id) == order_id)
                .order_by(col(Payment.id))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )


async def return_refunds(
    session: AsyncSession, return_id: uuid.UUID, *, lock: bool = False
) -> list[Refund]:
    """The refunds of a return, oldest first."""
    statement = (
        select(Refund)
        .where(col(Refund.return_id) == return_id)
        .order_by(col(Refund.created_at).asc().nulls_last(), col(Refund.id))
    )
    if lock:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    return list((await session.exec(statement)).all())


def outstanding(request: ReturnRequest, refunds: Sequence[Refund]) -> Decimal:
    """What is still to refund: the frozen total less every refund that is
    not failed (completed, pending or under way)."""
    if request.refund_amount is None:
        return _ZERO
    done = sum((r.amount for r in refunds if r.status != "failed"), _ZERO)
    return _by_refunds(request) - done


def _by_refunds(request: ReturnRequest) -> Decimal:
    """What the return's refunds must give back: the frozen total less the
    postage credited to the wallet directly."""
    return Decimal(request.refund_amount or 0) - Decimal(
        request.postage_wallet_amount or 0
    )


async def _publish(
    session: AsyncSession,
    event_type: str,
    request: ReturnRequest,
    actor_id: uuid.UUID | None,
    **extra: object,
) -> None:
    order_number = (
        await session.exec(
            select(col(Order.order_number)).where(col(Order.id) == request.order_id)
        )
    ).first()
    await outbox_registry.publish(
        session=session,
        event_type=event_type,
        payload={
            "return_id": str(request.id),
            "return_number": request.number,
            "order_id": str(request.order_id),
            "order_number": order_number,
            "user_id": str(request.user_id),
            "status": request.status,
            "actor_id": str(actor_id) if actor_id else None,
            **extra,
        },
    )


def _amounts_payload(request: ReturnRequest) -> dict[str, str | None]:
    def text(value: Decimal | None) -> str | None:
        return str(value) if value is not None else None

    return {
        "currency": request.currency,
        "refund_amount": text(request.refund_amount),
        "credited_amount": text(request.credited_amount),
        "lines_amount": text(request.lines_amount),
        "deduction_amount": text(request.deduction_amount),
        "fees_amount": text(request.fees_amount),
        "return_shipping_amount": text(request.return_shipping_amount),
        "postage_wallet_amount": text(request.postage_wallet_amount),
    }


async def sync_return_refund_state(
    session: AsyncSession,
    request: ReturnRequest,
    *,
    actor_id: uuid.UUID | None,
    now: datetime | None = None,
) -> bool:
    """Move a return whose refund was asked to ``refunded`` once every
    refund is completed and covers the frozen total; ``refund_pending``
    otherwise. The caller holds the return's lock. Erases the bank details
    and publishes ``return.refunded`` when it completes. Returns whether it
    did. No commit."""
    if request.refund_amount is None or request.status not in (
        ReturnStatus.RECEIVED.value,
        ReturnStatus.REFUND_PENDING.value,
    ):
        return False
    moment = now or utcnow()
    refunds = await return_refunds(session, request.id)
    completed = sum((r.amount for r in refunds if r.status == "completed"), _ZERO)
    waiting = any(r.status in ("pending", "processing") for r in refunds)
    if (
        not waiting
        and request.refund_amount is not None
        and completed >= _by_refunds(request)
    ):
        iban_masked = request.iban_masked
        kinds = sorted({r.kind for r in refunds if r.status == "completed"})
        request.status = ReturnStatus.REFUNDED.value
        request.refunded_at = moment
        request.refunded_by_id = actor_id
        # The transfer is made: the account is no longer needed.
        erase_iban(request, moment)
        if actor_id is not None:
            _touch(request, actor_id, moment)
        session.add(request)
        await _publish(
            session,
            EVENT_RETURN_REFUNDED,
            request,
            actor_id,
            refund_kinds=kinds,
            iban_masked=iban_masked,
            **_amounts_payload(request),
        )
        return True
    if request.status != ReturnStatus.REFUND_PENDING.value:
        request.status = ReturnStatus.REFUND_PENDING.value
        session.add(request)
    return False


async def _cancel_balance(
    session: AsyncSession,
    order_id: uuid.UUID,
    payments: Sequence[Payment],
    now: datetime,
) -> None:
    """The whole deposit order came back before its balance was paid: the
    balance is given up (never asked again) and the balance payments still
    waiting are cancelled. The payments are already locked; the order row is
    updated last, never locked first."""
    statuses = {
        p.id: name for p, name in await _payments_with_status(session, order_id)
    }
    cancelled = await crud_payment_status.get_by_name(session, name="Cancelled")
    if cancelled is None:
        cancelled = PaymentStatus(
            name="Cancelled", description="Order cancelled before any payment"
        )
        session.add(cancelled)
        await session.flush()
    for payment in payments:
        status_name = statuses.get(payment.id)
        if (getattr(payment, "kind", None) or "") == KIND_BALANCE and (
            status_name is None or status_name in _WAITING_PAYMENT_STATUSES
        ):
            payment.payment_status_id = cancelled.id
            session.add(payment)
    order = await session.get(Order, order_id)
    if order is not None and order.balance_cancelled_at is None:
        order.balance_cancelled_at = now
        session.add(order)


@dataclass(frozen=True)
class RefundLine:
    refund_id: uuid.UUID
    payment_id: uuid.UUID
    kind: str
    amount: Decimal
    status: str


@dataclass(frozen=True)
class RefundReturnOutcome:
    status: str
    refunds: list[RefundLine]

    @property
    def failed(self) -> list[RefundLine]:
        return [r for r in self.refunds if r.status == "failed"]


async def _run_allocation(
    session: AsyncSession,
    request: ReturnRequest,
    *,
    planned: Sequence[PlannedPayment],
    payments: Mapping[uuid.UUID, Payment],
    actor_id: uuid.UUID,
    now: datetime,
) -> list[RefundLine]:
    """Refund each planned payment: the wallet and the manual transfers
    first (nothing leaves the shop), the provider calls last. Every provider
    is resolved before any call, and a provider call never raises (see
    :func:`execute_refund`): money that moved on one payment is never rolled
    back by the next one."""
    order = {"store_credit": 0, "manual": 1, "provider": 2}
    for plan in planned:
        if plan.kind != "provider":
            continue
        try:
            get_provider(payments[plan.payment_id].provider_code)
        except PaymentProviderError as exc:
            raise _error(
                "refund.provider_unknown",
                400,
                "Unknown payment provider.",
                provider_code=plan.provider_code,
            ) from exc
    done: list[RefundLine] = []
    reason = _customer_reason("refund", request)
    return_id = request.id
    for plan in sorted(planned, key=lambda p: order[p.kind]):
        mode: Literal["provider", "manual_pending", "store_credit"] = (
            "store_credit"
            if plan.kind == "store_credit"
            else "manual_pending"
            if plan.kind == "manual"
            else "provider"
        )
        refund = await execute_refund(
            session,
            payment=payments[plan.payment_id],
            actor_id=actor_id,
            amount=plan.amount,
            reason=reason,
            return_id=return_id,
            mode=mode,
            locked=True,
            now=now,
        )
        done.append(
            RefundLine(
                refund_id=refund.id,
                payment_id=plan.payment_id,
                kind=refund.kind,
                amount=refund.amount,
                status=refund.status,
            )
        )
    return done


async def _alert_failed(
    request_number: str, order_number: str | None, failed: Sequence[RefundLine]
) -> None:
    for line in failed:
        await alert(
            "returns.refund_failed",
            source="returns",
            number=request_number,
            order=order_number or "—",
            payment=str(line.payment_id),
            amount=str(line.amount),
        )


async def _order_number(session: AsyncSession, order_id: uuid.UUID) -> str | None:
    return (
        await session.exec(
            select(col(Order.order_number)).where(col(Order.id) == order_id)
        )
    ).first()


# --- Actions ------------------------------------------------------------------


async def refund_return(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    line_deductions: Mapping[uuid.UUID, Decimal],
    deduction_reason: str | None,
    include_fees: bool | None,
    return_shipping_amount: Decimal,
    expected_total: Decimal | None = None,
    now: datetime | None = None,
) -> RefundReturnOutcome:
    """Refund a received return (see the module docstring). Commits once;
    alerts the operator after the commit when a provider failed."""
    moment = now or utcnow()
    request = await _locked(session, return_id)
    # The guard against a second refund: a concurrent one waited on the row
    # lock and now reads ``refund_pending`` or ``refunded``.
    _require(request, ReturnStatus.RECEIVED.value)
    payments = {p.id: p for p in await _lock_payments(session, request.order_id)}

    proposal = await build_refund_proposal(session, request)
    for code in proposal.blockers:
        if code != "return.refund.iban_missing":
            raise blocker_error(code, request)
    computed = compute_amounts(
        proposal,
        request,
        line_deductions=line_deductions,
        deduction_reason=deduction_reason,
        include_fees=include_fees,
        return_shipping_amount=return_shipping_amount,
    )
    if expected_total is not None and _q(expected_total, proposal.currency) != (
        computed.refund_amount
    ):
        raise _error(
            "return.refund.proposal_changed",
            409,
            "The refund changed since it was displayed: check it again.",
            return_id=str(request.id),
            expected=str(expected_total),
            computed=str(computed.refund_amount),
        )
    planned = plan_allocation(
        proposal.candidates, computed.refund_amount - computed.postage_to_wallet
    )
    if not proposal.has_iban and any(
        p.kind == "manual" and p.provider_code in MANUAL_REFUND_PROVIDERS
        for p in planned
    ):
        raise blocker_error("return.refund.iban_missing", request)

    # Freeze the amounts.
    rows = {
        line.order_line_id: line
        for line in (
            await session.exec(
                select(ReturnRequestLine).where(
                    col(ReturnRequestLine.return_request_id) == request.id
                )
            )
        ).all()
    }
    for item in computed.lines:
        row = rows[item.line.order_line_id]
        row.refund_amount = item.refund_amount
        row.deduction_amount = item.deduction
        row.unit_price_incl_tax = item.line.unit_price_incl_tax
        row.tax_rate_pct = item.line.tax_rate_pct
        session.add(row)
    request.currency = proposal.currency
    request.lines_amount = computed.lines_amount
    request.deduction_amount = computed.deduction
    request.deduction_reason = computed.deduction_reason
    request.fees_amount = computed.fees
    request.return_shipping_amount = computed.return_shipping
    request.credited_amount = computed.credited
    request.refund_amount = computed.refund_amount
    request.postage_wallet_amount = computed.postage_to_wallet
    request.refund_requested_at = moment
    request.refund_requested_by_id = actor_id
    request.status = ReturnStatus.REFUND_PENDING.value
    _touch(request, actor_id, moment)
    session.add(request)

    order = await session.get(Order, request.order_id)
    if (
        order is not None
        and order.payment_plan == PLAN_DEPOSIT
        and order.balance_paid_at is None
        and proposal.whole_order_returned
    ):
        await _cancel_balance(session, order.id, list(payments.values()), moment)
    await session.flush()

    if computed.postage_to_wallet > 0:
        # The return postage the payments cannot give back any more: to the
        # wallet at once, no payment refunded (it was never paid to the shop).
        await store_credit.grant(
            session,
            user_id=request.user_id,
            amount=computed.postage_to_wallet,
            reason=_customer_reason("postage", request),
            currency=proposal.currency,
            order_id=request.order_id,
            admin=SimpleNamespace(id=actor_id),
        )
    lines = await _run_allocation(
        session,
        request,
        planned=planned,
        payments=payments,
        actor_id=actor_id,
        now=moment,
    )
    await sync_return_refund_state(session, request, actor_id=actor_id, now=moment)
    await _publish(
        session,
        EVENT_RETURN_REFUND_REQUESTED,
        request,
        actor_id,
        **_amounts_payload(request),
    )
    status = request.status
    number = request.number
    order_number = await _order_number(session, request.order_id)
    await session.commit()
    outcome = RefundReturnOutcome(status=status, refunds=lines)
    if outcome.failed:
        await _alert_failed(number, order_number, outcome.failed)
    return outcome


RetryMethod = Literal["original", "store_credit"]


async def retry_refund(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    method: RetryMethod = "original",
    now: datetime | None = None,
) -> RefundReturnOutcome:
    """Refund again what failed: only the outstanding amount, computed under
    the locks from the refunds recorded (never the proposal again), so what
    already went back is never refunded twice. ``method``: ``original``
    spreads it over the payments again (card first); ``store_credit``
    credits it to the customer's wallet instead (a card or a PayPal account
    that can no longer be refunded), drawn on the same payments. Commits."""
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.REFUND_PENDING.value)
    payments = {p.id: p for p in await _lock_payments(session, request.order_id)}
    refunds = await return_refunds(session, request.id, lock=True)
    left = outstanding(request, refunds)
    if left <= 0:
        raise _error(
            "return.refund.nothing_outstanding",
            409,
            "Every refund of this return is done or under way.",
            return_id=str(request.id),
        )
    order = await session.get(Order, request.order_id)
    if order is None:  # pragma: no cover - FK
        raise blocker_error("return.refund.nothing_to_refund", request)
    candidates, blockers = await _candidates(session, order)
    for code in blockers:
        raise blocker_error(code, request)
    refundable = sum((c.remaining for c in candidates), _ZERO)
    if left > refundable:
        raise _error(
            "return.refund.exceeds_refundable",
            409,
            "The refund ({requested}) exceeds what can still be refunded on "
            "this order ({refundable}).",
            requested=str(left),
            refundable=str(refundable),
            return_id=str(request.id),
        )
    planned = plan_allocation(candidates, left)
    if method == "store_credit":
        planned = [
            PlannedPayment(
                payment_id=p.payment_id,
                provider_code=p.provider_code,
                kind="store_credit",
                amount=p.amount,
            )
            for p in planned
        ]
    if not request.iban_encrypted and any(
        p.kind == "manual" and p.provider_code in MANUAL_REFUND_PROVIDERS
        for p in planned
    ):
        raise blocker_error("return.refund.iban_missing", request)
    lines = await _run_allocation(
        session,
        request,
        planned=planned,
        payments=payments,
        actor_id=actor_id,
        now=moment,
    )
    _touch(request, actor_id, moment)
    await sync_return_refund_state(session, request, actor_id=actor_id, now=moment)
    status = request.status
    number = request.number
    order_number = await _order_number(session, request.order_id)
    await session.commit()
    outcome = RefundReturnOutcome(status=status, refunds=lines)
    if outcome.failed:
        await _alert_failed(number, order_number, outcome.failed)
    return outcome


async def mark_refund_failed(
    session: AsyncSession,
    return_id: uuid.UUID,
    refund_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> str:
    """The team checked at the provider (or the bank) that a pending refund
    of the return was never made — refused later, an answer lost while
    nothing happened, a transfer that cannot be made: it is « failed », and
    its amount outstanding again (to retry, possibly to the wallet).
    Commits; returns the return's status."""
    from app.features.payment.models.payment_validation import PaymentValidation

    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.REFUND_PENDING.value)
    await _lock_payments(session, request.order_id)
    refund = next(
        (
            r
            for r in await return_refunds(session, request.id, lock=True)
            if r.id == refund_id
        ),
        None,
    )
    if refund is None or refund.status != "pending":
        raise _error(
            "return.refund.not_pending",
            409,
            "This refund is not pending.",
            return_id=str(request.id),
            refund_id=str(refund_id),
        )
    refund.status = "failed"
    session.add(refund)
    session.add(
        PaymentValidation(
            payment_id=refund.payment_id,
            action="refund_marked_failed",
            admin_user_id=actor_id,
            reason=refund.reason,
            extra_data={
                "amount": str(refund.amount),
                "refund_id": str(refund.id),
                "return_id": str(request.id),
            },
        )
    )
    _touch(request, actor_id, moment)
    await session.flush()
    await sync_return_refund_state(session, request, actor_id=actor_id, now=moment)
    status = request.status
    await session.commit()
    return status


async def _confirm(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    kind: str,
    actor_id: uuid.UUID,
    provider_reference: str | None,
    now: datetime | None,
) -> str:
    moment = now or utcnow()
    request = await _locked(session, return_id)
    _require(request, ReturnStatus.REFUND_PENDING.value)
    payments = {p.id: p for p in await _lock_payments(session, request.order_id)}
    pending = [
        r
        for r in await return_refunds(session, request.id, lock=True)
        if r.status == "pending" and r.kind == kind
    ]
    if not pending:
        raise _error(
            "refund.nothing_pending",
            409,
            "No refund pending on this payment.",
            return_id=str(request.id),
        )
    by_payment: dict[uuid.UUID, list[Refund]] = {}
    for refund in pending:
        by_payment.setdefault(refund.payment_id, []).append(refund)
    for payment_id in sorted(by_payment, key=str):
        await _confirm_refunds(
            session,
            payment=payments[payment_id],
            refunds=by_payment[payment_id],
            actor_id=actor_id,
            provider_reference=provider_reference,
            now=moment,
        )
    _touch(request, actor_id, moment)
    await sync_return_refund_state(session, request, actor_id=actor_id, now=moment)
    status = request.status
    await session.commit()
    return status


async def confirm_provider_refunds(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> str:
    """The refunds the provider left pending (PayZen back office, PayPal)
    are done: completed. Commits; returns the return's status."""
    return await _confirm(
        session,
        return_id,
        kind="provider",
        actor_id=actor_id,
        provider_reference=None,
        now=now,
    )


async def confirm_transfer(
    session: AsyncSession,
    return_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    transfer_reference: str | None = None,
    now: datetime | None = None,
) -> str:
    """The team made the transfer: the manual refunds of the return are
    completed (the bank details are erased once all are). Commits; returns
    the return's status."""
    return await _confirm(
        session,
        return_id,
        kind="manual",
        actor_id=actor_id,
        provider_reference=(transfer_reference or "").strip() or None,
        now=now,
    )


@dataclass(frozen=True)
class RevealedIban:
    iban: str
    holder: str | None


async def reveal_iban(session: AsyncSession, return_id: uuid.UUID) -> RevealedIban:
    """The customer's IBAN in clear, only while a transfer refund of the
    return is pending (``return.iban_unavailable`` otherwise). The caller
    audits the reveal."""
    request = await session.get(ReturnRequest, return_id)
    if request is None:
        raise _error(
            "return.not_found", 404, "Return not found.", return_id=str(return_id)
        )
    unavailable = _error(
        "return.iban_unavailable",
        409,
        "The bank details are only available while a transfer refund is pending.",
        return_id=str(return_id),
    )
    if request.status != ReturnStatus.REFUND_PENDING.value:
        raise unavailable
    refunds = await return_refunds(session, request.id)
    if not any(r.kind == "manual" and r.status == "pending" for r in refunds):
        raise unavailable
    iban = decrypt_iban(request.iban_encrypted)
    if not iban:
        raise unavailable
    return RevealedIban(iban=iban, holder=request.iban_holder)


__all__ = [
    "EVENT_RETURN_REFUNDED",
    "EVENT_RETURN_REFUND_REQUESTED",
    "ComputedRefund",
    "PlannedPayment",
    "ProposedLine",
    "RefundProposal",
    "RefundReturnOutcome",
    "RevealedIban",
    "blocker_error",
    "build_refund_proposal",
    "compute_amounts",
    "confirm_provider_refunds",
    "confirm_transfer",
    "mark_refund_failed",
    "outstanding",
    "plan_allocation",
    "rate_key",
    "refund_return",
    "retry_refund",
    "return_refunds",
    "reveal_iban",
    "sync_return_refund_state",
]
