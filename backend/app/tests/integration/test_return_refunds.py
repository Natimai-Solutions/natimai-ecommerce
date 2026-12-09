"""Returns, lot 4 (12/2026), on a real database: the refund of a received
return — amounts per line (cumulative proration, deduction, fees once per
order, return postage), the allocation over the order's payments (card,
manual transfer, store credit), the locks (double refund, concurrency),
provider failures and their retry, deposit orders, the one credit note per
return (lines, tax per rate, integrity chain), the e-mails and the roles."""

from __future__ import annotations

import asyncio
import importlib.util
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import Response
from fastapi.routing import APIRoute
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import deps
from app.api.routes import admin_orders, returns_me
from app.api.routes import admin_returns as admin
from app.core.config import settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.invoice.models.credit_note import CreditNote
from app.features.invoice.models.invoice import Invoice
from app.features.invoice.services.credit_note_service import (
    issue_credit_note_for_refund,
)
from app.features.invoice.services.integrity import compute_hash, verify_chains
from app.features.invoice.services.invoice_service import issue_invoice_for_order
from app.features.invoice.services.pdf import render_credit_note_html
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_receipt import PaymentReceipt
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.models.refund import Refund
from app.features.payment.models.store_credit import StoreCreditEntry
from app.features.payment.providers import paypal as paypal_module
from app.features.payment.providers.base import (
    PaymentProviderError,
    PaymentProviderOutcomeUnknown,
    RefundResult,
)
from app.features.payment.providers.paypal import PaypalProvider
from app.features.payment.providers.payzen import PayzenProvider
from app.features.payment.services import deposit, store_credit
from app.features.payment.services.refund_service import (
    confirm_pending_refunds,
    refund_payment,
)
from app.features.product.models.product import Product
from app.features.product.models.tax_rate import TaxRate
from app.features.returns.models import (
    ReturnRequest,
    ReturnRequestLine,
    ReturnStatus,
)
from app.features.returns.services import refunds as refunding
from app.features.returns.services.iban import encrypt_iban, mask_iban
from app.features.system.models.audit_log import AdminAuditEntry
from app.features.user.models.user import User
from app.handlers import order as order_handlers
from app.handlers import payment as payment_handlers
from app.handlers import returns as return_handlers
from app.outbox.models import OutboxEvent

GOOD_IBAN = "FR76 3000 6000 0112 3456 7890 189"
FEES_RATE = Decimal("13")


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )
    monkeypatch.setattr(settings, "PAYZEN_API_REFUND_ENABLED", True)


# --- Provider stand-in ----------------------------------------------------------


class FakeProvider:
    """PayZen and PayPal refunds, as the refund core calls them."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        #: Payment references whose next refund raises.
        self.fail_once: set[str] = set()
        #: Payment references whose refunds raise this, every time.
        self.errors: dict[str, BaseException] = {}
        self.status = "completed"

    async def refund(self, **kwargs: Any) -> RefundResult:
        self.calls.append(kwargs)
        reference = kwargs["payment_reference"]
        if reference in self.fail_once:
            self.fail_once.discard(reference)
            raise PaymentProviderError("provider down")
        if reference in self.errors:
            raise self.errors[reference]
        return RefundResult(
            status=self.status,
            provider_reference=f"rf-{len(self.calls)}",
            message="ok",
        )


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()

    async def refund(_self: Any, **kwargs: Any) -> RefundResult:
        return await fake.refund(**kwargs)

    for cls in (PayzenProvider, PaypalProvider):
        monkeypatch.setattr(cls, "refund", refund)
    return fake


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(refunding, "alert", sent)
    monkeypatch.setattr(return_handlers, "alert", sent)
    return sent


# --- Seed -----------------------------------------------------------------------


@dataclass(frozen=True)
class LineSpec:
    price: str
    quantity: int
    rate: str = "16"
    discount: str = "0"


@dataclass(frozen=True)
class PaymentSpec:
    provider: str
    amount: str
    kind: str = "full"
    status: str = "Completed"
    #: Minutes ago: the newest is refunded first within its group.
    age: int = 60


@dataclass
class Seed:
    buyer: User
    accountant: User
    order_id: uuid.UUID
    line_ids: list[uuid.UUID]
    payment_ids: list[uuid.UUID]
    buyer_id: uuid.UUID
    accountant_id: uuid.UUID


async def _status_id(session: AsyncSession, model: Any, name: str) -> uuid.UUID:
    row = (await session.exec(select(model).where(col(model.name) == name))).first()
    if row is None:
        row = model(name=name)
        session.add(row)
        await session.flush()
    status_id: uuid.UUID = row.id
    return status_id


async def _tax_rate(
    session: AsyncSession, rate: str, code: str | None = None
) -> uuid.UUID:
    code = code or f"TVA_{rate.replace('.', '_')}_{uuid.uuid4().hex[:4]}"
    row = (await session.exec(select(TaxRate).where(col(TaxRate.code) == code))).first()
    if row is None:
        row = TaxRate(
            code=code,
            label=f"TVA {rate} %",
            rate_pct=Decimal(rate),
            territory_code="PF",
            valid_from=date(2020, 1, 1),
        )
        session.add(row)
        await session.flush()
    rate_id: uuid.UUID = row.id
    return rate_id


async def _staff(session: AsyncSession, role: str | None) -> User:
    user = User(
        email=f"{role or 'admin'}+{uuid.uuid4().hex[:8]}@test.local",
        full_name=f"Equipe {role or 'admin'}",
        is_active=True,
        hashed_password="x",
        staff_role=role,
        is_superuser=role is None,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def _seed(
    session: AsyncSession,
    *,
    lines: list[LineSpec],
    payments: list[PaymentSpec] | None = None,
    shipping_fee: str = "0",
    payment_fee: str = "0",
    invoice: bool = True,
    plan: str = "full",
    deposit_amount: str | None = None,
) -> Seed:
    buyer = User(
        email=f"client+{uuid.uuid4().hex[:8]}@test.local",
        full_name="Client Test",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    session.add(buyer)
    await session.flush()
    await _tax_rate(session, str(FEES_RATE), code=settings.INVOICE_FEES_TAX_CODE)
    for name in (
        "Completed",
        "Refunded",
        "PartiallyRefunded",
        "Authorized",
        "Pending",
        "Cancelled",
    ):
        await _status_id(session, PaymentStatus, name)
    subtotal = sum((Decimal(s.price) * s.quantity for s in lines), Decimal(0))
    discount = sum((Decimal(s.discount) for s in lines), Decimal(0))
    fees = Decimal(shipping_fee) + Decimal(payment_fee)
    total = subtotal - discount + fees
    order = Order(
        user_id=buyer.id,
        order_status_id=await _status_id(session, OrderStatus, "Delivered"),
        order_number=f"CMD-2026-{uuid.uuid4().int % 100000:05d}",
        currency="XPF",
        subtotal_amount=subtotal,
        discount_amount=discount,
        shipping_fee_amount=Decimal(shipping_fee),
        payment_fee_amount=Decimal(payment_fee),
        total_fees_amount=fees,
        total_amount=total,
        locale="fr",
        payment_plan=plan,
        deposit_amount=Decimal(deposit_amount or 0),
        delivered_at=utcnow() - timedelta(days=2),
    )
    session.add(order)
    await session.flush()
    line_ids: list[uuid.UUID] = []
    for index, spec in enumerate(lines):
        product = Product(
            name=f"Article {index + 1}",
            base_price=Decimal(spec.price),
            supplier_name="shop",
            supplier_sku=f"A{index}-{uuid.uuid4().hex[:6]}",
        )
        session.add(product)
        await session.flush()
        line = OrderLine(
            order_id=order.id,
            product_id=product.id,
            quantity=spec.quantity,
            unit_price=Decimal(spec.price),
            discount_amount=Decimal(spec.discount),
            tax_rate_id=await _tax_rate(session, spec.rate),
        )
        session.add(line)
        await session.flush()
        line_ids.append(line.id)
    payment_ids: list[uuid.UUID] = []
    now = utcnow()
    for index, pay in enumerate(payments or [PaymentSpec("payzen", str(total))]):
        payment = Payment(
            order_id=order.id,
            user_id=buyer.id,
            amount=Decimal(pay.amount),
            currency="XPF",
            provider_code=pay.provider,
            provider_reference=f"ref-{index}",
            provider_data={"capture_id": f"ref-{index}"},
            kind=pay.kind,
            payment_status_id=await _status_id(session, PaymentStatus, pay.status),
            created_at=now - timedelta(minutes=pay.age),
        )
        session.add(payment)
        await session.flush()
        payment_ids.append(payment.id)
    order_id = order.id
    await session.commit()
    if invoice:
        await issue_invoice_for_order(session, order_id=order_id)
    accountant = await _staff(session, "accountant")
    await session.refresh(buyer)
    return Seed(
        buyer, accountant, order_id, line_ids, payment_ids, buyer.id, accountant.id
    )


async def _return(
    session: AsyncSession,
    seed: Seed,
    *,
    received: list[tuple[int, int]],
    reason: str = "withdrawal",
    condition: str = "resellable",
    iban: bool = False,
) -> uuid.UUID:
    """A received return: (index of the order line, units received)."""
    now = utcnow()
    request = ReturnRequest(
        number=f"RET-2026-{uuid.uuid4().int % 100000:05d}",
        order_id=seed.order_id,
        user_id=seed.buyer_id,
        reason=reason,
        status=ReturnStatus.RECEIVED.value,
        requested_at=now,
        received_at=now,
        locale="fr",
        iban_encrypted=encrypt_iban(GOOD_IBAN) if iban else None,
        iban_masked=mask_iban(GOOD_IBAN) if iban else None,
        iban_holder="Client Test" if iban else None,
    )
    session.add(request)
    await session.flush()
    for index, units in received:
        session.add(
            ReturnRequestLine(
                return_request_id=request.id,
                order_line_id=seed.line_ids[index],
                quantity=max(units, 1),
                received_quantity=units,
                condition=condition if units else None,
            )
        )
    return_id = request.id
    await session.commit()
    return return_id


async def _fresh(session: AsyncSession, user: User) -> User:
    await session.refresh(user)
    return user


async def _refund(
    session: AsyncSession, seed: Seed, return_id: uuid.UUID, **body: Any
) -> admin.AdminReturnDetail:
    return await admin.refund(
        return_id,
        admin.ReturnRefundIn(**body),
        session,
        await _fresh(session, seed.accountant),
    )


async def _refused(
    session: AsyncSession, seed: Seed, return_id: uuid.UUID, **body: Any
) -> AppError:
    with pytest.raises(AppError) as caught:
        await _refund(session, seed, return_id, **body)
    await session.rollback()
    return caught.value


async def _events(session: AsyncSession, event_type: str) -> list[dict[str, Any]]:
    rows = (
        await session.exec(
            select(OutboxEvent)
            .where(col(OutboxEvent.type) == event_type)
            .order_by(col(OutboxEvent.created_at))
        )
    ).all()
    return [dict(row.payload) for row in rows]


async def _proposal(
    session: AsyncSession, seed: Seed, return_id: uuid.UUID
) -> admin.AdminRefundProposal:
    return await admin.get_refund_proposal(
        return_id, session, await _fresh(session, seed.accountant)
    )


async def _return_refunds(session: AsyncSession, return_id: uuid.UUID) -> list[Refund]:
    session.expire_all()
    return list(
        (
            await session.exec(
                select(Refund)
                .where(col(Refund.return_id) == return_id)
                .order_by(col(Refund.created_at), col(Refund.id))
            )
        ).all()
    )


async def _issue_note(session: AsyncSession, return_id: uuid.UUID) -> CreditNote:
    for payload in await _events(session, refunding.EVENT_RETURN_REFUNDED):
        if payload["return_id"] == str(return_id):
            await return_handlers.on_return_refunded_issue_credit_note(session, payload)
    session.expire_all()
    note = (
        await session.exec(
            select(CreditNote).where(
                col(CreditNote.refund_id).in_(
                    select(Refund.id).where(col(Refund.return_id) == return_id)
                )
            )
        )
    ).one()
    return note


# --- Amounts and the card -------------------------------------------------------


@pytest.mark.asyncio
async def test_withdrawal_of_the_whole_order_refunds_lines_fees_and_issues_one_note(
    db_session: AsyncSession,
    provider: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed = await _seed(
        db_session,
        lines=[
            LineSpec("10000", 2, rate="16", discount="1000"),
            LineSpec("3000", 1, rate="5"),
        ],
        shipping_fee="800",
        payment_fee="200",
    )
    return_id = await _return(db_session, seed, received=[(0, 2), (1, 1)])

    proposal = await _proposal(db_session, seed, return_id)
    assert sorted(line.amount for line in proposal.lines) == [
        Decimal(3000),
        Decimal(19000),
    ]
    assert all(line.source == "invoice" for line in proposal.lines)
    assert proposal.whole_order_returned and proposal.fees_default
    assert proposal.fees_available == Decimal(1000)
    assert proposal.default_total == Decimal(23000)
    assert proposal.blockers == []
    assert [(p.kind, p.amount) for p in proposal.payments] == [
        ("provider", Decimal(23000))
    ]

    detail = await _refund(db_session, seed, return_id, expected_total=Decimal(23000))
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(23000)
    assert detail.credited_amount == Decimal(23000)
    assert detail.fees_amount == Decimal(1000)
    assert [r.status for r in detail.refunds] == ["completed"]
    # The refund's own id is the provider's idempotency key.
    assert provider.calls[0]["idempotency_key"] == str(detail.refunds[0].id)
    assert provider.calls[0]["amount"] == Decimal(23000)

    # The per-refund handlers step aside: no prorated note, no e-mail.
    (payload,) = await _events(db_session, "payment.refunded")
    assert payload["return_id"] == str(return_id) and payload["fully_refunded"]
    await payment_handlers.on_payment_refunded_issue_credit_note(db_session, payload)
    assert (
        await db_session.exec(select(func.count()).select_from(CreditNote))
    ).one() == 0
    mails = AsyncMock()
    monkeypatch.setattr(order_handlers, "_send_order_email", mails)
    await order_handlers.on_payment_refunded_customer(db_session, payload)
    mails.assert_not_awaited()
    # The order is fully refunded (no deduction).
    await payment_handlers.on_payment_refunded(db_session, payload)
    order = await db_session.get(Order, seed.order_id)
    assert order is not None
    status = await db_session.get(OrderStatus, order.order_status_id)
    assert status is not None and status.name == "Refunded"

    # One credit note for the return: its lines, the fees, VAT per rate.
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(23000)
    assert note.total_excl_tax + note.total_tax == Decimal(23000)
    assert note.reason == f"Return {detail.number}"
    snapshot = note.snapshot
    assert snapshot["return_request"]["number"] == detail.number
    assert sorted(
        (line["quantity"], line["net_incl_tax"]) for line in snapshot["lines"]
    ) == [(1, "3000"), (2, "19000")]
    assert snapshot["fees_line"]["net_incl_tax"] == "1000"
    breakdown = {
        row["rate_pct"]: row["total_incl_tax"] for row in snapshot["tax_breakdown"]
    }
    assert breakdown == {"5": "3000", "13": "1000", "16": "19000"}
    assert snapshot["is_full_refund"] is True

    # Integrity: the stored note hashes the same after the JSON round trip.
    note_id = note.id
    db_session.expire_all()
    stored = await db_session.get(CreditNote, note_id)
    assert stored is not None and stored.previous_hash is not None
    assert compute_hash(stored, stored.previous_hash) == stored.chain_hash
    assert all(report.intact for report in await verify_chains(db_session))
    html = render_credit_note_html(stored)
    assert "Articles retournés" in html and "Article 1" in html
    assert "Frais de livraison et de paiement" in html
    assert detail.number in html

    # Replays issue nothing more.
    await _issue_note(db_session, return_id)
    assert (
        await db_session.exec(select(func.count()).select_from(CreditNote))
    ).one() == 1

    # The customer's e-mail, once, and the customer's view.
    async def setting(key: str, _session: Any = None) -> Any:
        return {"notifications_email_enabled": True}.get(key)

    sent = AsyncMock()
    monkeypatch.setattr("app.core.runtime_settings.get", setting)
    monkeypatch.setattr(return_handlers, "send_email", sent)
    (refunded,) = await _events(db_session, refunding.EVENT_RETURN_REFUNDED)
    await return_handlers.on_return_refunded_customer(db_session, refunded)
    assert sent.await_args is not None
    mail = sent.await_args.kwargs
    assert "remboursé" in mail["subject"] and "23" in mail["text"]
    view = await returns_me.get_my_return(
        return_id, db_session, await _fresh(db_session, seed.buyer)
    )
    assert view.refund_state == "refunded" and view.credit_note_id == note_id
    assert view.refund_amount == Decimal(23000)
    staff_view = await admin.get_return(
        return_id, db_session, await _fresh(db_session, seed.accountant)
    )
    assert staff_view.credit_note is not None
    assert staff_view.credit_note.id == note_id and staff_view.actions == []


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_partial_returns_prorate_cumulatively_with_a_deduction(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session, lines=[LineSpec("10000", 3, discount="1000")], shipping_fee="500"
    )
    first = await _return(
        db_session, seed, received=[(0, 1)], reason="defect", condition="damaged"
    )
    line_id = seed.line_ids[0]

    too_much = await _refused(
        db_session,
        seed,
        first,
        line_deductions=[{"order_line_id": line_id, "amount": "10000"}],
        deduction_reason="Rayé",
    )
    assert too_much.code == "return.refund.deduction_invalid"
    no_reason = await _refused(
        db_session,
        seed,
        first,
        line_deductions=[{"order_line_id": line_id, "amount": "2000"}],
    )
    assert no_reason.code == "return.refund.deduction_reason_required"
    changed = await _refused(db_session, seed, first, expected_total="1")
    assert changed.code == "return.refund.proposal_changed"

    proposal = await _proposal(db_session, seed, first)
    # 29 000 net for 3 units: one unit is worth 9 667 (rounded).
    assert proposal.lines[0].amount == Decimal(9667)
    assert not proposal.fees_default and not proposal.whole_order_returned

    detail = await _refund(
        db_session,
        seed,
        first,
        line_deductions=[{"order_line_id": line_id, "amount": "2000"}],
        deduction_reason="Coque rayée",
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(7667)
    assert detail.deduction_amount == Decimal(2000)
    assert detail.lines[0].refund_amount == Decimal(7667)
    (payload,) = await _events(db_session, "payment.refunded")
    assert payload["fully_refunded"] is False

    note = await _issue_note(db_session, first)
    assert note.total_incl_tax == Decimal(7667)
    (line,) = note.snapshot["lines"]
    assert (line["amount_incl_tax"], line["deduction_incl_tax"]) == ("9667", "2000")
    assert note.snapshot["deduction_reason"] == "Coque rayée"
    assert "Décote : Coque rayée" in render_credit_note_html(note)

    # The two other units: exactly the rest of the line, no cent lost.
    second = await _return(db_session, seed, received=[(0, 2)], reason="withdrawal")
    proposal = await _proposal(db_session, seed, second)
    assert proposal.lines[0].amount == Decimal(29000 - 9667)
    # The whole order is back: a withdrawal gives the fees back by default.
    assert proposal.whole_order_returned and proposal.fees_default
    detail = await _refund(db_session, seed, second)
    assert detail.refund_amount == Decimal(19333 + 500)
    note = await _issue_note(db_session, second)
    assert note.total_incl_tax == Decimal(19833)
    # The order kept the deduction: not fully refunded.
    order = await db_session.get(Order, seed.order_id)
    assert order is not None
    status = await db_session.get(OrderStatus, order.order_status_id)
    assert status is not None and status.name == "Delivered"


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_fees_go_back_once_and_return_shipping_stays_off_the_note(
    db_session: AsyncSession,
) -> None:
    # The third article stays with the customer: the return postage
    # reimbursed is drawn on the payments too (see the changelog).
    seed = await _seed(
        db_session,
        lines=[LineSpec("5000", 1), LineSpec("4000", 1), LineSpec("2000", 1)],
        shipping_fee="1000",
    )
    withdrawal = await _return(db_session, seed, received=[(0, 1)])
    refused = await _refused(db_session, seed, withdrawal, return_shipping_amount="300")
    assert refused.code == "return.refund.return_shipping_refused"
    # A defect: the shop pays the return postage; the fees are ticked by hand.
    defect = await _return(db_session, seed, received=[(1, 1)], reason="defect")
    detail = await _refund(
        db_session, seed, defect, include_fees=True, return_shipping_amount="700"
    )
    assert detail.fees_amount == Decimal(1000)
    assert detail.credited_amount == Decimal(5000)
    assert detail.refund_amount == Decimal(5700)
    note = await _issue_note(db_session, defect)
    assert note.total_incl_tax == Decimal(5000)

    # The fees already went back with the defect's refund.
    proposal = await _proposal(db_session, seed, withdrawal)
    assert not proposal.whole_order_returned and proposal.fees_available == 0
    assert not proposal.fees_default
    again = await _refused(db_session, seed, withdrawal, include_fees=True)
    assert again.code == "return.refund.fees_unavailable"
    detail = await _refund(db_session, seed, withdrawal)
    assert detail.refund_amount == Decimal(5000)

    # Nothing received: nothing to refund.
    seed2 = await _seed(db_session, lines=[LineSpec("1000", 1)])
    empty = await _return(db_session, seed2, received=[(0, 0)])
    nothing = await _refused(db_session, seed2, empty)
    assert nothing.code == "return.refund.nothing_to_refund"


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_caps_a_goodwill_refund_and_the_invoice(db_session: AsyncSession) -> None:
    seed = await _seed(db_session, lines=[LineSpec("10000", 1)])
    payment = await db_session.get(Payment, seed.payment_ids[0])
    assert payment is not None
    # A goodwill refund outside any return, before the parcel came back:
    # still prorated over the invoice, its own credit note, as before.
    outcome = await refund_payment(
        db_session,
        payment=payment,
        admin=await _fresh(db_session, seed.accountant),
        amount=Decimal(4000),
        reason="Geste",
    )
    assert outcome.refund.return_id is None and outcome.refund.kind == "provider"
    note = await issue_credit_note_for_refund(db_session, refund_id=outcome.refund.id)
    assert note.total_incl_tax == Decimal(4000) and "lines" not in note.snapshot
    (payload,) = await _events(db_session, "payment.refunded")
    assert payload["return_id"] is None

    return_id = await _return(db_session, seed, received=[(0, 1)])
    proposal = await _proposal(db_session, seed, return_id)
    assert proposal.other_refunds == Decimal(4000)
    assert proposal.refundable == Decimal(6000)
    assert proposal.invoice_available == Decimal(6000)
    refused = await _refused(db_session, seed, return_id)
    assert refused.code == "return.refund.exceeds_refundable"
    assert refused.details["refundable"] == "6000"


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_an_old_invoice_line_is_matched_or_falls_back_to_the_order(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session, lines=[LineSpec("1000", 2), LineSpec("2000", 1)])
    invoice = (
        await db_session.exec(
            select(Invoice).where(col(Invoice.order_id) == seed.order_id)
        )
    ).one()
    snapshot = dict(invoice.snapshot)
    lines = [dict(line) for line in snapshot["lines"]]
    for line in lines:
        line.pop("order_line_id")
        line.pop("product_id")
    # The first article's line is now ambiguous (two identical lines).
    (first,) = [line for line in lines if line["description"] == "Article 1"]
    snapshot["lines"] = [*lines, dict(first)]
    invoice.snapshot = snapshot
    db_session.add(invoice)
    await db_session.commit()

    return_id = await _return(db_session, seed, received=[(0, 1), (1, 1)])
    proposal = await _proposal(db_session, seed, return_id)
    assert sorted((line.source, line.amount) for line in proposal.lines) == [
        ("invoice", Decimal(2000)),
        ("order", Decimal(1000)),
    ]


# --- Payments -------------------------------------------------------------------


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_card_first_then_store_credit_with_its_own_note(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("1000", 10)],
        payments=[
            PaymentSpec("store_credit", "3000", age=90),
            PaymentSpec("payzen", "7000", age=60),
        ],
    )
    first = await _return(db_session, seed, received=[(0, 5)])
    proposal = await _proposal(db_session, seed, first)
    assert [(p.kind, p.amount) for p in proposal.payments] == [
        ("provider", Decimal(5000))
    ]
    # Every payment the refund could draw on, in allocation order, with what
    # it can still give back: the screen spreads a changed total the same way.
    assert [(p.kind, p.amount) for p in proposal.sources] == [
        ("provider", Decimal(7000)),
        ("store_credit", Decimal(3000)),
    ]
    assert not proposal.balance_given_up
    await _refund(db_session, seed, first)
    second = await _return(db_session, seed, received=[(0, 5)])
    detail = await _refund(db_session, seed, second)
    assert detail.status == ReturnStatus.REFUNDED.value
    assert sorted((r.kind, r.amount) for r in detail.refunds) == [
        ("provider", Decimal(2000)),
        ("store_credit", Decimal(3000)),
    ]
    entry = (
        await db_session.exec(
            select(StoreCreditEntry).where(
                col(StoreCreditEntry.user_id) == seed.buyer_id,
                col(StoreCreditEntry.kind) == "grant",
            )
        )
    ).one()
    assert entry.amount == Decimal(3000) and entry.payment_id == seed.payment_ids[0]
    note = await _issue_note(db_session, second)
    assert note.total_incl_tax == Decimal(5000)
    first_note = await _issue_note(db_session, first)
    assert first_note.total_incl_tax == Decimal(5000)


@pytest.mark.asyncio
async def test_an_order_paid_with_store_credit_gets_it_back_and_a_note(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    """A gift card redeems into store credit: the same path."""
    seed = await _seed(
        db_session,
        lines=[LineSpec("2500", 2)],
        payments=[PaymentSpec("store_credit", "5000")],
    )
    return_id = await _return(db_session, seed, received=[(0, 2)])
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUNDED.value
    assert [r.kind for r in detail.refunds] == ["store_credit"]
    assert provider.calls == []
    balance = (
        await db_session.exec(
            select(func.sum(StoreCreditEntry.amount)).where(
                col(StoreCreditEntry.user_id) == seed.buyer_id
            )
        )
    ).one()
    assert Decimal(balance) == Decimal(5000)
    payment = await db_session.get(Payment, seed.payment_ids[0])
    assert payment is not None
    status = await db_session.get(PaymentStatus, payment.payment_status_id)
    assert status is not None and status.name == "Refunded"
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(5000)


@pytest.mark.asyncio
async def test_a_transfer_waits_for_the_team_then_the_iban_is_erased(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("6000", 1)],
        payments=[PaymentSpec("manual_transfer", "6000")],
    )
    no_iban = await _return(db_session, seed, received=[(0, 1)])
    proposal = await _proposal(db_session, seed, no_iban)
    assert proposal.blockers == ["return.refund.iban_missing"]
    missing = await _refused(db_session, seed, no_iban)
    assert missing.code == "return.refund.iban_missing"
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, no_iban)
    assert request is not None
    # Lot 4 tests a second request on the same line: close the first.
    request.status = ReturnStatus.CLOSED.value
    db_session.add(request)
    await db_session.commit()

    return_id = await _return(db_session, seed, received=[(0, 1)], iban=True)
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    assert [(r.kind, r.status) for r in detail.refunds] == [("manual", "pending")]
    assert set(detail.actions) == {
        "confirm_transfer",
        "reveal_iban",
        "mark_refund_failed",
    }
    assert provider.calls == []
    assert await _events(db_session, "payment.refunded") == []
    support = await _staff(db_session, "customer_service")
    seen = await admin.get_return(
        return_id, db_session, await _fresh(db_session, support)
    )
    assert seen.actions == []

    # Only the accountant (and the superusers) read it, each time audited.
    with pytest.raises(AppError) as forbidden:
        await deps.get_current_returns_refunder(support)
    assert forbidden.value.status_code == 403
    response = Response()
    revealed = await admin.reveal_iban(
        return_id, db_session, await _fresh(db_session, seed.accountant), response
    )
    assert revealed.iban == GOOD_IBAN.replace(" ", "")
    assert response.headers["Cache-Control"] == "no-store"
    audit_rows = (
        await db_session.exec(
            select(AdminAuditEntry).where(
                col(AdminAuditEntry.event) == "return.iban_revealed"
            )
        )
    ).all()
    assert len(audit_rows) == 1 and audit_rows[0].actor_id == seed.accountant_id

    detail = await admin.confirm_transfer(
        return_id,
        admin.ConfirmTransferIn(transfer_reference="VIR-123"),
        db_session,
        await _fresh(db_session, seed.accountant),
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.iban_masked is None and detail.iban_holder is None
    assert detail.iban_erased_at is not None
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None and request.iban_encrypted is None
    (refund,) = await _return_refunds(db_session, return_id)
    assert refund.provider_reference == "VIR-123"
    with pytest.raises(AppError) as gone:
        await admin.reveal_iban(
            return_id, db_session, await _fresh(db_session, seed.accountant), Response()
        )
    assert gone.value.code == "return.iban_unavailable"
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(6000)
    (refunded,) = await _events(db_session, refunding.EVENT_RETURN_REFUNDED)
    assert refunded["iban_masked"] == mask_iban(GOOD_IBAN)
    assert refunded["refund_kinds"] == ["manual"]


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_an_authorised_payment_must_be_captured_first(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("1000", 1)],
        payments=[PaymentSpec("payzen", "1000", status="Authorized")],
        invoice=False,
    )
    return_id = await _return(db_session, seed, received=[(0, 1)])
    refused = await _refused(db_session, seed, return_id)
    assert refused.code == "return.refund.payment_not_captured"
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None and request.status == ReturnStatus.RECEIVED.value
    assert request.refund_amount is None
    assert await _return_refunds(db_session, return_id) == []


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_deposit_with_an_unpaid_balance(db_session: AsyncSession) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("5000", 2)],
        shipping_fee="1000",
        payments=[
            PaymentSpec("payzen", "3000", kind="deposit", age=90),
            PaymentSpec("payzen", "8000", kind="balance", status="Pending", age=30),
        ],
        invoice=False,
        plan="deposit",
        deposit_amount="3000",
    )
    partial = await _return(db_session, seed, received=[(0, 1)])
    refused = await _refused(db_session, seed, partial)
    assert refused.code == "return.refund.balance_unpaid"
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, partial)
    assert request is not None
    request.status = ReturnStatus.CLOSED.value
    db_session.add(request)
    await db_session.commit()

    whole = await _return(db_session, seed, received=[(0, 2)])
    proposal = await _proposal(db_session, seed, whole)
    assert proposal.blockers == [] and proposal.default_total == Decimal(3000)
    assert proposal.balance_given_up
    detail = await _refund(db_session, seed, whole)
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(3000)
    db_session.expire_all()
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_cancelled_at is not None
    assert not deposit.balance_due(order)
    assert deposit.next_payment_kind(order, {"deposit": Decimal(3000)}) is None
    balance = await db_session.get(Payment, seed.payment_ids[1])
    assert balance is not None
    status = await db_session.get(PaymentStatus, balance.payment_status_id)
    assert status is not None and status.name == "Cancelled"
    with pytest.raises(AppError) as cancelled:
        await admin_orders.request_order_balance(
            seed.order_id, db_session, await _fresh(db_session, seed.accountant)
        )
    assert cancelled.value.code == "order.balance_cancelled"
    # No invoice was ever issued: no credit note, and nothing retried.
    (refunded,) = await _events(db_session, refunding.EVENT_RETURN_REFUNDED)
    await return_handlers.on_return_refunded_issue_credit_note(db_session, refunded)
    assert (
        await db_session.exec(select(func.count()).select_from(CreditNote))
    ).one() == 0


# --- Failures, retries, concurrency ---------------------------------------------


@pytest.mark.asyncio
async def test_a_provider_failure_is_retried_without_refunding_twice(
    db_session: AsyncSession, provider: FakeProvider, alerts: AsyncMock
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("5000", 2)],
        payments=[
            PaymentSpec("paypal", "5000", age=90),
            PaymentSpec("paypal", "5000", age=30),
        ],
    )
    return_id = await _return(db_session, seed, received=[(0, 2)])
    # The newest payment goes first; the older one fails.
    provider.fail_once.add("ref-0")
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    assert sorted((r.payment_id, r.status) for r in detail.refunds) == sorted(
        [(seed.payment_ids[1], "completed"), (seed.payment_ids[0], "failed")]
    )
    assert detail.outstanding_amount == Decimal(5000)
    assert "retry_refund" in detail.actions
    alerts.assert_awaited_once()
    assert alerts.await_args is not None
    assert alerts.await_args.args[0] == "returns.refund_failed"

    detail = await admin.retry_refund(
        return_id, db_session, await _fresh(db_session, seed.accountant)
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    refunds = await _return_refunds(db_session, return_id)
    completed = [r for r in refunds if r.status == "completed"]
    assert sum(r.amount for r in completed) == Decimal(10000)
    assert {r.payment_id for r in completed} == set(seed.payment_ids)
    assert len(provider.calls) == 3
    # Each call carried its own refund's id.
    assert len({call["idempotency_key"] for call in provider.calls}) == 3
    with pytest.raises(AppError) as again:
        await admin.retry_refund(
            return_id, db_session, await _fresh(db_session, seed.accountant)
        )
    assert again.value.code == "return.status_invalid"
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(10000)


@pytest.mark.asyncio
async def test_a_pending_provider_refund_is_confirmed_from_the_order_page(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    provider.status = "pending"
    seed = await _seed(db_session, lines=[LineSpec("4000", 1)])
    return_id = await _return(db_session, seed, received=[(0, 1)])
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    assert "confirm_refund" in detail.actions and "retry_refund" not in detail.actions
    with pytest.raises(AppError) as nothing:
        await admin.retry_refund(
            return_id, db_session, await _fresh(db_session, seed.accountant)
        )
    assert nothing.value.code == "return.refund.nothing_outstanding"
    await db_session.rollback()

    payment = await db_session.get(Payment, seed.payment_ids[0])
    assert payment is not None
    await confirm_pending_refunds(
        db_session, payment=payment, admin=await _fresh(db_session, seed.accountant)
    )
    (payload,) = await _events(db_session, "payment.refunded")
    assert payload["return_id"] == str(return_id)
    await return_handlers.on_payment_refunded_advance_return(db_session, payload)
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None and request.status == ReturnStatus.REFUNDED.value
    # Replayed: nothing changes, one return.refunded.
    await return_handlers.on_payment_refunded_advance_return(db_session, payload)
    assert len(await _events(db_session, refunding.EVENT_RETURN_REFUNDED)) == 1


@pytest.mark.asyncio
async def test_a_pending_provider_refund_is_confirmed_from_the_return(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    provider.status = "pending"
    seed = await _seed(db_session, lines=[LineSpec("4000", 1)])
    return_id = await _return(db_session, seed, received=[(0, 1)])
    await _refund(db_session, seed, return_id)
    detail = await admin.confirm_refunds(
        return_id, db_session, await _fresh(db_session, seed.accountant)
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    with pytest.raises(AppError) as twice:
        await _refund(db_session, seed, return_id)
    assert twice.value.code == "return.status_invalid"


@pytest.mark.asyncio
async def test_two_refunds_at_once_refund_once(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    seed = await _seed(db_session, lines=[LineSpec("3000", 1)])
    return_id = await _return(db_session, seed, received=[(0, 1)])
    engine = db_session.bind
    accountant_id = seed.accountant_id

    async def attempt() -> str:
        async with AsyncSession(engine) as session:
            try:
                await refunding.refund_return(
                    session,
                    return_id,
                    actor_id=accountant_id,
                    line_deductions={},
                    deduction_reason=None,
                    include_fees=None,
                    return_shipping_amount=Decimal(0),
                )
                return "ok"
            except AppError as exc:
                return exc.code

    results = await asyncio.wait_for(asyncio.gather(attempt(), attempt()), 30)
    assert sorted(results) == ["ok", "return.status_invalid"]
    refunds = await _return_refunds(db_session, return_id)
    assert len(refunds) == 1 and len(provider.calls) == 1


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_two_returns_of_one_order_at_once_give_the_fees_back_once(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session, lines=[LineSpec("2000", 1), LineSpec("3000", 1)], shipping_fee="500"
    )
    first = await _return(db_session, seed, received=[(0, 1)])
    second = await _return(db_session, seed, received=[(1, 1)])
    engine = db_session.bind
    accountant_id = seed.accountant_id

    async def attempt(return_id: uuid.UUID) -> str:
        async with AsyncSession(engine) as session:
            try:
                await refunding.refund_return(
                    session,
                    return_id,
                    actor_id=accountant_id,
                    line_deductions={},
                    deduction_reason=None,
                    include_fees=True,
                    return_shipping_amount=Decimal(0),
                )
                return "ok"
            except AppError as exc:
                return exc.code

    results = await asyncio.wait_for(
        asyncio.gather(attempt(first), attempt(second)), 30
    )
    assert sorted(results) == ["ok", "return.refund.fees_unavailable"]
    db_session.expire_all()
    fees = (
        await db_session.exec(
            select(func.sum(ReturnRequest.fees_amount)).where(
                col(ReturnRequest.order_id) == seed.order_id
            )
        )
    ).one()
    assert Decimal(fees) == Decimal(500)


# --- Notes before the invoice, roles ----------------------------------------------


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_a_return_refunded_before_the_invoice_gets_one_note_with_it(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("2000", 2)],
        payments=[
            PaymentSpec("payzen", "2000", age=90),
            PaymentSpec("store_credit", "2000", age=30),
        ],
        invoice=False,
    )
    return_id = await _return(db_session, seed, received=[(0, 2)])
    detail = await _refund(db_session, seed, return_id)
    assert len(detail.refunds) == 2
    (refunded,) = await _events(db_session, refunding.EVENT_RETURN_REFUNDED)
    # No invoice, no capture event: logged, not retried.
    await return_handlers.on_return_refunded_issue_credit_note(db_session, refunded)
    await issue_invoice_for_order(db_session, order_id=seed.order_id)
    issued = await payment_handlers._credit_refunds_made_before_the_invoice(
        db_session, order_id=seed.order_id
    )
    await db_session.commit()
    assert issued == 1
    notes = (await db_session.exec(select(CreditNote))).all()
    assert len(notes) == 1 and notes[0].total_incl_tax == Decimal(4000)
    assert notes[0].snapshot["breakdown_mode"] == "lines"


def _route(path: str, method: str) -> APIRoute:
    for route in admin.router.routes:
        if (
            isinstance(route, APIRoute)
            and route.path == path
            and method in (route.methods or set())
        ):
            return route
    raise AssertionError(f"{method} {path} not found")


def _guards(route: APIRoute) -> set[str]:
    names: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        names.add(getattr(dep.call, "__name__", ""))
        stack.extend(dep.dependencies)
    return names


@pytest.mark.asyncio
async def test_only_the_accountant_refunds(db_session: AsyncSession) -> None:
    roles = {
        role: await _staff(db_session, role)
        for role in ("customer_service", "preparer", "accountant", None)
    }

    async def passes(user: User) -> bool:
        try:
            await deps.get_current_returns_refunder(await _fresh(db_session, user))
            return True
        except AppError as refused:
            assert refused.status_code == 403
            return False

    assert not await passes(roles["customer_service"])
    assert not await passes(roles["preparer"])
    assert await passes(roles["accountant"])
    assert await passes(roles[None])
    for suffix, method in (
        ("/{return_id}/refund-proposal", "GET"),
        ("/{return_id}/refund", "POST"),
        ("/{return_id}/refunds/retry", "POST"),
        ("/{return_id}/refunds/confirm", "POST"),
        ("/{return_id}/refunds/confirm-transfer", "POST"),
        ("/{return_id}/refunds/{refund_id}/mark-failed", "POST"),
        ("/{return_id}/iban", "GET"),
    ):
        assert "get_current_returns_refunder" in _guards(
            _route(f"/admin/returns{suffix}", method)
        )

    # The actions offered, per status and role.
    request = ReturnRequest(
        number="RET-2026-99999",
        order_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        reason="withdrawal",
        status=ReturnStatus.RECEIVED.value,
        requested_at=datetime.now(UTC),
    )
    viewers = {role: admin._viewer(user) for role, user in roles.items()}
    assert "refund" in admin._actions(request, viewers["accountant"])
    assert "refund" in admin._actions(request, viewers[None])
    assert "refund" not in admin._actions(request, viewers["customer_service"])
    assert admin._actions(request, viewers["customer_service"]) == ["close"]
    request.status = ReturnStatus.REFUND_PENDING.value
    request.refund_amount = Decimal(100)
    failed = Refund(
        payment_id=uuid.uuid4(), amount=Decimal(100), status="failed", kind="provider"
    )
    assert admin._actions(request, viewers["accountant"], [failed]) == ["retry_refund"]
    assert admin._actions(request, viewers["customer_service"], [failed]) == []
    manual = Refund(
        payment_id=uuid.uuid4(), amount=Decimal(100), status="pending", kind="manual"
    )
    # A purchase order is refunded by hand without an IBAN: nothing to reveal.
    assert admin._actions(request, viewers["accountant"], [manual]) == [
        "confirm_transfer",
        "mark_refund_failed",
    ]
    request.iban_encrypted = "sealed"
    assert admin._actions(request, viewers["accountant"], [manual]) == [
        "confirm_transfer",
        "reveal_iban",
        "mark_refund_failed",
    ]


@pytest.mark.asyncio
async def test_paypal_receives_the_refund_id_as_its_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class _Answer:
        status_code = 201
        text = ""

        @staticmethod
        def json() -> dict[str, Any]:
            return {"id": "R1", "status": "COMPLETED"}

    async def call(_self: Any, _method: str, path: str, **kwargs: Any) -> Any:
        seen.update(kwargs, path=path)
        return _Answer()

    monkeypatch.setattr(PaypalProvider, "_call", call)
    result = await PaypalProvider().refund(
        payment_reference="CAP1",
        amount=Decimal("10.00"),
        currency="EUR",
        idempotency_key="refund-key",
    )
    assert result.status == "completed"
    assert seen["request_id"] == "refund-key"


# --- Review fixes (12/2026) -----------------------------------------------------


async def _retry(
    session: AsyncSession,
    seed: Seed,
    return_id: uuid.UUID,
    method: refunding.RetryMethod = "original",
) -> admin.AdminReturnDetail:
    return await admin.retry_refund(
        return_id,
        session,
        await _fresh(session, seed.accountant),
        admin.RetryRefundIn(method=method),
    )


async def _mark_failed(
    session: AsyncSession, seed: Seed, return_id: uuid.UUID, refund_id: uuid.UUID
) -> admin.AdminReturnDetail:
    return await admin.mark_refund_failed(
        return_id, refund_id, session, await _fresh(session, seed.accountant)
    )


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_a_given_up_balance_split_over_two_returns_keeps_each_deduction(
    db_session: AsyncSession,
) -> None:
    """Both returns of a deposit order are received: the first one gives back
    its share of the deposit only, the second the rest less its own
    deduction (it was refunding the whole deposit, leaving the second one
    nothing and its deduction impossible)."""
    seed = await _seed(
        db_session,
        lines=[LineSpec("6000", 1), LineSpec("4000", 1)],
        payments=[
            PaymentSpec("payzen", "3000", kind="deposit", age=90),
            PaymentSpec("payzen", "7000", kind="balance", status="Pending", age=30),
        ],
        invoice=False,
        plan="deposit",
        deposit_amount="3000",
    )
    first = await _return(db_session, seed, received=[(0, 1)])
    second = await _return(db_session, seed, received=[(1, 1)], condition="damaged")

    proposal = await _proposal(db_session, seed, first)
    assert proposal.balance_given_up and proposal.blockers == []
    assert proposal.balance_share_ratio == Decimal("0.3")
    assert proposal.default_total == Decimal(1800)
    detail = await _refund(db_session, seed, first, expected_total=Decimal(1800))
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(1800)
    db_session.expire_all()
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_cancelled_at is not None

    proposal = await _proposal(db_session, seed, second)
    assert proposal.balance_given_up and proposal.balance_share_ratio is None
    assert proposal.refundable == Decimal(1200)
    assert proposal.default_total == Decimal(1200)
    detail = await _refund(
        db_session,
        seed,
        second,
        line_deductions=[{"order_line_id": seed.line_ids[1], "amount": "1000"}],
        deduction_reason="Écran fêlé",
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(200)
    assert detail.deduction_amount == Decimal(1000)
    refunds = (
        await db_session.exec(
            select(Refund).where(col(Refund.order_id) == seed.order_id)
        )
    ).all()
    assert sum(r.amount for r in refunds) == Decimal(2000)


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_a_balance_with_instalments_received_is_not_given_up(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("10000", 1)],
        payments=[
            PaymentSpec("payzen", "3000", kind="deposit", age=90),
            PaymentSpec(
                "manual_check",
                "7000",
                kind="balance",
                status="AwaitingValidation",
                age=30,
            ),
        ],
        invoice=False,
        plan="deposit",
        deposit_amount="3000",
    )
    db_session.add(
        PaymentReceipt(
            payment_id=seed.payment_ids[1],
            order_id=seed.order_id,
            amount=Decimal(2000),
            currency="XPF",
            received_at=utcnow(),
            method="check",
        )
    )
    await db_session.commit()
    return_id = await _return(db_session, seed, received=[(0, 1)])
    proposal = await _proposal(db_session, seed, return_id)
    assert "return.refund.balance_receipts" in proposal.blockers
    refused = await _refused(db_session, seed, return_id)
    assert refused.code == "return.refund.balance_receipts"
    db_session.expire_all()
    order = await db_session.get(Order, seed.order_id)
    assert order is not None and order.balance_cancelled_at is None
    balance = await db_session.get(Payment, seed.payment_ids[1])
    assert balance is not None
    status = await db_session.get(PaymentStatus, balance.payment_status_id)
    assert status is not None and status.name == "AwaitingValidation"
    assert await _return_refunds(db_session, return_id) == []


@pytest.mark.usefixtures("alerts")
@pytest.mark.asyncio
async def test_a_provider_error_after_a_refund_keeps_the_money_that_moved(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    """PayZen raises AppError (gateway down, unreadable answer), not
    PaymentProviderError: the refund already made on the other payment
    must stay recorded, and nothing is refunded twice."""
    seed = await _seed(
        db_session,
        lines=[LineSpec("5000", 2)],
        payments=[
            PaymentSpec("payzen", "5000", age=90),
            PaymentSpec("payzen", "5000", age=30),
        ],
    )
    return_id = await _return(db_session, seed, received=[(0, 2)])
    # The newest payment goes first and is refunded; the older one's call
    # breaks with no answer.
    provider.errors["ref-0"] = AppError(
        code="internal.unavailable",
        status_code=503,
        message="A service did not answer. Try again in a moment.",
        details={"service": "payzen"},
    )
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    db_session.expire_all()
    refunds = await _return_refunds(db_session, return_id)
    by_payment = {r.payment_id: r.status for r in refunds}
    assert by_payment == {
        seed.payment_ids[1]: "completed",
        # Outcome unknown: to check at PayZen, never retried blindly.
        seed.payment_ids[0]: "pending",
    }
    (unknown_id,) = [r.id for r in refunds if r.status == "pending"]
    assert "retry_refund" not in detail.actions
    assert {"confirm_refund", "mark_refund_failed"} <= set(detail.actions)
    with pytest.raises(AppError) as nothing:
        await _retry(db_session, seed, return_id)
    assert nothing.value.code == "return.refund.nothing_outstanding"
    await db_session.rollback()

    # Checked at PayZen: never made. Failed, then retried once.
    detail = await _mark_failed(db_session, seed, return_id, unknown_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    assert detail.outstanding_amount == Decimal(5000)
    with pytest.raises(AppError) as twice:
        await _mark_failed(db_session, seed, return_id, unknown_id)
    assert twice.value.code == "return.refund.not_pending"
    await db_session.rollback()
    del provider.errors["ref-0"]
    detail = await _retry(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUNDED.value
    refunds = await _return_refunds(db_session, return_id)
    completed = [r for r in refunds if r.status == "completed"]
    assert sum(r.amount for r in completed) == Decimal(10000)

    # A refusal from the gateway is a plain failure.
    seed2 = await _seed(db_session, lines=[LineSpec("1000", 1)])
    refused_return = await _return(db_session, seed2, received=[(0, 1)])
    provider.errors["ref-0"] = AppError(
        code="payment.provider.gateway_error",
        status_code=502,
        message="PayZen refund failed",
        details={"provider_code": "payzen"},
    )
    detail = await _refund(db_session, seed2, refused_return)
    assert [r.status for r in detail.refunds] == ["failed"]
    assert "retry_refund" in detail.actions


@pytest.mark.usefixtures("alerts")
@pytest.mark.asyncio
async def test_a_lost_answer_is_never_refunded_again(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    """A PayPal timeout may have refunded: the refund stays pending (not
    failed), so a retry cannot send a second refund with a new key."""
    seed = await _seed(
        db_session,
        lines=[LineSpec("3000", 1)],
        payments=[PaymentSpec("paypal", "10000")],
    )
    return_id = await _return(db_session, seed, received=[(0, 1)])
    provider.errors["ref-0"] = PaymentProviderOutcomeUnknown("read timeout")
    detail = await _refund(db_session, seed, return_id)
    assert [(r.kind, r.status) for r in detail.refunds] == [("provider", "pending")]
    assert detail.outstanding_amount == Decimal(0)
    with pytest.raises(AppError) as nothing:
        await _retry(db_session, seed, return_id)
    assert nothing.value.code == "return.refund.nothing_outstanding"
    await db_session.rollback()
    assert len(provider.calls) == 1
    # PayPal did refund: confirmed, done.
    detail = await admin.confirm_refunds(
        return_id, db_session, await _fresh(db_session, seed.accountant)
    )
    assert detail.status == ReturnStatus.REFUNDED.value


@pytest.mark.asyncio
async def test_paypal_tells_a_lost_answer_from_a_call_never_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors: list[Exception] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/oauth2/token":
            return httpx.Response(
                200, json={"access_token": "token", "expires_in": 3600}
            )
        raise errors[0]

    monkeypatch.setattr(paypal_module, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(paypal_module, "_token_cache", {})
    monkeypatch.setattr(settings, "PAYPAL_CLIENT_ID", "client")
    monkeypatch.setattr(settings, "PAYPAL_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "PAYPAL_CURRENCY", "EUR")

    async def refund() -> RefundResult:
        return await PaypalProvider().refund(
            payment_reference="CAP1", amount=Decimal("10.00"), currency="EUR"
        )

    errors[:] = [httpx.ReadTimeout("late")]
    with pytest.raises(PaymentProviderOutcomeUnknown):
        await refund()
    errors[:] = [httpx.ConnectError("down")]
    with pytest.raises(PaymentProviderError) as never_sent:
        await refund()
    assert not isinstance(never_sent.value, PaymentProviderOutcomeUnknown)


@pytest.mark.usefixtures("alerts")
@pytest.mark.asyncio
async def test_a_card_that_cannot_be_refunded_goes_to_the_wallet(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    """The card keeps failing: the outstanding amount goes to the wallet, the
    return is refunded and its credit note covers the store credit given
    back too."""
    seed = await _seed(
        db_session,
        lines=[LineSpec("10000", 1)],
        payments=[
            PaymentSpec("store_credit", "4000", age=90),
            PaymentSpec("payzen", "6000", age=60),
        ],
    )
    return_id = await _return(db_session, seed, received=[(0, 1)])
    provider.errors["ref-1"] = PaymentProviderError("transaction too old")
    detail = await _refund(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    detail = await _retry(db_session, seed, return_id)
    assert detail.status == ReturnStatus.REFUND_PENDING.value
    calls = len(provider.calls)

    detail = await _retry(db_session, seed, return_id, method="store_credit")
    assert detail.status == ReturnStatus.REFUNDED.value
    assert len(provider.calls) == calls
    refunds = await _return_refunds(db_session, return_id)
    assert sorted(
        (r.payment_id == seed.payment_ids[1], r.kind, r.amount)
        for r in refunds
        if r.status == "completed"
    ) == [
        (False, "store_credit", Decimal(4000)),
        (True, "store_credit", Decimal(6000)),
    ]
    assert await store_credit.balance(db_session, seed.buyer_id) == Decimal(10000)
    # The wallet history speaks the customer's language.
    reasons = (
        await db_session.exec(
            select(StoreCreditEntry.reason).where(
                col(StoreCreditEntry.user_id) == seed.buyer_id
            )
        )
    ).all()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None
    assert set(reasons) == {f"Remboursement du retour {request.number}"}
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(10000)


@pytest.mark.asyncio
async def test_a_return_transfer_is_not_confirmed_from_the_order_page(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("2000", 1)],
        payments=[PaymentSpec("manual_transfer", "2000")],
    )
    return_id = await _return(db_session, seed, received=[(0, 1)], iban=True)
    await _refund(db_session, seed, return_id)
    payment = await db_session.get(Payment, seed.payment_ids[0])
    assert payment is not None
    with pytest.raises(AppError) as nothing:
        await confirm_pending_refunds(
            db_session,
            payment=payment,
            admin=await _fresh(db_session, seed.accountant),
        )
    assert nothing.value.code == "refund.nothing_pending"
    await db_session.rollback()
    order_detail = await admin_orders.get_order_detail(
        seed.order_id, db_session, await _fresh(db_session, seed.accountant)
    )
    assert all(
        Decimal(p.pending_refund_amount or 0) == 0 for p in order_detail.payments
    )
    db_session.expire_all()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None
    assert request.status == ReturnStatus.REFUND_PENDING.value
    assert request.iban_encrypted is not None


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_return_postage_of_a_whole_defective_order_is_paid_beyond_the_payments(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session, lines=[LineSpec("10000", 1)])
    return_id = await _return(db_session, seed, received=[(0, 1)], reason="defect")
    detail = await _refund(
        db_session,
        seed,
        return_id,
        return_shipping_amount="800",
        expected_total="10800",
    )
    assert detail.status == ReturnStatus.REFUNDED.value
    assert detail.refund_amount == Decimal(10800)
    assert detail.credited_amount == Decimal(10000)
    # The card gives back the goods; the postage goes to the wallet, with
    # no payment refund (it was never paid to the shop).
    assert [(r.kind, r.amount) for r in detail.refunds] == [
        ("provider", Decimal(10000))
    ]
    assert detail.postage_wallet_amount == Decimal(800)
    assert detail.outstanding_amount == Decimal(0)
    assert await store_credit.balance(db_session, seed.buyer_id) == Decimal(800)
    note = await _issue_note(db_session, return_id)
    assert note.total_incl_tax == Decimal(10000)
    # The goods themselves stay capped by the payments.
    seed2 = await _seed(db_session, lines=[LineSpec("1000", 1)])
    payment = await db_session.get(Payment, seed2.payment_ids[0])
    assert payment is not None
    await refund_payment(
        db_session,
        payment=payment,
        admin=await _fresh(db_session, seed2.accountant),
        amount=Decimal(500),
    )
    capped = await _return(db_session, seed2, received=[(0, 1)], reason="defect")
    refused = await _refused(db_session, seed2, capped, return_shipping_amount="100")
    assert refused.code == "return.refund.exceeds_refundable"


@pytest.mark.usefixtures("provider")
@pytest.mark.asyncio
async def test_the_credit_note_keeps_the_invoiced_wording(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session, lines=[LineSpec("1500", 1)])
    line = await db_session.get(OrderLine, seed.line_ids[0])
    assert line is not None
    product = await db_session.get(Product, line.product_id)
    assert product is not None
    product.name = "Renamed since"
    product.vendor_part_number = "NEW-REF"
    db_session.add(product)
    await db_session.commit()
    return_id = await _return(db_session, seed, received=[(0, 1)])
    await _refund(db_session, seed, return_id)
    note = await _issue_note(db_session, return_id)
    (noted,) = note.snapshot["lines"]
    assert noted["description"] == "Article 1"
    assert noted["reference"] == ""


@pytest.mark.asyncio
async def test_no_iban_without_its_audit_line(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(
        db_session,
        lines=[LineSpec("2000", 1)],
        payments=[PaymentSpec("manual_transfer", "2000")],
    )
    return_id = await _return(db_session, seed, received=[(0, 1)], iban=True)
    await _refund(db_session, seed, return_id)
    accountant = await _fresh(db_session, seed.accountant)

    async def broken() -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(db_session, "commit", broken)
    with pytest.raises(RuntimeError):
        await admin.reveal_iban(return_id, db_session, accountant, Response())
    monkeypatch.undo()
    await db_session.rollback()
    assert (
        await db_session.exec(
            select(func.count())
            .select_from(AdminAuditEntry)
            .where(col(AdminAuditEntry.event) == "return.iban_revealed")
        )
    ).one() == 0


@pytest.mark.asyncio
async def test_the_downgrade_refuses_returns_with_a_refund_under_way(
    db_session: AsyncSession, provider: FakeProvider
) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = (
        settings_root()
        / "app"
        / "alembic"
        / "versions"
        / "e8a4c2f6b1d3_return_refunds.py"
    )
    spec = importlib.util.spec_from_file_location("return_refunds_rev", path)
    assert spec is not None and spec.loader is not None
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)

    provider.status = "pending"
    seed = await _seed(db_session, lines=[LineSpec("1000", 1)])
    return_id = await _return(db_session, seed, received=[(0, 1)])
    await _refund(db_session, seed, return_id)

    def downgrade(sync_connection: Any) -> None:
        context = MigrationContext.configure(sync_connection)
        with Operations.context(context):
            revision.downgrade()

    connection = await db_session.connection()
    with pytest.raises(RuntimeError, match="refund_pending"):
        await connection.run_sync(downgrade)
    await db_session.rollback()
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None
    assert request.status == ReturnStatus.REFUND_PENDING.value


def settings_root() -> Any:
    from pathlib import Path

    return Path(__file__).resolve().parents[3]
