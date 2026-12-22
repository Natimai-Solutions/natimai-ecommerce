"""Integration tests (real DB): a deposit order from its first payment to its
balance — the initiation guard by payment kind, the capture / rejection /
invoice handlers, the balance request when the goods are received, and the
admin re-send."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.pagination import Pagination
from app.api.routes.admin_orders import request_order_balance
from app.api.routes.admin_price_groups import update_price_group
from app.api.routes.orders_me import list_my_orders
from app.api.routes.payments import _validate_order_for_initiation
from app.core.errors import AppError
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_status import PaymentStatus
from app.features.product.models.price_group import PriceGroup, PriceGroupUpdate
from app.features.user.models.user import User
from app.handlers import order as order_handlers
from app.handlers import payment as payment_handlers

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


async def _seed(session: AsyncSession) -> SimpleNamespace:
    """A PRO group with a 30 % deposit, a buyer in it, and a deposit order of
    1 020 XPF (deposit 306, balance 714) with its pending deposit payment."""
    group = PriceGroup(
        code=f"PRO-{uuid.uuid4().hex[:6]}",
        label="Professionnel",
        deposit_pct=Decimal("30"),
        deposit_fee_pct=Decimal("2"),
    )
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([group, admin])
    await session.flush()
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        full_name="Tehani Buyer",
        is_active=True,
        hashed_password="x",
        price_group_id=group.id,
    )
    statuses = {
        name: OrderStatus(name=name)
        for name in ("Pending", "Paid", "DepositPaid", "Received", "PaymentFailed")
    }
    completed, pending_ps = (
        PaymentStatus(name="Completed"),
        PaymentStatus(name="Pending"),
    )
    session.add_all([buyer, completed, pending_ps, *statuses.values()])
    await session.flush()
    order = Order(
        user_id=buyer.id,
        order_status_id=statuses["Pending"].id,
        order_number=f"CMD-{uuid.uuid4().hex[:6]}",
        currency="XPF",
        subtotal_amount=Decimal("1000"),
        total_fees_amount=Decimal("20"),
        total_amount=Decimal("1020"),
        payment_plan="deposit",
        deposit_amount=Decimal("306"),
        deposit_fee_amount=Decimal("20"),
    )
    session.add(order)
    await session.flush()
    deposit = Payment(
        order_id=order.id,
        user_id=buyer.id,
        amount=Decimal("306"),
        kind="deposit",
        payment_status_id=pending_ps.id,
    )
    session.add(deposit)
    await session.flush()
    # Read every id before the commit expires the instances.
    seed = SimpleNamespace(
        admin=cast(User, SimpleNamespace(id=admin.id)),
        buyer=cast(User, SimpleNamespace(id=buyer.id, price_group_id=group.id)),
        group_id=group.id,
        order_id=order.id,
        deposit_payment_id=deposit.id,
        status_ids={name: s.id for name, s in statuses.items()},
        completed_id=completed.id,
    )
    await session.commit()
    return seed


async def _status_name(session: AsyncSession, order_id: uuid.UUID) -> str | None:
    order = await session.get(Order, order_id)
    assert order is not None
    status = await session.get(OrderStatus, order.order_status_id)
    return status.name if status else None


def _payload(
    seed: SimpleNamespace, payment_id: uuid.UUID, amount: str
) -> dict[str, Any]:
    return {
        "payment_id": str(payment_id),
        "order_id": str(seed.order_id),
        "user_id": str(seed.buyer.id),
        "total_amount": amount,
        "currency": "XPF",
        "provider_code": "payzen",
    }


@pytest.mark.asyncio
async def test_deposit_order_is_paid_in_two_guarded_payments(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(db_session)
    monkeypatch.setattr(
        payment_handlers, "secure_order_stock", AsyncMock(return_value=(0, []))
    )
    issue_invoice = AsyncMock()
    monkeypatch.setattr(payment_handlers, "issue_invoice_for_order", issue_invoice)

    async def guard(amount: str) -> str:
        return await _validate_order_for_initiation(
            db_session,
            order_id=seed.order_id,
            amount=Decimal(amount),
            currency="XPF",
            current_user=seed.buyer,
        )

    # 1. Nothing settled yet: the order accepts the deposit, at its amount only.
    assert await guard("306") == "deposit"
    with pytest.raises(AppError) as wrong:
        await guard("1020")
    assert wrong.value.code == "payment.amount.mismatch"
    assert wrong.value.details["expected_amount"] == "306"

    # 2. The deposit is captured: the order is « acompte versé », the stock is
    #    confirmed, no invoice yet (the capture e-mail is the receipt).
    deposit = await db_session.get(Payment, seed.deposit_payment_id)
    assert deposit is not None
    deposit.payment_status_id = seed.completed_id
    db_session.add(deposit)
    await db_session.commit()
    payload = _payload(seed, seed.deposit_payment_id, "306")
    await payment_handlers.on_payment_captured(db_session, payload)
    await payment_handlers.on_payment_captured_issue_invoice(db_session, payload)
    assert await _status_name(db_session, seed.order_id) == "DepositPaid"
    issue_invoice.assert_not_awaited()

    # 3. Now only the balance is accepted — and while the order is being
    #    fulfilled (Received), a status that refuses any first payment.
    assert await guard("714") == "balance"
    with pytest.raises(AppError):
        await guard("306")
    order = await db_session.get(Order, seed.order_id)
    assert order is not None
    order.order_status_id = seed.status_ids["Received"]
    db_session.add(order)
    await db_session.commit()
    assert await guard("714") == "balance"

    # 4. A refused balance changes nothing on the order.
    balance = Payment(
        order_id=seed.order_id,
        user_id=seed.buyer.id,
        amount=Decimal("714"),
        kind="balance",
    )
    db_session.add(balance)
    await db_session.flush()
    balance_id = balance.id
    await db_session.commit()
    await payment_handlers.on_payment_rejected(
        db_session, _payload(seed, balance_id, "714")
    )
    assert await _status_name(db_session, seed.order_id) == "Received"

    # 5. The balance is captured: settled, invoiced, nothing more to pay.
    settled_balance = await db_session.get(Payment, balance_id)
    assert settled_balance is not None
    settled_balance.payment_status_id = seed.completed_id
    db_session.add(settled_balance)
    await db_session.commit()
    payload = _payload(seed, balance_id, "714")
    await payment_handlers.on_payment_captured(db_session, payload)
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_paid_at is not None
    assert await _status_name(db_session, seed.order_id) == "Received"
    issue_invoice.return_value = SimpleNamespace(
        id=uuid.uuid4(),
        invoice_number="FA-1",
        user_id=seed.buyer.id,
        currency="XPF",
        total_incl_tax=Decimal("1020"),
        total_tax=Decimal("0"),
    )
    await payment_handlers.on_payment_captured_issue_invoice(db_session, payload)
    issue_invoice.assert_awaited_once()
    with pytest.raises(AppError) as done:
        await guard("714")
    assert done.value.code == "payment.order.already_paid"


@pytest.mark.asyncio
async def test_balance_is_requested_once_at_reception_and_resendable_by_admin(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(db_session)
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(order_handlers, "_send_order_email", send)
    payload = {
        "order_id": str(seed.order_id),
        "user_id": str(seed.buyer.id),
        "new_status": "Received",
    }

    await order_handlers.on_order_received_request_balance(db_session, payload)
    send.assert_awaited_once()
    kwargs = send.await_args.kwargs if send.await_args else {}
    assert "714" in kwargs["subject"]
    assert (
        "306" in kwargs["text"]
        and f"/mon-compte/commandes/{seed.order_id}/solde" in kwargs["text"]
    )
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_requested_at is not None

    # The customer sees the balance as due; a replay does not send it twice.
    mine = await list_my_orders(db_session, seed.buyer, Pagination(skip=0, limit=10))
    assert mine.data[0].balance_due and mine.data[0].balance_amount == Decimal("714")
    await order_handlers.on_order_received_request_balance(db_session, payload)
    send.assert_awaited_once()

    # The admin can re-send it; not on a full-payment or settled order.
    result = await request_order_balance(seed.order_id, db_session, seed.admin)
    assert result.sent and result.balance_amount == 714.0
    assert send.await_count == 2
    order = await db_session.get(Order, seed.order_id)
    assert order is not None
    order.balance_paid_at = NOW + timedelta(days=1)
    db_session.add(order)
    await db_session.commit()
    with pytest.raises(AppError) as settled:
        await request_order_balance(seed.order_id, db_session, seed.admin)
    assert settled.value.code == "order.balance.not_due"

    # A full-payment order is never asked for a balance.
    other = Order(
        user_id=seed.buyer.id,
        order_status_id=seed.status_ids["Received"],
        total_amount=Decimal("50"),
    )
    db_session.add(other)
    await db_session.flush()
    other_id = other.id
    await db_session.commit()
    await order_handlers.on_order_received_request_balance(
        db_session, {**payload, "order_id": str(other_id)}
    )
    assert send.await_count == 2


@pytest.mark.asyncio
async def test_admin_edits_the_deposit_policy_of_a_group(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    updated = await update_price_group(
        seed.group_id,
        PriceGroupUpdate(deposit_pct=Decimal("50"), deposit_required=True),
        db_session,
        seed.admin,
    )
    assert updated.deposit_pct == Decimal("50") and updated.deposit_required
    assert updated.deposit_fee_pct == Decimal("2")  # untouched
    with pytest.raises(AppError):
        await update_price_group(
            uuid.uuid4(), PriceGroupUpdate(deposit_pct=None), db_session, seed.admin
        )


@pytest.mark.asyncio
async def test_a_failed_balance_email_is_not_marked_requested(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit 2026-11: the order was stamped « balance requested » before the
    e-mail went out; a failure left it so, with the customer never told."""
    seed = await _seed(db_session)
    monkeypatch.setattr(
        order_handlers, "_send_order_email", AsyncMock(return_value=False)
    )
    monkeypatch.setattr("app.core.runtime_settings.get", AsyncMock(return_value=True))
    payload = {
        "order_id": str(seed.order_id),
        "user_id": str(seed.buyer.id),
        "new_status": "Received",
    }
    with pytest.raises(RuntimeError):  # the outbox retries
        await order_handlers.on_order_received_request_balance(db_session, payload)
    await db_session.rollback()
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_requested_at is None


@pytest.mark.asyncio
async def test_a_deposit_order_is_paid_with_one_method_and_closes_the_others(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relecture du 17/11/2026. The balance follows the method that settled
    the deposit (its fee is spread over both parts) — another one comes back
    only when that method can no longer be used. And the payment that
    settles a part closes the others still waiting on it: a transfer
    announced, then the part paid otherwise, stayed « en attente »."""
    from app.features.payment.models.payment_method import PaymentMethod

    seed = await _seed(db_session)
    monkeypatch.setattr(
        payment_handlers, "secure_order_stock", AsyncMock(return_value=(0, []))
    )
    monkeypatch.setattr(
        "app.features.payment.services.eligibility.unavailable_providers",
        AsyncMock(return_value=set()),
    )
    transfer = PaymentMethod(name="Virement", provider_code="manual_transfer")
    cheque = PaymentMethod(name="Chèque", provider_code="manual_check")
    waiting_status = PaymentStatus(name="AwaitingValidation")
    db_session.add_all([transfer, cheque, waiting_status])
    await db_session.flush()
    transfer_id, cheque_id = transfer.id, cheque.id
    deposit = await db_session.get(Payment, seed.deposit_payment_id)
    assert deposit is not None
    deposit.payment_method_id = transfer_id
    deposit.payment_status_id = seed.completed_id
    # A second deposit announced by cheque, never honoured.
    announced = Payment(
        order_id=seed.order_id,
        user_id=seed.buyer.id,
        amount=Decimal("306"),
        kind="deposit",
        payment_method_id=cheque_id,
        payment_status_id=waiting_status.id,
    )
    db_session.add_all([deposit, announced])
    await db_session.flush()
    announced_id = announced.id
    await db_session.commit()

    await payment_handlers.on_payment_captured(
        db_session, _payload(seed, seed.deposit_payment_id, "306")
    )
    db_session.expire_all()
    closed = await db_session.get(Payment, announced_id)
    assert closed is not None
    closed_status = await db_session.get(PaymentStatus, closed.payment_status_id)
    assert closed_status is not None and closed_status.name == "Cancelled"
    assert await _status_name(db_session, seed.order_id) == "DepositPaid"

    async def guard(method_id: uuid.UUID) -> str:
        return await _validate_order_for_initiation(
            db_session,
            order_id=seed.order_id,
            amount=Decimal("714"),
            currency="XPF",
            current_user=seed.buyer,
            payment_method_id=method_id,
        )

    assert await guard(transfer_id) == "balance"
    with pytest.raises(AppError) as other:
        await guard(cheque_id)
    assert other.value.code == "payment.method.must_match"
    assert other.value.details["payment_method_name"] == "Virement"

    # The deposit's method is switched off: the customer is not left stuck.
    method = await db_session.get(PaymentMethod, transfer_id)
    assert method is not None
    method.is_admin_active = False
    db_session.add(method)
    await db_session.commit()
    assert await guard(cheque_id) == "balance"


@pytest.mark.asyncio
async def test_a_waiting_payment_with_money_received_is_kept_and_alerted(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relecture du 17/11/2026: a waiting payment that already carries a
    receipt is not closed (only a person can refund it or move it to the
    balance) — and the shop is now told, not only a log line."""
    from app.features.payment.models.payment_method import PaymentMethod
    from app.features.payment.models.payment_receipt import PaymentReceipt

    seed = await _seed(db_session)
    monkeypatch.setattr(
        payment_handlers, "secure_order_stock", AsyncMock(return_value=(0, []))
    )
    alerts = AsyncMock(return_value=True)
    monkeypatch.setattr("app.core.alerting.send_alert", alerts)
    cheque = PaymentMethod(name="Chèque", provider_code="manual_check")
    waiting_status = PaymentStatus(name="AwaitingValidation")
    db_session.add_all([cheque, waiting_status])
    await db_session.flush()
    deposit = await db_session.get(Payment, seed.deposit_payment_id)
    assert deposit is not None
    deposit.payment_status_id = seed.completed_id
    # Cheque announced for the deposit, half of it already cashed at the counter.
    announced = Payment(
        order_id=seed.order_id,
        user_id=seed.buyer.id,
        amount=Decimal("306"),
        kind="deposit",
        payment_method_id=cheque.id,
        payment_status_id=waiting_status.id,
    )
    db_session.add_all([deposit, announced])
    await db_session.flush()
    announced_id, waiting_id = announced.id, waiting_status.id
    db_session.add(
        PaymentReceipt(
            payment_id=announced_id,
            order_id=seed.order_id,
            amount=Decimal("150"),
            method="cash",
            received_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    await payment_handlers.on_payment_captured(
        db_session, _payload(seed, seed.deposit_payment_id, "306")
    )

    db_session.expire_all()
    kept = await db_session.get(Payment, announced_id)
    assert kept is not None and kept.payment_status_id == waiting_id
    alerts.assert_awaited_once()
    assert alerts.await_args is not None
    message = alerts.await_args.args[0]
    assert "150" in message and "versements reçus" in message


@pytest.mark.asyncio
async def test_an_erased_customer_is_not_asked_for_the_balance_forever(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of 17/11/2026: the e-mail to an erased account can never go;
    the handler retried until it gave up and alerted for nothing."""
    from app.features.user.services.privacy import anonymised_email

    seed = await _seed(db_session)
    buyer = await db_session.get(User, seed.buyer.id)
    assert buyer is not None
    buyer.email = anonymised_email(buyer.id)
    db_session.add(buyer)
    await db_session.commit()
    send = AsyncMock(return_value=False)
    monkeypatch.setattr(order_handlers, "_send_order_email", send)
    monkeypatch.setattr("app.core.runtime_settings.get", AsyncMock(return_value=True))

    await order_handlers.on_order_received_request_balance(
        db_session,
        {
            "order_id": str(seed.order_id),
            "user_id": str(seed.buyer.id),
            "new_status": "Received",
        },
    )  # no RuntimeError: nothing to retry

    send.assert_not_awaited()
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_requested_at is None
