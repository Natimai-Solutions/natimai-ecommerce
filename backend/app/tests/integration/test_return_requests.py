"""Returns, lot 2 (12/2026), on a real database: the customer asks to return
units of a delivered order — eligibility, quantities under the order lock,
bank details for a manual payment, photos, ownership, the module switch,
the e-mails and the account erasure."""

from __future__ import annotations

import io
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi import UploadFile
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import module_required
from app.api.routes import returns_me as routes
from app.api.routes.orders_me import get_my_order, get_my_order_lines
from app.core.config import settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_status import PaymentStatus
from app.features.product.models.product import Product
from app.features.returns.eligibility import ReturnReason
from app.features.returns.models import (
    ReturnRequest,
    ReturnRequestPhoto,
    ReturnStatus,
)
from app.features.returns.services.iban import decrypt_iban
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.features.user.services.privacy import erase_account, export_account
from app.outbox.models import OutboxEvent

#: A valid IBAN (mod-97) and the same with a wrong key.
GOOD_IBAN = "FR76 3000 6000 0112 3456 7890 189"
BAD_IBAN = "FR76 3000 6000 0112 3456 7890 188"


@pytest.fixture(autouse=True)
def _encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )


@pytest.fixture
def local_files(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.features.attachment.storage.factory import reset_file_storage_cache

    monkeypatch.setattr(settings, "FILE_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "FILE_STORAGE_LOCAL_ROOT", str(tmp_path))
    reset_file_storage_cache()
    yield tmp_path
    reset_file_storage_cache()


async def _user(session: AsyncSession) -> User:
    user = User(
        email=f"client+{uuid.uuid4().hex[:8]}@test.local",
        full_name="Client Test",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def _status_id(session: AsyncSession, model: Any, name: str) -> uuid.UUID:
    row = (await session.exec(select(model).where(col(model.name) == name))).first()
    if row is None:
        row = model(name=name)
        session.add(row)
        await session.flush()
    status_id: uuid.UUID = row.id
    return status_id


async def _product(session: AsyncSession, name: str, **fields: Any) -> uuid.UUID:
    product = Product(
        name=name,
        base_price=Decimal("10000"),
        supplier_name="shop",
        supplier_sku=f"{name[:3]}-{uuid.uuid4().hex[:6]}",
        **fields,
    )
    session.add(product)
    await session.flush()
    product_id: uuid.UUID = product.id
    return product_id


async def _order(
    session: AsyncSession,
    user: User,
    *,
    lines: list[tuple[uuid.UUID, int]],
    status: str = "Delivered",
    delivered_days_ago: int | None = 2,
    customer_kind: str = "consumer",
    provider: str = "payzen",
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    await session.refresh(user)
    user_id = user.id
    order = Order(
        user_id=user_id,
        order_status_id=await _status_id(session, OrderStatus, status),
        order_number=f"CMD-2026-{uuid.uuid4().int % 100000:05d}",
        currency="XPF",
        total_amount=Decimal("30000"),
        locale="fr",
        customer_kind=customer_kind,
        delivered_at=(
            utcnow() - timedelta(days=delivered_days_ago)
            if delivered_days_ago is not None
            else None
        ),
    )
    session.add(order)
    await session.flush()
    line_ids: list[uuid.UUID] = []
    for product_id, quantity in lines:
        line = OrderLine(
            order_id=order.id,
            product_id=product_id,
            quantity=quantity,
            unit_price=Decimal("10000"),
        )
        session.add(line)
        await session.flush()
        line_ids.append(line.id)
    session.add(
        Payment(
            order_id=order.id,
            user_id=user_id,
            amount=Decimal("30000"),
            currency="XPF",
            provider_code=provider,
            payment_status_id=await _status_id(session, PaymentStatus, "Completed"),
        )
    )
    order_id = order.id
    await session.commit()
    return order_id, line_ids


def _body(
    reason: str, lines: list[tuple[uuid.UUID, int]], **fields: Any
) -> routes.ReturnRequestIn:
    return routes.ReturnRequestIn(
        reason=ReturnReason(reason),
        lines=[
            routes.ReturnLineIn(order_line_id=line_id, quantity=qty)
            for line_id, qty in lines
        ],
        **fields,
    )


async def _ask(
    session: AsyncSession,
    user: User,
    order_id: uuid.UUID,
    reason: str,
    lines: list[tuple[uuid.UUID, int]],
    **fields: Any,
) -> routes.ReturnRequestDetail:
    await session.refresh(user)
    return await routes.create_my_return(
        order_id, _body(reason, lines, **fields), session, user
    )


async def _refused(
    session: AsyncSession,
    user: User,
    order_id: uuid.UUID,
    reason: str,
    lines: list[tuple[uuid.UUID, int]],
    **fields: Any,
) -> AppError:
    with pytest.raises(AppError) as caught:
        await _ask(session, user, order_id, reason, lines, **fields)
    await session.rollback()
    return caught.value


async def _eligibility(
    session: AsyncSession, user: User, order_id: uuid.UUID
) -> routes.ReturnEligibility:
    await session.refresh(user)
    return await routes.get_my_return_eligibility(order_id, session, user)


@pytest.mark.asyncio
async def test_a_consumer_withdraws_within_the_period(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(db_session, buyer, lines=[(laptop, 2)])

    eligibility = await _eligibility(db_session, buyer, order_id)
    assert eligibility.reasons == ["withdrawal", "defect", "wrong_item"]
    assert eligibility.needs_iban is False
    assert eligibility.withdrawal_deadline is not None
    assert eligibility.declaration_text.startswith("Je vous notifie")
    (line,) = eligibility.lines
    assert line.order_line_id == line_id
    assert (line.quantity, line.already_returned, line.returnable_quantity) == (
        2,
        0,
        2,
    )

    await db_session.refresh(buyer)
    order_view = await get_my_order(order_id, db_session, buyer)
    assert order_view.can_return is False  # the module is off by default
    await set_module(db_session, "returns", True)
    await db_session.commit()
    await db_session.refresh(buyer)
    assert (await get_my_order(order_id, db_session, buyer)).can_return is True
    await db_session.refresh(buyer)
    lines = await get_my_order_lines(order_id, db_session, buyer)
    assert lines[0].order_line_id == line_id

    detail = await _ask(
        db_session, buyer, order_id, "withdrawal", [(line_id, 1)], comment="  "
    )
    assert re.fullmatch(r"RET-\d{4}-\d{5}", detail.number)
    assert detail.status == ReturnStatus.REQUESTED.value
    assert detail.units == 1 and detail.lines[0].quantity == 1
    assert detail.comment is None
    assert detail.iban_masked is None
    assert detail.declaration_text is not None
    assert "Portable × 1" in detail.declaration_text
    assert detail.declared_at is not None
    assert detail.can_add_photos is False  # a withdrawal takes no photos

    stored = await db_session.get(ReturnRequest, detail.id)
    assert stored is not None and stored.declaration_version
    event = (
        await db_session.exec(
            select(OutboxEvent).where(col(OutboxEvent.type) == "return.requested")
        )
    ).first()
    assert event is not None and event.payload["return_number"] == detail.number

    # Two requests: two numbers from the sequence.
    second = await _ask(db_session, buyer, order_id, "withdrawal", [(line_id, 1)])
    assert second.number != detail.number

    await db_session.refresh(buyer)
    mine = await routes.list_my_returns(db_session, buyer)
    assert [r.number for r in mine] == [second.number, detail.number]
    await db_session.refresh(buyer)
    assert len(await routes.list_my_returns(db_session, buyer, order_id=order_id)) == 2


@pytest.mark.asyncio
async def test_after_the_period_only_a_defect_or_an_error(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(
        db_session, buyer, lines=[(laptop, 1)], delivered_days_ago=30
    )
    eligibility = await _eligibility(db_session, buyer, order_id)
    assert eligibility.order_refusals["withdrawal"] == "expired"
    assert eligibility.reasons == ["defect", "wrong_item"]

    refused = await _refused(db_session, buyer, order_id, "withdrawal", [(line_id, 1)])
    assert refused.code == "return.refused" and refused.status_code == 409
    assert refused.details["reason"] == "expired"
    assert (
        await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    ).units == 1


@pytest.mark.asyncio
async def test_an_order_not_delivered_or_closed_is_not_returned(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    in_transit, (line_a,) = await _order(
        db_session,
        buyer,
        lines=[(laptop, 1)],
        status="InTransit",
        delivered_days_ago=None,
    )
    refused = await _refused(db_session, buyer, in_transit, "defect", [(line_a, 1)])
    assert refused.details["reason"] == "not_delivered"
    refunded, (line_b,) = await _order(
        db_session, buyer, lines=[(laptop, 1)], status="Refunded"
    )
    refused = await _refused(db_session, buyer, refunded, "wrong_item", [(line_b, 1)])
    assert refused.details["reason"] == "closed"


@pytest.mark.asyncio
async def test_a_professional_has_no_withdrawal_but_a_defect(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(
        db_session, buyer, lines=[(laptop, 1)], customer_kind="professional"
    )
    eligibility = await _eligibility(db_session, buyer, order_id)
    assert eligibility.order_refusals["withdrawal"] == "professional"
    refused = await _refused(db_session, buyer, order_id, "withdrawal", [(line_id, 1)])
    assert refused.details["reason"] == "professional"
    detail = await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    assert detail.declaration_text is None and detail.can_add_photos is True


@pytest.mark.asyncio
async def test_services_gift_cards_and_excluded_articles(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    service = await _product(db_session, "Installation", is_service=True)
    gift = await _product(db_session, "Carte cadeau", gift_card_amount=Decimal("5000"))
    parent = await _product(db_session, "Logiciel", returnable=False)
    variant = await _product(
        db_session, "Logiciel pro", parent_product_id=parent, returnable=True
    )
    order_id, (service_line, gift_line, variant_line) = await _order(
        db_session, buyer, lines=[(service, 1), (gift, 1), (variant, 1)]
    )
    eligibility = await _eligibility(db_session, buyer, order_id)
    by_line = {line.order_line_id: line for line in eligibility.lines}
    for line_id in (service_line, gift_line):
        assert set(by_line[line_id].refusals.values()) == {"not_returnable"}
        assert by_line[line_id].returnable_quantity == 0
    # The parent's exclusion holds for its variant, for a withdrawal only.
    assert by_line[variant_line].refusals["withdrawal"] == "not_returnable"
    assert by_line[variant_line].refusals["defect"] is None
    assert eligibility.reasons == ["defect", "wrong_item"]

    for reason, line_id in (
        ("defect", service_line),
        ("wrong_item", gift_line),
        ("withdrawal", variant_line),
    ):
        refused = await _refused(db_session, buyer, order_id, reason, [(line_id, 1)])
        assert refused.code == "return.line_refused"
        assert refused.details["reason"] == "not_returnable"
    await _ask(db_session, buyer, order_id, "defect", [(variant_line, 1)])

    # An order with nothing that can come back offers no return.
    await set_module(db_session, "returns", True)
    await db_session.commit()
    only_services, _ = await _order(db_session, buyer, lines=[(service, 1), (gift, 1)])
    await db_session.refresh(buyer)
    assert (await get_my_order(only_services, db_session, buyer)).can_return is False
    assert (await _eligibility(db_session, buyer, only_services)).reasons == []


@pytest.mark.asyncio
async def test_quantities_never_exceed_what_was_bought(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    mouse = await _product(db_session, "Souris")
    order_id, (laptop_line, mouse_line) = await _order(
        db_session, buyer, lines=[(laptop, 3), (mouse, 1)]
    )
    refused = await _refused(db_session, buyer, order_id, "defect", [(laptop_line, 4)])
    assert refused.details["reason"] == "quantity"
    assert refused.details["available"] == 3

    first = await _ask(db_session, buyer, order_id, "defect", [(laptop_line, 2)])
    refused = await _refused(db_session, buyer, order_id, "defect", [(laptop_line, 2)])
    assert refused.details["reason"] == "quantity"
    assert refused.details["available"] == 1
    await _ask(db_session, buyer, order_id, "wrong_item", [(laptop_line, 1)])
    refused = await _refused(
        db_session, buyer, order_id, "wrong_item", [(laptop_line, 1)]
    )
    assert refused.details["reason"] == "already_returned"

    # A line of another order, or the same line twice.
    other_order, (other_line,) = await _order(db_session, buyer, lines=[(mouse, 1)])
    refused = await _refused(db_session, buyer, order_id, "defect", [(other_line, 1)])
    assert refused.details["reason"] == "unknown"
    refused = await _refused(
        db_session, buyer, order_id, "defect", [(mouse_line, 1), (mouse_line, 1)]
    )
    assert refused.details["reason"] == "duplicate"
    assert other_order

    # A refused return gives its units back.
    stored = await db_session.get(ReturnRequest, first.id)
    assert stored is not None
    stored.status = ReturnStatus.REJECTED.value
    db_session.add(stored)
    await db_session.commit()
    eligibility = await _eligibility(db_session, buyer, order_id)
    laptop_view = next(
        line for line in eligibility.lines if line.order_line_id == laptop_line
    )
    assert (laptop_view.already_returned, laptop_view.returnable_quantity) == (1, 2)
    await _ask(db_session, buyer, order_id, "defect", [(laptop_line, 2)])


@pytest.mark.asyncio
async def test_a_manual_payment_needs_a_valid_iban_kept_encrypted(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(
        db_session, buyer, lines=[(laptop, 2)], provider="manual_transfer"
    )
    assert (await _eligibility(db_session, buyer, order_id)).needs_iban is True

    missing = await _refused(db_session, buyer, order_id, "withdrawal", [(line_id, 1)])
    assert missing.code == "return.iban_required" and missing.status_code == 422
    no_holder = await _refused(
        db_session, buyer, order_id, "withdrawal", [(line_id, 1)], iban=GOOD_IBAN
    )
    assert no_holder.code == "return.iban_required"
    invalid = await _refused(
        db_session,
        buyer,
        order_id,
        "withdrawal",
        [(line_id, 1)],
        iban=BAD_IBAN,
        iban_holder="Client Test",
    )
    assert invalid.code == "return.iban_invalid" and invalid.status_code == 422

    detail = await _ask(
        db_session,
        buyer,
        order_id,
        "withdrawal",
        [(line_id, 1)],
        iban=GOOD_IBAN.lower(),
        iban_holder=" Client Test ",
    )
    assert detail.iban_masked == "FR76 **** **** 0189"
    assert detail.iban_holder == "Client Test"
    assert "30006000011234567890189" not in detail.model_dump_json()
    stored = await db_session.get(ReturnRequest, detail.id)
    assert stored is not None and stored.iban_encrypted
    assert "FR76" not in stored.iban_encrypted
    assert decrypt_iban(stored.iban_encrypted) == "FR7630006000011234567890189"

    # A card order asks for nothing, and an IBAN sent anyway is not kept.
    card_order, (card_line,) = await _order(db_session, buyer, lines=[(laptop, 1)])
    detail = await _ask(
        db_session,
        buyer,
        card_order,
        "defect",
        [(card_line, 1)],
        iban=GOOD_IBAN,
        iban_holder="Client Test",
    )
    stored = await db_session.get(ReturnRequest, detail.id)
    assert stored is not None and stored.iban_encrypted is None


@pytest.mark.asyncio
async def test_someone_elses_order_or_return_reads_as_missing(
    db_session: AsyncSession,
) -> None:
    buyer = await _user(db_session)
    stranger = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(db_session, buyer, lines=[(laptop, 1)])

    with pytest.raises(AppError) as hidden:
        await _eligibility(db_session, stranger, order_id)
    assert hidden.value.code == "order.not_found" and hidden.value.status_code == 404
    refused = await _refused(db_session, stranger, order_id, "defect", [(line_id, 1)])
    assert refused.code == "order.not_found" and refused.status_code == 404

    detail = await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    await db_session.refresh(stranger)
    with pytest.raises(AppError) as missing:
        await routes.get_my_return(detail.id, db_session, stranger)
    assert missing.value.code == "return.not_found"
    assert missing.value.status_code == 404
    await db_session.refresh(stranger)
    assert await routes.list_my_returns(db_session, stranger) == []
    await db_session.refresh(stranger)
    with pytest.raises(AppError) as no_upload:
        await routes.add_my_return_photo(
            detail.id,
            db_session,
            stranger,
            file=UploadFile(file=io.BytesIO(b"%PDF-1.4"), filename="a.pdf"),
        )
    assert no_upload.value.code == "return.not_found"


@pytest.mark.asyncio
async def test_the_module_switch_closes_the_routes(db_session: AsyncSession) -> None:
    gate = module_required("returns")
    await set_module(db_session, "returns", False)
    await db_session.commit()
    with pytest.raises(AppError) as off:
        await gate(db_session)
    assert off.value.code == "module.disabled" and off.value.status_code == 404
    await set_module(db_session, "returns", True)
    await db_session.commit()
    await gate(db_session)
    assert any(
        getattr(dep.dependency, "__name__", "") == "module_required_returns"
        for dep in routes.router.dependencies
    )


def _jpeg_with_gps() -> bytes:
    from PIL import Image

    image = Image.new("RGB", (800, 600), (120, 30, 30))
    exif = Image.Exif()
    exif[0x8825] = {1: "S", 2: (17.0, 32.0, 0.0), 3: "W", 4: (149.0, 34.0, 0.0)}
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes())
    return buffer.getvalue()


@pytest.mark.asyncio
@pytest.mark.usefixtures("local_files")
async def test_photos_of_a_defect(db_session: AsyncSession) -> None:
    from PIL import Image

    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(db_session, buyer, lines=[(laptop, 2)])
    defect = await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    assert defect.can_add_photos is True

    async def upload(return_id: uuid.UUID, data: bytes, name: str) -> Any:
        await db_session.refresh(buyer)
        return await routes.add_my_return_photo(
            return_id,
            db_session,
            buyer,
            file=UploadFile(file=io.BytesIO(data), filename=name),
        )

    detail = await upload(defect.id, _jpeg_with_gps(), "../écran cassé.jpg")
    (photo,) = detail.photos
    assert photo.mime == "image/jpeg" and photo.filename == "écran cassé.jpg"
    await db_session.refresh(buyer)
    response = await routes.get_my_return_photo(defect.id, photo.id, db_session, buyer)
    exif = Image.open(io.BytesIO(bytes(response.body))).getexif()
    assert not exif

    # Refused on its bytes, whatever its name.
    with pytest.raises(AppError) as wrong_type:
        await upload(defect.id, b"MZ\x90\x00", "photo.jpg")
    assert wrong_type.value.status_code == 415
    await db_session.rollback()

    for _ in range(4):
        detail = await upload(defect.id, b"%PDF-1.4 rapport", "rapport.pdf")
    assert len(detail.photos) == 5 and detail.can_add_photos is False
    with pytest.raises(AppError) as too_many:
        await upload(defect.id, b"%PDF-1.4 rapport", "rapport.pdf")
    assert too_many.value.code == "return.photo_too_many"
    await db_session.rollback()

    # A withdrawal takes none; nor a return no longer being studied.
    withdrawal = await _ask(db_session, buyer, order_id, "withdrawal", [(line_id, 1)])
    with pytest.raises(AppError) as not_for_withdrawal:
        await upload(withdrawal.id, b"%PDF-1.4", "a.pdf")
    assert not_for_withdrawal.value.code == "return.photo_refused"
    assert not_for_withdrawal.value.details["reason"] == "reason"
    stored = await db_session.get(ReturnRequest, defect.id)
    assert stored is not None
    stored.status = ReturnStatus.ACCEPTED.value
    db_session.add(stored)
    await db_session.commit()
    with pytest.raises(AppError) as closed:
        await upload(defect.id, b"%PDF-1.4", "a.pdf")
    assert closed.value.details["reason"] == "status"


@pytest.mark.asyncio
async def test_the_request_mails_the_customer_and_the_team(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.handlers import returns as handlers

    buyer = await _user(db_session)
    agent = User(
        email=f"sav+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        hashed_password="x",
        staff_role="customer_service",
    )
    db_session.add(agent)
    await db_session.commit()
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(db_session, buyer, lines=[(laptop, 2)])
    detail = await _ask(db_session, buyer, order_id, "defect", [(line_id, 2)])

    async def setting(key: str, _session: Any = None) -> Any:
        return {"notifications_email_enabled": True, "email_support": ""}.get(key)

    sent = AsyncMock()
    monkeypatch.setattr("app.core.runtime_settings.get", setting)
    monkeypatch.setattr(handlers, "send_email", sent)
    payload = {"return_id": str(detail.id), "order_id": str(order_id)}
    await handlers.on_return_requested_customer(db_session, payload)
    await handlers.on_return_requested_staff(db_session, payload)

    customer_mail, staff_mail = (call.kwargs for call in sent.await_args_list)
    await db_session.refresh(buyer)
    await db_session.refresh(agent)
    assert customer_mail["recipient"] == buyer.email
    assert detail.number in customer_mail["subject"]
    assert "Portable × 2" in customer_mail["text"]
    assert "Bonjour" in customer_mail["text"]  # the order's language
    assert staff_mail["recipient"] == agent.email
    assert detail.number in staff_mail["subject"]


@pytest.mark.asyncio
async def test_erasing_the_account_keeps_the_return_without_its_personal_data(
    db_session: AsyncSession, local_files: Any
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(
        db_session, buyer, lines=[(laptop, 2)], provider="manual_cash"
    )
    detail = await _ask(
        db_session,
        buyer,
        order_id,
        "defect",
        [(line_id, 1)],
        comment="L'écran ne s'allume plus",
        iban=GOOD_IBAN,
        iban_holder="Client Test",
    )
    withdrawal = await _ask(
        db_session,
        buyer,
        order_id,
        "withdrawal",
        [(line_id, 1)],
        iban=GOOD_IBAN,
        iban_holder="Client Test",
    )
    assert withdrawal.declaration_text is not None
    assert "Client Test, le " in withdrawal.declaration_text
    await db_session.refresh(buyer)
    await routes.add_my_return_photo(
        detail.id,
        db_session,
        buyer,
        file=UploadFile(file=io.BytesIO(b"%PDF-1.4 x"), filename="a.pdf"),
    )
    assert [p for p in local_files.rglob("*") if p.is_file()]

    await db_session.refresh(buyer)
    exported = await export_account(db_session, buyer)
    exported_return = next(
        r for r in exported["return_requests"] if r["number"] == detail.number
    )
    assert "iban_encrypted" not in exported_return
    assert exported_return["iban_masked"] == "FR76 **** **** 0189"
    assert exported_return["lines"][0]["quantity"] == 1

    await db_session.refresh(buyer)
    await erase_account(db_session, buyer)
    kept = await db_session.get(ReturnRequest, detail.id)
    assert kept is not None and kept.number == detail.number
    assert (kept.iban_encrypted, kept.iban_masked, kept.iban_holder, kept.comment) == (
        None,
        None,
        None,
        None,
    )
    # The withdrawal stays as proof, without the name that signed it.
    declared = await db_session.get(ReturnRequest, withdrawal.id)
    assert declared is not None and declared.declaration_text is not None
    assert "Client Test" not in declared.declaration_text
    assert declared.declaration_text.startswith("Je vous notifie")
    assert declared.declaration_text.splitlines()[-1].startswith(
        "(compte supprimé), le "
    )
    assert declared.declared_at is not None and declared.declaration_version
    photos = (
        await db_session.exec(
            select(ReturnRequestPhoto).where(
                col(ReturnRequestPhoto.return_request_id) == detail.id
            )
        )
    ).all()
    assert photos == []
    # The files go once the erasure is committed.
    assert not [p for p in local_files.rglob("*") if p.is_file()]


@pytest.mark.asyncio
async def test_a_photo_whose_row_is_not_saved_leaves_no_file(
    db_session: AsyncSession, local_files: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    buyer = await _user(db_session)
    laptop = await _product(db_session, "Portable")
    order_id, (line_id,) = await _order(db_session, buyer, lines=[(laptop, 1)])
    defect = await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    await db_session.refresh(buyer)
    monkeypatch.setattr(
        db_session, "commit", AsyncMock(side_effect=RuntimeError("connection lost"))
    )
    with pytest.raises(RuntimeError):
        await routes.add_my_return_photo(
            defect.id,
            db_session,
            buyer,
            file=UploadFile(file=io.BytesIO(b"%PDF-1.4 x"), filename="a.pdf"),
        )
    assert not [p for p in local_files.rglob("*") if p.is_file()]
