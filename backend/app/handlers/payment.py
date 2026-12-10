from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.alerting import send_alert
from app.core.operator_messages import alert
from app.features.base.crud import RecordNotFoundError
from app.features.inventory.services.stock_release import (
    release_order_stock,
    secure_order_stock,
)
from app.features.invoice.services.credit_note_service import (
    CreditNoteIssuanceError,
    InvoiceNotIssuedError,
    issue_credit_note_for_refund,
)
from app.features.invoice.services.invoice_service import issue_invoice_for_order
from app.features.order.crud.order_crud import crud_order
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus, OrderStatusCreate
from app.features.order.services.status import (
    EVENT_ORDER_STATUS_CHANGED,
    OrderStatusTransitionError,
    check_status_transition,
)
from app.features.payment.crud.payment import crud_payment
from app.features.payment.models.payment import Payment
from app.features.payment.services.authorizations import (
    ORDER_STATUS_CANCELLED,
    capture_on_status,
    void_on_cancel,
)
from app.features.payment.services.deposit import (
    KIND_BALANCE,
    KIND_DEPOSIT,
    KIND_FULL,
    ORDER_STATUS_DEPOSIT_PAID,
)
from app.features.payment.services.gift_cards import issue_for_order
from app.features.payment.services.gift_cards import (
    revoke_for_refund as revoke_gift_cards_for_refund,
)
from app.features.payment.services.loyalty import earn_for_order, revoke_for_refund
from app.features.payment.services.notifications import (
    send_payment_event_notifications,
)
from app.features.payment.services.store_credit import part_coverage
from app.outbox.decorators import outbox_handler
from app.outbox.registry import outbox_registry

logger = logging.getLogger(__name__)

ORDER_STATUS_PAID = "Paid"
ORDER_STATUS_PAYMENT_FAILED = "PaymentFailed"
ORDER_STATUS_AWAITING_PAYMENT = "AwaitingPayment"
ORDER_STATUS_REFUNDED = "Refunded"
ORDER_STATUS_PARTIALLY_REFUNDED = "PartiallyRefunded"
#: Some money received on a manual payment, not yet the whole part (R3-P2).
ORDER_STATUS_PARTIALLY_PAID = "PartiallyPaid"
#: Order statuses a receipt may move: before the part is paid. A receipt on the
#: balance of a deposit order never touches its fulfilment status.
_BEFORE_PAYMENT_ORDER_STATUSES: frozenset[str] = frozenset(
    {"Pending", "AwaitingPayment", "PartiallyPaid", "PaymentFailed"}
)
#: Statuses a settled payment moves to « Paid » / « DepositPaid ». An order
#: already paid, or on its way, keeps its status: the capture of an
#: authorisation at the shipment (``InTransit``) used to send it back to
#: « Paid » (audit 2026-11, B6).
_ADVANCE_ON_PAYMENT_ORDER_STATUSES: frozenset[str] = _BEFORE_PAYMENT_ORDER_STATUSES | {
    "PaymentReview"
}
#: Another payment of the order in one of these: the order is secured, a
#: refusal of a different attempt changes nothing.
_SECURED_PAYMENT_STATUS_NAMES: frozenset[str] = frozenset(
    {"Completed", "Authorized", "PartiallyPaid"}
)
# Terminal-for-automation status: money was taken but the amounts disagree, so a
# human must decide. Never set by the nominal flow — see
# ``_handle_captured_amount_mismatch``.
ORDER_STATUS_PAYMENT_REVIEW = "PaymentReview"

#: Emitted once the accounting invoice exists, so its delivery e-mail retries
#: independently of the issuance itself.
EVENT_INVOICE_ISSUED = "invoice.issued"
EVENT_CREDIT_NOTE_ISSUED = "credit_note.issued"

EVENT_WEBHOOK_RECEIVED = "payment.webhook_received"
EVENT_AWAITING_VALIDATION = "payment.awaiting_validation"
EVENT_DOCUMENT_REQUIRED = "payment.document_required"
EVENT_CAPTURED = "payment.captured"
EVENT_REJECTED = "payment.rejected"
EVENT_DOCUMENT_INFECTED = "payment.document_infected"
EVENT_AMOUNT_MISMATCH = "payment.amount_mismatch"

__all__ = [
    "crud_order",
    "crud_order_status",
    "crud_payment",
    "on_payment_awaiting_validation",
    "on_payment_captured",
    "on_payment_captured_issue_invoice",
    "on_payment_partially_received",
    "on_payment_receipt_cancelled",
    "on_payment_refunded",
    "on_payment_rejected",
    "on_payment_document_required",
    "on_payment_document_uploaded",
    "on_payment_document_infected",
    "on_payment_webhook_received",
    "on_payment_awaiting_validation_notify",
    "on_payment_document_required_notify",
    "on_payment_captured_notify",
    "on_payment_rejected_notify",
    "on_payment_document_infected_notify",
    "on_order_status_changed_capture_or_void",
]


def _parse_order_id(payload: dict[str, Any]) -> uuid.UUID | None:
    """Order id from an outbox payment payload, or None."""
    raw_order_id = payload.get("order_id")
    if not raw_order_id:
        return None
    try:
        return uuid.UUID(str(raw_order_id))
    except (TypeError, ValueError):
        return None


async def _get_or_create_order_status_id(
    session: AsyncSession, *, name: str
) -> uuid.UUID:
    """Get or create order status id."""
    status = await crud_order_status.get_by_name(session, name=name)
    if status is not None:
        return status.id

    created = await crud_order_status.create_draft(
        session=session,
        data=OrderStatusCreate(name=name),
        user=None,
    )
    await session.flush()
    return created.id


async def _sync_order_status(
    session: AsyncSession,
    *,
    payload: dict[str, Any],
    target_status_name: str,
) -> None:
    """Synchronize order status."""
    raw_order_id = payload.get("order_id")
    if not raw_order_id:
        logger.debug(
            "Skipping order status sync for payment %s — no order_id in payload",
            payload.get("payment_id"),
        )
        return

    try:
        order_uuid = uuid.UUID(str(raw_order_id))
    except (TypeError, ValueError):
        logger.warning(
            "Invalid order_id '%s' in payment event payload — skipping order sync",
            raw_order_id,
        )
        return

    # crud_order.read raises on a missing row (the `is None` test never ran,
    # and the handler failed and retried forever instead — audit 2026-11).
    try:
        order = await crud_order.read(session, id=order_uuid)
    except RecordNotFoundError:
        order = None
    if order is None:
        logger.warning(
            "Order %s not found while syncing status %s",
            order_uuid,
            target_status_name,
        )
        return

    # The lifecycle holds for payment events too (relecture du 17/11/2026):
    # an infected document on a delivered order made it payable again, a
    # replayed partial refund reopened a refunded one. A cancelled order that
    # gets its money back does become « Refunded ».
    current = (
        await session.get(OrderStatus, order.order_status_id)
        if order.order_status_id
        else None
    )
    old_name = current.name if current is not None else None
    if not (old_name == "Cancelled" and target_status_name == "Refunded"):
        try:
            check_status_transition(old_name, target_status_name)
        except OrderStatusTransitionError:
            logger.warning(
                "Order %s stays « %s »: payment event asked for « %s »",
                order_uuid,
                old_name,
                target_status_name,
            )
            return

    status_id = await _get_or_create_order_status_id(session, name=target_status_name)
    order.order_status_id = status_id
    session.add(order)
    await session.commit()


async def _notify_payment_event(
    session: AsyncSession,
    *,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Execute notify payment event."""
    try:
        await send_payment_event_notifications(
            session=session,
            event_type=event_type,
            payload=payload,
        )
    except Exception as exc:
        logger.error(
            "Unexpected error while notifying payment event %s: %s",
            event_type,
            exc,
        )


async def _await_payment_status_sync(
    session: AsyncSession, *, payload: dict[str, Any]
) -> None:
    payment, order = await _load_payment_and_order(session, payload)
    if _payment_kind(payment) == KIND_BALANCE or order is None:
        return
    current = await session.get(OrderStatus, order.order_status_id)
    if current is not None and current.name not in _BEFORE_PAYMENT_ORDER_STATUSES:
        return
    await _sync_order_status(
        session, payload=payload, target_status_name=ORDER_STATUS_AWAITING_PAYMENT
    )


@outbox_handler("payment.awaiting_validation")
async def on_payment_awaiting_validation(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment awaiting validation event."""
    logger.info(
        "Payment awaiting manual validation: payment_id=%s order_id=%s provider=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
        payload.get("provider_code"),
    )
    # Only an order still before its payment waits for it: the balance of a
    # deposit order paid by transfer sent an order already received back to
    # « awaiting payment », and it stayed there once settled.
    await _await_payment_status_sync(session, payload=payload)


async def _load_payment_and_order(
    session: AsyncSession, payload: dict[str, Any]
) -> tuple[Payment | None, Order | None]:
    """The payment and order of an outbox payment payload (None, None when
    either is missing or unloadable — replayed or partial payloads keep the
    historical behaviour)."""
    order_id = _parse_order_id(payload)
    raw_payment_id = payload.get("payment_id")
    if order_id is None or not raw_payment_id:
        return None, None
    try:
        payment_id = uuid.UUID(str(raw_payment_id))
    except (TypeError, ValueError):
        return None, None
    try:
        payment = await crud_payment.read(session, id=payment_id)
        order = await crud_order.read(session, id=order_id)
    except RecordNotFoundError:
        return None, None
    if payment is None or order is None:
        return None, None
    return payment, order


def _payment_kind(payment: Payment | None) -> str:
    kind = getattr(payment, "kind", None)
    return kind if isinstance(kind, str) and kind else KIND_FULL


#: Sentinel of ``_captured_amount_mismatch``: the part is not fully covered
#: yet but another payment on it is still pending (a store credit next to a
#: card payment): nothing to do until the other one lands.
PARTIAL = "partial"


async def _captured_amount_mismatch(
    session: AsyncSession, *, payload: dict[str, Any]
) -> dict[str, str] | str | None:
    """Last line of defence before flipping an order to Paid.

    Returns the mismatch details when the payments settled on the part this
    capture belongs to (the total, or the deposit / balance of a deposit
    order) do not add up to what it is worth, :data:`PARTIAL` when they fall
    short but another payment on that part is still pending, or ``None`` when
    the part is exactly covered — or simply cannot be checked.
    """
    payment, order = await _load_payment_and_order(session, payload)
    if payment is None or order is None:
        return None

    covered, expected, still_pending = await part_coverage(
        session, payment=payment, order=order
    )
    if covered == expected:
        return None
    if covered < expected and still_pending:
        return PARTIAL

    return {
        "expected_amount": str(expected),
        "received_amount": str(covered),
        "currency": str(payment.currency),
    }


async def _handle_captured_amount_mismatch(
    session: AsyncSession,
    *,
    payload: dict[str, Any],
    mismatch: dict[str, str],
) -> None:
    """Park the order for human arbitration instead of marking it Paid.

    The money was taken but the amounts disagree, so three things must happen —
    and silently returning did none of them:

    * the order moves to ``PaymentReview`` so the incident is visible in the
      back-office (and so ``POST /payments/initiate`` refuses a second charge);
    * the checkout stock reservations stay PENDING — neither confirmed (the
      order is not fulfillable) nor released (the customer has paid);
    * the admins are notified, because the outbox marks this delivery as
      processed and will never replay it.
    """
    logger.error(
        "payment.captured amount mismatch: payment %s amount=%s does not cover "
        "order %s total=%s — order parked in %s for manual review",
        payload.get("payment_id"),
        mismatch["received_amount"],
        payload.get("order_id"),
        mismatch["expected_amount"],
        ORDER_STATUS_PAYMENT_REVIEW,
    )
    await _sync_order_status(
        session,
        payload=payload,
        target_status_name=ORDER_STATUS_PAYMENT_REVIEW,
    )
    await _notify_payment_event(
        session,
        event_type=EVENT_AMOUNT_MISMATCH,
        payload={
            **payload,
            "amount": mismatch["received_amount"],
            "currency": mismatch["currency"],
            "reason": (
                f"Montant encaisse {mismatch['received_amount']} "
                f"{mismatch['currency']} != total commande "
                f"{mismatch['expected_amount']} — commande bloquee en "
                f"{ORDER_STATUS_PAYMENT_REVIEW}, stock non confirme."
            ),
        },
    )


async def _advance_order_on_payment(
    session: AsyncSession,
    *,
    payload: dict[str, Any],
    order: Order | None,
    kind: str,
) -> None:
    """« Paid » (or « DepositPaid ») — only from a status before payment."""
    if order is not None:
        current = await session.get(OrderStatus, order.order_status_id)
        if (
            current is not None
            and current.name not in _ADVANCE_ON_PAYMENT_ORDER_STATUSES
        ):
            logger.info(
                "Order %s kept in %s on payment %s",
                order.id,
                current.name,
                payload.get("payment_id"),
            )
            return
    await _sync_order_status(
        session,
        payload=payload,
        target_status_name=(
            ORDER_STATUS_DEPOSIT_PAID if kind == KIND_DEPOSIT else ORDER_STATUS_PAID
        ),
    )


@outbox_handler("payment.authorized")
async def on_payment_authorized(session: AsyncSession, payload: dict[str, Any]) -> None:
    """A card authorised, its capture deferred (``PAYZEN_MANUAL_VALIDATION``).

    The order is secured: it moves to « Paid » (« DepositPaid ») like on a
    capture, so the sweep leaves its reservation alone and it follows its
    departure up to the step that captures it. Nothing is consumed yet: the
    stock is confirmed, the invoice and the gift cards issued, when
    ``payment.captured`` arrives (audit 2026-11, B3).
    """
    logger.info(
        "Payment authorized: payment_id=%s order_id=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
    )
    mismatch = await _captured_amount_mismatch(session, payload=payload)
    if mismatch == PARTIAL:
        return
    if isinstance(mismatch, dict):
        await _handle_captured_amount_mismatch(
            session, payload=payload, mismatch=mismatch
        )
        return
    payment, order = await _load_payment_and_order(session, payload)
    kind = _payment_kind(payment)
    if kind == KIND_BALANCE:
        # The deposit already secured the order; the capture settles it.
        return
    await _advance_order_on_payment(session, payload=payload, order=order, kind=kind)
    await _secure_stock_on_payment(session, payload=payload, confirm=False)


@outbox_handler("payment.captured")
async def on_payment_captured(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Handle the payment captured event."""
    logger.info(
        "Payment captured: payment_id=%s order_id=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
    )
    mismatch = await _captured_amount_mismatch(session, payload=payload)
    if mismatch == PARTIAL:
        logger.info(
            "payment.captured: order %s part still awaiting another payment",
            payload.get("order_id"),
        )
        return
    if isinstance(mismatch, dict):
        await _handle_captured_amount_mismatch(
            session, payload=payload, mismatch=mismatch
        )
        return
    payment, order = await _load_payment_and_order(session, payload)
    kind = _payment_kind(payment)
    if (
        payment is not None
        and order is not None
        and await _close_superseded_payments(session, order_id=order.id, paid=payment)
    ):
        # Its commit expired both rows: read them again before going on.
        await session.refresh(payment)
        await session.refresh(order)
    if kind == KIND_BALANCE and order is not None:
        # The goods were bought and reserved on the deposit; the balance only
        # settles the order. « DepositPaid » becomes « Paid »; a fulfilment
        # status (Received…) is kept, the customer follows the departure.
        order.balance_paid_at = datetime.now(UTC)
        session.add(order)
        current = await session.get(OrderStatus, order.order_status_id)
        if current is not None and current.name == ORDER_STATUS_DEPOSIT_PAID:
            await _sync_order_status(
                session, payload=payload, target_status_name=ORDER_STATUS_PAID
            )
        await session.commit()
        return
    await _advance_order_on_payment(session, payload=payload, order=order, kind=kind)
    # The stock reserved at checkout is now definitively consumed.
    await _secure_stock_on_payment(session, payload=payload, confirm=True)


#: A payment still waiting for the customer (card form, PayPal) or for the
#: shop (transfer, cheque, cash announced at checkout).
_WAITING_PAYMENT_STATUSES = frozenset({"Pending", "AwaitingValidation"})


async def _close_superseded_payments(
    session: AsyncSession, *, order_id: uuid.UUID, paid: Payment
) -> bool:
    """The part is paid: the other payments still waiting on it are closed.

    A transfer announced at checkout, then the order paid by card from « Payer
    ma commande » — the transfer stayed « en attente de validation » on a
    settled order, at an amount that is not the order's any more once the
    method changed (relecture du 17/11/2026). One on which money was already
    received at the counter is left to the admin. Commits when it closed
    something (and returns True: the caller's rows are expired); publishes
    nothing (no « paiement échoué » for the customer).
    """
    from app.features.payment.crud.payment_status import crud_payment_status
    from app.features.payment.models.payment_status import PaymentStatus
    from app.features.payment.services.receipts import received_by_payment

    kind = _payment_kind(paid)
    paid_id = paid.id
    waiting = [
        payment
        for payment, status_name in await crud_payment.list_with_status_by_order_id(
            session, order_id=order_id
        )
        if payment.id != paid_id
        and (status_name is None or status_name in _WAITING_PAYMENT_STATUSES)
        and _payment_kind(payment) == kind
        and getattr(payment, "is_active", True)
    ]
    if not waiting:
        return False
    received = await received_by_payment(session, [p.id for p in waiting])
    cancelled = await crud_payment_status.get_by_name(session, name="Cancelled")
    if cancelled is None:
        cancelled = PaymentStatus(
            name="Cancelled", description="Order cancelled before any payment"
        )
        session.add(cancelled)
        await session.flush()
    closed = 0
    kept: list[tuple[uuid.UUID, Any]] = []
    for payment in waiting:
        if received.get(payment.id):
            logger.warning(
                "Payment %s of order %s keeps its receipts although the part "
                "was paid by payment %s: to settle by hand",
                payment.id,
                order_id,
                paid_id,
            )
            kept.append((payment.id, received[payment.id]))
            continue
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
            closed += 1
    if closed:
        await session.commit()
        logger.info(
            "Order %s: %d waiting payment(s) closed, the part is paid by %s",
            order_id,
            closed,
            paid_id,
        )
    if kept:
        await _alert_kept_receipts(
            session, order_id=order_id, paid_id=paid_id, kept=kept
        )
    return closed > 0


async def _alert_kept_receipts(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    paid_id: uuid.UUID,
    kept: list[tuple[uuid.UUID, Any]],
) -> None:
    """Money was received on a payment the part no longer needs: the order is
    paid twice for that amount. Only a person can decide (refund it, or move
    it to the balance), so the shop is told — a log line alone reached no one
    (review of 17/11/2026)."""
    order = await session.get(Order, order_id)
    reference = (
        (getattr(order, "order_number", None) or str(order_id))
        if order
        else str(order_id)
    )
    currency = getattr(order, "currency", None) or ""
    amounts = ", ".join(f"{amount} {currency}".strip() for _, amount in kept)
    await alert(
        "payments.receipts_kept",
        source="payments",
        order=reference,
        payment=paid_id,
        count=len(kept),
        amounts=amounts,
    )


async def _secure_stock_on_payment(
    session: AsyncSession, *, payload: dict[str, Any], confirm: bool
) -> None:
    """Confirm the order's reservations, taking them again when they were
    released before the money arrived; alert when the goods are gone."""
    order_id = _parse_order_id(payload)
    if order_id is None:
        return
    done, short = await secure_order_stock(session, order_id=order_id, confirm=confirm)
    if done:
        await session.commit()
        logger.info(
            "Stock secured for order %s (%d movement(s), confirm=%s)",
            order_id,
            done,
            confirm,
        )
    if short:
        logger.error(
            "Order %s paid without stock: %d item(s) no longer available (%s)",
            order_id,
            len(short),
            ", ".join(short),
        )
        await alert(
            "stock.paid_without_stock",
            source="stock",
            order=order_id,
            count=len(short),
            items=", ".join(short),
        )


async def _receipt_status_sync(
    session: AsyncSession, *, payload: dict[str, Any], target_status_name: str
) -> None:
    """Move the order to ``target_status_name`` after a receipt, unless the
    receipt is on a balance or the order already left the payment stage."""
    if (payload.get("kind") or KIND_FULL) == KIND_BALANCE:
        return
    order_id = _parse_order_id(payload)
    if order_id is None:
        return
    order = await session.get(Order, order_id)
    if order is None:
        return
    current = await session.get(OrderStatus, order.order_status_id)
    if current is not None and current.name not in _BEFORE_PAYMENT_ORDER_STATUSES:
        return
    await _sync_order_status(
        session, payload=payload, target_status_name=target_status_name
    )


@outbox_handler("payment.partially_received")
async def on_payment_partially_received(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """An instalment was received: the order is « partiellement payée »."""
    logger.info(
        "Payment partially received: payment_id=%s order_id=%s received=%s left=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
        payload.get("received_amount"),
        payload.get("remaining_amount"),
    )
    await _receipt_status_sync(
        session, payload=payload, target_status_name=ORDER_STATUS_PARTIALLY_PAID
    )


@outbox_handler("payment.receipt_cancelled")
async def on_payment_receipt_cancelled(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """A receipt was cancelled (bounced cheque…): back to « partiellement
    payée », or to « en attente de paiement » when nothing is left."""
    try:
        received = Decimal(str(payload.get("received_amount") or "0"))
    except ArithmeticError:
        received = Decimal("0")
    await _receipt_status_sync(
        session,
        payload=payload,
        target_status_name=(
            ORDER_STATUS_PARTIALLY_PAID
            if received > 0
            else ORDER_STATUS_AWAITING_PAYMENT
        ),
    )


@outbox_handler("payment.captured")
async def on_payment_captured_issue_invoice(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Issue the accounting invoice once the payment is captured (M3).

    Separate handler on purpose: an invoicing failure retries on its own
    (ARQ backoff) without re-running the order status sync or the stock
    confirmation. Issuance is idempotent, so a retry never duplicates the
    document.
    """
    order_id = _parse_order_id(payload)
    if order_id is None:
        return

    # Same guard as the status sync: never invoice an order whose captured
    # payment does not cover its part.
    mismatch = await _captured_amount_mismatch(session, payload=payload)
    if mismatch == PARTIAL:
        return
    if isinstance(mismatch, dict):
        logger.error(
            "Invoice not issued for order %s: captured amount %s does not cover "
            "the amount due %s",
            order_id,
            mismatch["received_amount"],
            mismatch["expected_amount"],
        )
        return
    # A deposit gets a receipt (the capture e-mail), not an invoice: the one
    # invoice of the order is issued when the balance settles it.
    payment, _order = await _load_payment_and_order(session, payload)
    if _payment_kind(payment) == KIND_DEPOSIT:
        logger.info(
            "Order %s: deposit captured, invoice deferred to the balance", order_id
        )
        return

    invoice = await issue_invoice_for_order(session, order_id=order_id)
    logger.info("Invoice %s available for order %s", invoice.invoice_number, order_id)
    await _credit_refunds_made_before_the_invoice(session, order_id=order_id)

    # Issuing is not delivering. The invoice used to sit in the database until
    # the customer thought to look for it; the law expects it to be handed
    # over. A dedicated event keeps the e-mail retrying on its own without
    # re-running the (already idempotent) issuance.
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_INVOICE_ISSUED,
        payload={
            "invoice_id": str(invoice.id),
            "invoice_number": invoice.invoice_number,
            "order_id": str(order_id),
            "user_id": str(invoice.user_id),
            "currency": invoice.currency,
            "total_incl_tax": str(invoice.total_incl_tax),
            "total_tax": str(invoice.total_tax),
        },
        correlation_id=order_id,
    )
    await session.commit()


@outbox_handler("payment.captured")
async def on_payment_captured_issue_gift_cards(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Issue the gift cards an order contains, and credit its loyalty points,
    once it is paid (R8 / confort).

    Same guards as the invoice: never on a partial or mismatched capture, and
    not on a deposit (the cards go out with the balance, when the order is
    fully settled). ``issue_for_order`` is idempotent, so a retry never
    doubles a customer's cards.
    """
    order_id = _parse_order_id(payload)
    if order_id is None:
        return
    mismatch = await _captured_amount_mismatch(session, payload=payload)
    if mismatch == PARTIAL or isinstance(mismatch, dict):
        return
    payment, _order = await _load_payment_and_order(session, payload)
    if _payment_kind(payment) == KIND_DEPOSIT:
        return
    issued = await issue_for_order(session, order_id=order_id)
    earned = await earn_for_order(session, order_id=order_id)
    if issued or earned:
        await session.commit()


async def _order_status_name(session: AsyncSession, order: Order | None) -> str | None:
    if order is None or order.order_status_id is None:
        return None
    status = await session.get(OrderStatus, order.order_status_id)
    return status.name if status is not None else None


async def _end_refunded_order_shipments(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    payload: dict[str, Any],
    status_before: str | None,
) -> None:
    """A fully refunded order is over: like a cancelled one, its legs that
    have not left are cancelled (they showed in « Expéditions » with
    Expédier / Livrer) and it leaves a departure not closed yet. Its status
    is set by :func:`_sync_order_status`, not by ``set_order_status``, so
    ``release_cancelled_order_holds`` does not run on this path.

    Only once the order is « Refunded »: one the lifecycle kept elsewhere is
    left as it is. Finished and delivered legs stay (a refund after delivery
    is a return); a parcel with a carrier is kept and the operator alerted —
    unless the order was cancelled first, which already did all this."""
    from app.features.departure.detach import detach_from_open_departure
    from app.features.order.services.order_number import resolve_order_ref
    from app.features.shipping.services.cancellation import cancel_order_shipments

    if status_before == ORDER_STATUS_CANCELLED:
        return
    order = await session.get(Order, order_id)
    if order is None:
        return
    await session.refresh(order)
    if await _order_status_name(session, order) != ORDER_STATUS_REFUNDED:
        return
    result = await cancel_order_shipments(
        session, order_id=order_id, changed_by="system"
    )
    detached = await detach_from_open_departure(session, order=order)
    if result.cancelled or detached:
        await session.commit()
    if result.with_carrier:
        await alert(
            "shipping.refunded_order_in_transit",
            source="shipping",
            order=await resolve_order_ref(session, payload),
            count=len(result.with_carrier),
        )


@outbox_handler("payment.refunded")
async def on_payment_refunded(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Sync the order status when a payment is (partially) refunded."""
    fully = bool(payload.get("fully_refunded"))
    logger.info(
        "Payment refunded: payment_id=%s order_id=%s fully=%s amount=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
        fully,
        payload.get("amount"),
    )
    _payment, order = await _load_payment_and_order(session, payload)
    order_status_before = await _order_status_name(session, order)
    if not fully and order is not None:
        # A partial refund (one article missing, a gesture) does not end the
        # order: it moved to « PartiallyRefunded » whatever its progress and
        # stopped following its departure (review of 17/11/2026). The refund
        # shows on the payment (« PartiallyRefunded ») and its credit note. A
        # deposit order too: its balance (total − deposit) stays right — the
        # refund lowers what is owed and what was paid alike — and the
        # credit note of a refund made before the invoice follows the invoice.
        logger.info(
            "Order %s keeps its status after a partial refund of payment %s",
            order.id,
            payload.get("payment_id"),
        )
    else:
        await _sync_order_status(
            session,
            payload=payload,
            target_status_name=(
                ORDER_STATUS_REFUNDED if fully else ORDER_STATUS_PARTIALLY_REFUNDED
            ),
        )
    # Loyalty points earned on the order go back in proportion (R8 / confort).
    refund_order_id = _parse_order_id(payload)
    if refund_order_id is not None:
        try:
            refunded = Decimal(str(payload.get("amount") or 0))
        except (ArithmeticError, ValueError):
            refunded = Decimal(0)
        if await revoke_for_refund(
            session, order_id=refund_order_id, refunded=refunded, fully=fully
        ):
            await session.commit()
        # The gift cards it issued go back too (audit 2026-11, S6).
        revocation = await revoke_gift_cards_for_refund(
            session, order_id=refund_order_id, fully=fully
        )
        refunded_order = await session.get(Order, refund_order_id)
        message = revocation.alert(
            str(
                (refunded_order.order_number if refunded_order else None)
                or refund_order_id
            )
        )
        if revocation.changed:
            await session.commit()
        if message and not fully and payload.get("return_id"):
            # A return's refund never concerns a gift card (they are not
            # returnable): its lines are known, nothing to review by hand.
            message = None
        if message:
            logger.error("%s", message)
            await send_alert(message, source="gift_cards")  # operator language
    # Only a *fully* refunded order gives its stock back, and only the
    # reservations still PENDING. A captured payment has already confirmed its
    # movements (COMPLETED), so this is a no-op on the normal flow — it exists
    # for the authorise-then-refund case, where the funds were never captured
    # and the reservation would otherwise be held forever.
    if not fully:
        return
    order_id = _parse_order_id(payload)
    if order_id is not None:
        await _end_refunded_order_shipments(
            session,
            order_id=order_id,
            payload=payload,
            status_before=order_status_before,
        )
        released = await release_order_stock(session, order_id=order_id)
        if released:
            await session.commit()
            logger.info(
                "Stock released for fully refunded order %s (%d uncaptured "
                "reservation(s))",
                order_id,
                released,
            )


async def _order_was_captured(session: AsyncSession, payload: dict[str, Any]) -> bool:
    """Whether a capture of the refunded order was published (its invoice
    follows it). A « Refunded » payment status alone does not say so: an
    authorisation can be refunded without ever being captured."""
    from sqlmodel import col, select

    from app.outbox.models import OutboxEvent

    order_id = _parse_order_id(payload)
    if order_id is None:
        return False
    rows = (
        await session.exec(
            select(OutboxEvent.payload)
            .where(
                col(OutboxEvent.type) == "payment.captured",
                col(OutboxEvent.payload)["order_id"].as_string() == str(order_id),
            )
            .limit(20)
        )
    ).all()
    # A deposit gets no invoice (it comes with the balance): its capture is
    # not an invoice on its way, and the refund waited for one 8 times
    # before a pointless alert.
    for captured in rows:
        raw_payment_id = (captured or {}).get("payment_id")
        try:
            payment = await session.get(Payment, uuid.UUID(str(raw_payment_id)))
        except (TypeError, ValueError):
            payment = None
        if _payment_kind(payment) == KIND_DEPOSIT:
            continue
        # A capture whose amount did not cover its part got no invoice (the
        # order was parked for review and the admins told): none is coming,
        # and the refund retried until it gave up with a misleading alert
        # (review of 17/11/2026).
        if isinstance(
            await _captured_amount_mismatch(session, payload=dict(captured)), dict
        ):
            continue
        return True
    return False


@outbox_handler("payment.refunded")
async def on_payment_refunded_issue_credit_note(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Issue the credit note that corrects the invoice (Z2).

    A refund used to move money and a payment status, leaving the invoice in
    the books claiming a sale that no longer held. An issued invoice cannot be
    edited — its sequence is gap-free by law — so the correction is a separate
    document pointing at it.

    Separate handler on purpose, like the invoice issuance: a failure here
    retries on its own without re-running the status sync or the stock release.
    """
    if payload.get("return_id"):
        # A return's refund: the return issues one note for all its refunds
        # once it is refunded (``return.refunded``, handlers/returns.py).
        return
    raw_refund_id = payload.get("refund_id")
    if not raw_refund_id:
        # Pre-existing events carry no refund id; nothing to key idempotency on.
        logger.warning("credit note: no refund_id in payload, skipping")
        return
    try:
        refund_id = uuid.UUID(str(raw_refund_id))
    except (TypeError, ValueError):
        logger.warning("credit note: invalid refund_id %r", raw_refund_id)
        return

    try:
        credit_note = await issue_credit_note_for_refund(session, refund_id=refund_id)
    except InvoiceNotIssuedError as exc:
        # A refund right after the capture can overtake the invoice, issued
        # asynchronously: when the order was captured the invoice is coming,
        # so the job fails and is retried — the credit note used to be lost
        # (audit 2026-11). Never captured (authorise then refund): nothing
        # was invoiced, nothing to correct.
        if await _order_was_captured(session, payload):
            raise RuntimeError(f"credit note waits for the invoice: {exc}") from exc
        logger.info("No credit note for refund %s: %s", refund_id, exc)
        return
    except CreditNoteIssuanceError as exc:
        # An order refunded before it was ever invoiced has nothing to correct;
        # retrying would never succeed, so log loudly and stop.
        logger.error("Credit note not issued for refund %s: %s", refund_id, exc)
        return

    logger.info(
        "Credit note %s issued for refund %s",
        credit_note.credit_note_number,
        refund_id,
    )

    # Issuing is not delivering (same rule as the invoice): a dedicated event
    # e-mails the document and retries on its own. Issuance is idempotent, so
    # a replay re-publishes for the same note; ``emailed_at`` stops the mail.
    await _publish_credit_note_issued(session, credit_note)
    await session.commit()


async def _publish_credit_note_issued(session: AsyncSession, credit_note: Any) -> None:
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_CREDIT_NOTE_ISSUED,
        payload={
            "credit_note_id": str(credit_note.id),
            "credit_note_number": credit_note.credit_note_number,
            "invoice_id": str(credit_note.invoice_id),
            "order_id": str(credit_note.order_id),
            "user_id": str(credit_note.user_id),
            "currency": credit_note.currency,
            "total_incl_tax": str(credit_note.total_incl_tax),
            "total_tax": str(credit_note.total_tax),
            "reason": credit_note.reason or "",
        },
        correlation_id=credit_note.order_id,
    )


async def _credit_refunds_made_before_the_invoice(
    session: AsyncSession, *, order_id: uuid.UUID
) -> int:
    """Credit notes for the refunds that preceded the invoice.

    A deposit order is invoiced once, with its balance: a refund made before
    (an article missing, refunded on the deposit) had no invoice to correct,
    its credit note was skipped, and the invoice then billed the whole total
    (review of 18/11/2026). Each completed refund without a note gets one
    now. Idempotent per refund. Does not commit.
    """
    from sqlmodel import col, select

    from app.features.invoice.models.credit_note import CreditNote
    from app.features.payment.models.refund import Refund

    credited = select(CreditNote.refund_id).where(col(CreditNote.order_id) == order_id)
    refunds = (
        await session.exec(
            select(Refund.id)
            .where(
                col(Refund.order_id) == order_id,
                col(Refund.status) == "completed",
                col(Refund.id).not_in(credited),
                # A return's refunds are credited by the return's own note.
                col(Refund.return_id).is_(None),
            )
            .order_by(col(Refund.created_at).asc().nulls_last())
        )
    ).all()
    issued = 0
    for refund_id in refunds:
        try:
            note = await issue_credit_note_for_refund(
                session, refund_id=refund_id, commit=False
            )
        except CreditNoteIssuanceError as exc:
            logger.error("Earlier refund %s not credited: %s", refund_id, exc)
            continue
        await _publish_credit_note_issued(session, note)
        issued += 1
    # The returns refunded before the invoice: one note each.
    from app.features.invoice.services.credit_note_service import (
        issue_credit_note_for_return,
    )
    from app.features.returns.models import ReturnRequest, ReturnStatus

    returns = (
        await session.exec(
            select(ReturnRequest.id)
            .where(
                col(ReturnRequest.order_id) == order_id,
                col(ReturnRequest.status) == ReturnStatus.REFUNDED.value,
                col(ReturnRequest.id).not_in(
                    select(Refund.return_id).where(
                        col(Refund.id).in_(credited),
                        col(Refund.return_id).is_not(None),
                    )
                ),
            )
            .order_by(col(ReturnRequest.refunded_at).asc().nulls_last())
        )
    ).all()
    for return_id in returns:
        try:
            return_note = await issue_credit_note_for_return(
                session, return_id=return_id, commit=False
            )
        except CreditNoteIssuanceError as exc:
            logger.error("Earlier return %s not credited: %s", return_id, exc)
            continue
        if return_note is None:
            continue
        await _publish_credit_note_issued(session, return_note)
        issued += 1
    return issued


@outbox_handler("payment.rejected")
async def on_payment_rejected(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Handle the payment rejected event."""
    logger.info(
        "Payment rejected: payment_id=%s order_id=%s reason=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
        payload.get("reason"),
    )
    # A refused balance does not undo the order: the deposit is in, the goods
    # are bought and reserved. The customer simply retries from their account.
    payment, order = await _load_payment_and_order(session, payload)
    if _payment_kind(payment) == KIND_BALANCE:
        return
    if order is not None:
        # A refusal only undoes an order still waiting for its money. One
        # cancelled meanwhile came back payable (and its coupon was given
        # back twice); one paid by another attempt went back to « failed »
        # and lost its stock (audit 2026-11, B1/B2).
        current = await session.get(OrderStatus, order.order_status_id)
        if current is not None and current.name not in _BEFORE_PAYMENT_ORDER_STATUSES:
            logger.info(
                "payment.rejected ignored: order %s is %s", order.id, current.name
            )
            return
        rows = await crud_payment.list_with_status_by_order_id(
            session, order_id=order.id
        )
        if any(
            other.id != getattr(payment, "id", None)
            and status_name in _SECURED_PAYMENT_STATUS_NAMES
            for other, status_name in rows
        ):
            logger.info(
                "payment.rejected ignored: order %s has another payment in", order.id
            )
            return
    await _sync_order_status(
        session, payload=payload, target_status_name=ORDER_STATUS_PAYMENT_FAILED
    )
    # Give the reserved stock back: the order will never be fulfilled.
    # (Historically nothing compensated the checkout decrement — oversell.)
    order_id = _parse_order_id(payload)
    if order_id is not None:
        released = await release_order_stock(session, order_id=order_id)
        if released:
            await session.commit()
            logger.info(
                "Stock released for rejected order %s (%d movement(s))",
                order_id,
                released,
            )


@outbox_handler("payment.document_required")
async def on_payment_document_required(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment document required event."""
    logger.info(
        "Payment requires document upload: payment_id=%s order_id=%s",
        payload.get("payment_id"),
        payload.get("order_id"),
    )
    # Only an order still before its payment waits for it: the balance of a
    # deposit order paid by transfer sent an order already received back to
    # « awaiting payment », and it stayed there once settled.
    await _await_payment_status_sync(session, payload=payload)


@outbox_handler("payment.document_uploaded")
async def on_payment_document_uploaded(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Run antivirus scan asynchronously after a document upload is confirmed.

    On infection: transition the payment via `mark_document_infected`,
    which publishes `payment.document_infected` for downstream notifications.
    """
    import uuid as _uuid

    from app.features.attachment.service import scan_content
    from app.features.attachment.storage.factory import get_file_storage
    from app.features.payment.crud.payment import crud_payment
    from app.features.payment.crud.payment_attachment import (
        crud_payment_attachment,
    )
    from app.features.payment.services.document_payment import (
        mark_document_infected,
    )

    attachment_id_raw = payload.get("attachment_id")
    payment_id_raw = payload.get("payment_id")
    if not attachment_id_raw or not payment_id_raw:
        logger.warning("Missing attachment_id/payment_id in payload — skipping scan")
        return

    try:
        attachment_id = _uuid.UUID(str(attachment_id_raw))
        payment_id = _uuid.UUID(str(payment_id_raw))
    except (TypeError, ValueError):
        logger.warning("Invalid UUIDs in document_uploaded payload — skipping")
        return

    try:
        attachment = await crud_payment_attachment.read(session, id=attachment_id)
        payment = await crud_payment.read(session, id=payment_id)
    except Exception as e:
        logger.warning("Cannot load attachment/payment for AV scan: %s", e)
        return

    storage = get_file_storage()

    logger.info(
        "AV scan starting: payment=%s attachment=%s key=%s",
        payment_id,
        attachment_id,
        attachment.file_key,
    )

    try:
        data = await storage.get_bytes(key=attachment.file_key)
        result = await scan_content(data, attachment.mimetype)
    except Exception as e:
        # Re-raise so the ARQ job is retried (e.g. ClamAV not ready yet, or the
        # file not yet visible). Swallowing here left the attachment stuck on
        # "analyse…" forever with no retry.
        logger.error(
            "AV scan failed for attachment %s: %s — will retry", attachment_id, e
        )
        raise

    attachment.av_scanned = True
    attachment.av_clean = result.is_clean
    attachment.av_signature = result.signature
    session.add(attachment)
    logger.info(
        "AV scan complete: attachment=%s clean=%s", attachment_id, result.is_clean
    )

    if not result.is_clean:
        try:
            await storage.delete(key=attachment.file_key)
        except Exception:
            pass
        await mark_document_infected(
            session,
            payment=payment,
            attachment=attachment,
            signature=result.signature,
        )

    await session.commit()


@outbox_handler("payment.document_infected")
async def on_payment_document_infected(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment document infected event."""
    logger.error(
        "Document flagged as infected: payment_id=%s attachment_id=%s signature=%s",
        payload.get("payment_id"),
        payload.get("attachment_id"),
        (payload.get("metadata") or {}).get("signature"),
    )
    await _sync_order_status(
        session,
        payload=payload,
        target_status_name=ORDER_STATUS_PAYMENT_FAILED,
    )


@outbox_handler(EVENT_WEBHOOK_RECEIVED)
async def on_payment_webhook_received(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment webhook received event."""
    logger.info(
        "Payment webhook received: payment_id=%s provider=%s",
        payload.get("payment_id"),
        payload.get("provider_code"),
    )
    await _notify_payment_event(
        session, event_type=EVENT_WEBHOOK_RECEIVED, payload=payload
    )


@outbox_handler(EVENT_AWAITING_VALIDATION)
async def on_payment_awaiting_validation_notify(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment awaiting validation notify event."""
    await _notify_payment_event(
        session, event_type=EVENT_AWAITING_VALIDATION, payload=payload
    )


@outbox_handler(EVENT_DOCUMENT_REQUIRED)
async def on_payment_document_required_notify(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment document required notify event."""
    await _notify_payment_event(
        session, event_type=EVENT_DOCUMENT_REQUIRED, payload=payload
    )


@outbox_handler(EVENT_CAPTURED)
async def on_payment_captured_notify(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment captured notify event."""
    await _notify_payment_event(session, event_type=EVENT_CAPTURED, payload=payload)


@outbox_handler(EVENT_REJECTED)
async def on_payment_rejected_notify(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment rejected notify event."""
    await _notify_payment_event(session, event_type=EVENT_REJECTED, payload=payload)


@outbox_handler(EVENT_DOCUMENT_INFECTED)
async def on_payment_document_infected_notify(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Handle the payment document infected notify event."""
    await _notify_payment_event(
        session, event_type=EVENT_DOCUMENT_INFECTED, payload=payload
    )


@outbox_handler(EVENT_ORDER_STATUS_CHANGED)
async def on_order_status_changed_capture_or_void(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    """Deferred-capture follow-up of a fulfilment step (R8 / confort).

    The shipment captures the authorised card payments of the order; a
    cancellation releases them. Both are driven by the payment settings and
    are no-ops for a shop that captures at checkout.
    """
    order_id = _parse_order_id(payload)
    if order_id is None:
        return
    new_status = str(payload.get("new_status") or "")
    if new_status == ORDER_STATUS_CANCELLED:
        await void_on_cancel(session, order_id=order_id)
    elif new_status:
        await capture_on_status(session, order_id=order_id, new_status=new_status)
