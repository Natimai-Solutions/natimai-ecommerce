"""Refund orchestration: validate, dispatch to the provider, record, notify.

Exposed flow (``refund_payment``):
1. Compute the refundable balance (payment amount − already-refunded non-failed).
2. Reject an amount that is ≤ 0 or exceeds the balance.
3. Ask the provider to refund (manual/PO → immediate ``completed``; PayZen →
   ``pending`` to finalise in the back office).
4. Persist a ``Refund`` row + a ``PaymentValidation`` audit entry.
5. When completed, set the payment status (Refunded / PartiallyRefunded) and
   publish ``payment.refunded`` (→ order status sync + customer email handlers).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Literal

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.payment.crud.payment import crud_payment
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.crud.refund import crud_refund
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_validation import PaymentValidation
from app.features.payment.models.refund import Refund
from app.features.payment.providers import get_provider
from app.features.payment.providers.base import (
    PaymentProviderError,
    PaymentProviderOutcomeUnknown,
)
from app.features.payment.services.store_credit import SETTLED_PAYMENT_STATUSES
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry

logger = logging.getLogger(__name__)

PAYMENT_STATUS_REFUNDED = "Refunded"
PAYMENT_STATUS_PARTIALLY_REFUNDED = "PartiallyRefunded"
EVENT_PAYMENT_REFUNDED = "payment.refunded"


@dataclass(slots=True)
class RefundOutcome:
    """Result of a refund request returned to the API layer."""

    refund: Refund
    fully_refunded: bool
    message: str | None


async def _order_net_collected(session: AsyncSession, order_id: uuid.UUID) -> Decimal:
    """Σ of the order's settled payments − Σ of its completed refunds."""
    rows = await crud_payment.list_with_status_by_order_id(session, order_id=order_id)
    collected = sum(
        (Decimal(p.amount) for p, s in rows if s in SETTLED_PAYMENT_STATUSES),
        Decimal(0),
    )
    refunded = (
        await session.exec(
            select(func.coalesce(func.sum(Refund.amount), 0)).where(
                col(Refund.order_id) == order_id,
                col(Refund.status) == "completed",
            )
        )
    ).one()
    return collected - Decimal(refunded)


async def _settle_completed_refund(
    session: AsyncSession, *, payment: Payment, refund: Refund
) -> bool:
    """What a refund that actually happened changes: the payment's status and
    the ``payment.refunded`` event (order status, credit note, gift cards and
    points taken back, customer e-mail). Returns whether the payment is now
    fully refunded. No commit."""
    await session.flush()
    payment_id = payment.id
    order_id = payment.order_id
    done = (
        await session.exec(
            select(func.coalesce(func.sum(Refund.amount), 0)).where(
                col(Refund.payment_id) == payment_id,
                col(Refund.status) == "completed",
            )
        )
    ).one()
    fully_refunded = Decimal(done) >= Decimal(payment.amount)
    order_fully_refunded = fully_refunded
    if order_id is not None:
        # An order settled by several payments (deposit + balance, avoir +
        # cash…) is only « remboursée » when nothing it collected is left.
        order_fully_refunded = await _order_net_collected(session, order_id) <= 0
    status_name = (
        PAYMENT_STATUS_REFUNDED if fully_refunded else PAYMENT_STATUS_PARTIALLY_REFUNDED
    )
    status = await crud_payment_status.get_by_name(session, name=status_name)
    if status is not None:
        payment.payment_status_id = status.id
        session.add(payment)

    await outbox_registry.publish(
        session=session,
        event_type=EVENT_PAYMENT_REFUNDED,
        payload={
            # The credit note keys its idempotency on this: the outbox
            # delivers at least once, and two credit notes for one refund
            # would each burn a number in a gap-free legal sequence.
            "refund_id": str(refund.id),
            "payment_id": str(payment_id),
            "order_id": str(order_id) if order_id else None,
            "user_id": str(payment.user_id),
            "amount": str(refund.amount),
            "currency": refund.currency,
            "reason": refund.reason,
            # Order-level: drives the order status, the stock release and
            # the wording of the customer e-mail.
            "fully_refunded": order_fully_refunded,
            "payment_fully_refunded": fully_refunded,
            "provider_code": payment.provider_code,
            # A refund made for a return (lot 4): the return issues one credit
            # note and one e-mail for all its refunds, so the per-refund
            # handlers step aside.
            "return_id": str(refund.return_id) if refund.return_id else None,
        },
        correlation_id=payment_id,
    )
    return fully_refunded


async def _confirm_refunds(
    session: AsyncSession,
    *,
    payment: Payment,
    refunds: list[Refund],
    actor_id: uuid.UUID | None,
    provider_reference: str | None = None,
    now: datetime | None = None,
) -> None:
    """Complete ``refunds`` (pending on ``payment``, both locked by the
    caller): audit row and settlement each. No commit."""
    moment = now or datetime.now(UTC)
    for refund in refunds:
        refund.status = "completed"
        refund.processed_at = moment
        if provider_reference:
            refund.provider_reference = provider_reference
        session.add(refund)
        extra: dict[str, str] = {
            "amount": str(refund.amount),
            "refund_id": str(refund.id),
        }
        if refund.return_id is not None:
            extra["return_id"] = str(refund.return_id)
        session.add(
            PaymentValidation(
                payment_id=payment.id,
                action="refund_confirmed",
                admin_user_id=actor_id,
                reason=refund.reason,
                extra_data=extra,
            )
        )
        await _settle_completed_refund(session, payment=payment, refund=refund)


async def confirm_pending_refunds(
    session: AsyncSession, *, payment: Payment, admin: User
) -> list[Refund]:
    """The admin did the refund at the provider (PayZen back office): the
    refunds recorded « pending » on ``payment`` become « completed ».

    Nothing ever completed them: the payment stayed « paid », no credit note
    was issued, and the gift cards and loyalty points of the order were never
    taken back (audit 2026-11, S6). Commits; returns the refunds confirmed.
    """
    locked = (
        await session.exec(
            select(Payment)
            .where(col(Payment.id) == payment.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if locked is not None:
        payment = locked
    admin_id = admin.id
    pending = list(
        (
            await session.exec(
                select(Refund)
                .where(
                    col(Refund.payment_id) == payment.id,
                    col(Refund.status) == "pending",
                    # A return's transfer is confirmed from the return, with
                    # its reference, once made (the IBAN is erased then).
                    col(Refund.kind) != "manual",
                )
                .order_by(col(Refund.created_at))
                .with_for_update()
            )
        ).all()
    )
    if not pending:
        raise AppError(
            code="refund.nothing_pending",
            status_code=409,
            message="No refund pending on this payment.",
            details={"payment_id": str(payment.id)},
        )
    await _confirm_refunds(session, payment=payment, refunds=pending, actor_id=admin_id)
    await session.commit()
    for refund in pending:
        await session.refresh(refund)
    return pending


async def lock_payment(session: AsyncSession, payment_id: uuid.UUID) -> Payment | None:
    """The payment row, locked until the transaction ends."""
    return (
        await session.exec(
            select(Payment)
            .where(col(Payment.id) == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()


def _check_amount(amount: Decimal, refundable: Decimal) -> None:
    if amount <= 0:
        raise AppError(
            code="refund.invalid_amount",
            status_code=400,
            message="The refund amount must be positive.",
            details={"refundable": str(refundable)},
        )
    if amount > refundable:
        raise AppError(
            code="refund.exceeds_refundable",
            status_code=400,
            message="The refund exceeds the refundable amount.",
            details={"requested": str(amount), "refundable": str(refundable)},
        )


RefundMode = Literal["provider", "manual_pending", "store_credit"]

#: The error a payment gateway raises when it answered and refused (PayZen
#: « ERROR »): nothing was refunded.
PROVIDER_REFUSED_CODE = "payment.provider.gateway_error"


def _outcome_unknown(refund: Refund, audit: dict[str, Any], exc: BaseException) -> None:
    refund.status = "pending"
    audit["status"] = "pending"
    audit["outcome"] = "unknown"
    audit["error"] = str(exc)[:500]


async def execute_refund(
    session: AsyncSession,
    *,
    payment: Payment,
    actor_id: uuid.UUID | None,
    amount: Decimal,
    reason: str | None,
    return_id: uuid.UUID | None = None,
    mode: RefundMode = "provider",
    locked: bool = False,
    now: datetime | None = None,
) -> Refund:
    """Refund ``amount`` of ``payment`` inside the caller's transaction (the
    returns' refund, lot 4). Never commits.

    * ``provider``: the ``Refund`` is written (« processing ») and flushed
      BEFORE the provider is called, with its own id as the idempotency key;
      the provider's answer makes it completed, pending or failed. A
      :class:`PaymentProviderError` does not raise: the refund is recorded
      « failed » (several payments may be refunded in one transaction, and
      money that already moved on another one must stay recorded);
    * ``manual_pending``: a transfer the team makes by hand — the manual
      provider is not called (it would answer « completed » while no money
      moved); the refund stays « pending » until the team confirms it;
    * ``store_credit``: credited at once to the customer's wallet.

    A completed refund is settled (payment status, ``payment.refunded``).
    A provider error never raises: refused, the refund is « failed »; its
    outcome unknown (an answer lost), it stays « pending », to check.
    """
    if not locked:
        payment = await lock_payment(session, payment.id) or payment
    moment = now or datetime.now(UTC)
    payment_id = payment.id
    already = await crud_refund.get_total_refunded(session, payment_id=payment_id)
    refundable = Decimal(payment.amount) - already
    _check_amount(amount, refundable)

    refund = Refund(
        id=uuid.uuid4(),
        payment_id=payment_id,
        order_id=payment.order_id,
        amount=amount,
        currency=payment.currency,
        reason=reason,
        status="processing",
        return_id=return_id,
        kind="provider",
        created_at=moment,
        created_by_id=actor_id,
    )
    refund.idempotency_key = str(refund.id)
    audit: dict[str, Any] = {
        "amount": str(amount),
        "currency": payment.currency,
        "refund_id": str(refund.id),
    }
    if return_id is not None:
        audit["return_id"] = str(return_id)

    if mode == "store_credit":
        from app.features.payment.services import store_credit

        entry = await store_credit.grant(
            session,
            user_id=payment.user_id,
            amount=amount,
            reason=reason or "Refund",
            currency=payment.currency,
            order_id=payment.order_id,
            admin=SimpleNamespace(id=actor_id),
            payment_id=payment_id,
        )
        refund.kind = "store_credit"
        refund.status = "completed"
        refund.processed_at = moment
        refund.provider_reference = f"wallet:{entry.id}"
    elif mode == "manual_pending":
        refund.kind = "manual"
        refund.status = "pending"
    session.add(refund)
    await session.flush()

    if mode == "provider":
        try:
            provider = get_provider(payment.provider_code)
        except PaymentProviderError as exc:
            raise AppError(
                code="refund.provider_unknown",
                status_code=400,
                message="Unknown payment provider.",
                details={"provider_code": payment.provider_code},
            ) from exc
        logger.warning(
            "Refund %s: asking %s to refund %s %s of payment %s (return %s)",
            refund.id,
            payment.provider_code,
            amount,
            payment.currency,
            payment_id,
            return_id,
        )
        try:
            result = await provider.refund(
                payment_reference=provider.refund_reference(
                    provider_data=dict(payment.provider_data or {}),
                    provider_reference=payment.provider_reference,
                    fallback=str(payment.order_id or payment_id),
                ),
                amount=amount,
                currency=payment.currency,
                reason=reason,
                idempotency_key=refund.idempotency_key,
            )
            refund.status = (
                result.status
                if result.status in ("completed", "pending", "failed")
                else "pending"
            )
            refund.provider_reference = result.provider_reference
            audit["status"] = refund.status
        except PaymentProviderOutcomeUnknown as exc:
            # Sent, answer lost: the provider may have refunded. Never
            # « failed » (a retry would refund twice): pending, to check at
            # the provider, then confirmed or marked failed by the team.
            logger.error(
                "Refund %s: outcome unknown at the provider: %s", refund.id, exc
            )
            _outcome_unknown(refund, audit, exc)
        except PaymentProviderError as exc:
            logger.error("Refund %s failed at the provider: %s", refund.id, exc)
            refund.status = "failed"
            audit["status"] = "failed"
            audit["error"] = str(exc)[:500]
        except AppError as exc:
            if exc.code == PROVIDER_REFUSED_CODE:
                # The gateway answered and refused: nothing moved.
                logger.error("Refund %s refused by the provider: %s", refund.id, exc)
                refund.status = "failed"
                audit["status"] = "failed"
                audit["error"] = str(exc)[:500]
            else:
                logger.exception("Refund %s: provider call broke", refund.id)
                _outcome_unknown(refund, audit, exc)
        except Exception as exc:  # noqa: BLE001 - money may have moved already
            # Whatever broke (transport, an unreadable answer), it must not
            # roll back the refunds of the same transaction that already
            # moved money: recorded, outcome to check.
            logger.exception("Refund %s: provider call broke", refund.id)
            _outcome_unknown(refund, audit, exc)
        if refund.status == "completed":
            refund.processed_at = moment
        session.add(refund)
    else:
        audit["status"] = refund.status

    session.add(
        PaymentValidation(
            payment_id=payment_id,
            action="refund",
            admin_user_id=actor_id,
            reason=reason,
            extra_data=audit,
        )
    )
    if refund.status == "completed":
        await _settle_completed_refund(session, payment=payment, refund=refund)
    else:
        await session.flush()
    return refund


async def refund_payment(
    session: AsyncSession,
    *,
    payment: Payment,
    admin: User,
    amount: Decimal | None = None,
    reason: str | None = None,
) -> RefundOutcome:
    """Refund a captured payment (full when ``amount`` is omitted).

    The payment row is locked until the caller commits (audit 2026-11): two
    admins (or a double click) refunding at once each read the same
    « already refunded » and both went through to the provider.
    """
    locked = (
        await session.exec(
            select(Payment)
            .where(col(Payment.id) == payment.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if locked is not None:
        payment = locked
    # Capture before any commit (expires the ORM instances) -------------------
    payment_total = payment.amount
    payment_id = payment.id
    order_id = payment.order_id
    currency = payment.currency
    provider_code = payment.provider_code
    provider_reference = payment.provider_reference
    provider_data = dict(payment.provider_data or {})
    admin_id = admin.id

    already_refunded = await crud_refund.get_total_refunded(
        session, payment_id=payment_id
    )
    refundable = payment_total - already_refunded
    refund_amount = amount if amount is not None else refundable
    _check_amount(refund_amount, refundable)

    try:
        provider = get_provider(provider_code)
    except PaymentProviderError as exc:
        raise AppError(
            code="refund.provider_unknown",
            status_code=400,
            message="Unknown payment provider.",
            details={"provider_code": provider_code},
        ) from exc

    try:
        result = await provider.refund(
            payment_reference=provider.refund_reference(
                provider_data=provider_data,
                provider_reference=provider_reference,
                fallback=str(order_id or payment_id),
            ),
            amount=refund_amount,
            currency=currency,
            reason=reason,
        )
    except PaymentProviderError as exc:
        raise AppError(
            code="refund.provider_failed",
            status_code=502,
            message="The provider could not refund.",
            details={"payment_id": str(payment_id)},
        ) from exc
    completed = result.status == "completed"
    now = datetime.now(UTC)

    refund = Refund(
        payment_id=payment_id,
        order_id=order_id,
        amount=refund_amount,
        currency=currency,
        reason=reason,
        status=result.status,
        provider_reference=result.provider_reference,
        processed_at=now if completed else None,
        created_at=now,
        created_by_id=admin_id,
    )
    session.add(refund)

    session.add(
        PaymentValidation(
            payment_id=payment_id,
            action="refund",
            admin_user_id=admin_id,
            reason=reason,
            extra_data={
                "amount": str(refund_amount),
                "currency": currency,
                "status": result.status,
                "message": result.message,
            },
        )
    )

    fully_refunded = False
    if completed:
        fully_refunded = await _settle_completed_refund(
            session, payment=payment, refund=refund
        )

    await session.commit()
    await session.refresh(refund)
    return RefundOutcome(
        refund=refund, fully_refunded=fully_refunded, message=result.message
    )
