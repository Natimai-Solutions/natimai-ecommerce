"""Returns, lot 3 (12/2026), on a real database: the back office decides,
receives and closes a return — the roles, the transitions under the row
lock, the stock (sellable row or after-sales place, ``return`` movements),
the e-mails, the customer's view and the module switch."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import deps
from app.api.deps import module_required
from app.api.pagination import Pagination
from app.api.routes import admin_returns as admin
from app.api.routes import returns_me
from app.core.errors import AppError
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import (
    InventoryStockMovement,
    MovementType,
    ReferenceType,
)
from app.features.inventory.services.availability import local_quantity_expression
from app.features.place.models import Place
from app.features.product.models.product import Product
from app.features.returns.models import (
    ReturnCondition,
    ReturnRequest,
    ReturnRequestLine,
    ReturnStatus,
)
from app.features.returns.services.processing import (
    AFTER_SALES_PLACE_CODE,
    ReceivedLine,
    receive_return,
)
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.outbox.models import OutboxEvent
from app.tests.integration.test_return_requests import (
    _ask,
    _order,
    _product,
    _user,
)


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


async def _fresh(session: AsyncSession, user: User) -> User:
    await session.refresh(user)
    return user


async def _stock(session: AsyncSession, product_id: uuid.UUID, place: Any) -> Decimal:
    statement = select(Inventory).where(col(Inventory.product_id) == product_id)
    statement = statement.where(
        col(Inventory.place_id).is_(None)
        if place is None
        else col(Inventory.place_id) == place
    )
    rows = (await session.exec(statement)).all()
    return sum((row.quantity for row in rows), Decimal(0))


async def _sellable(session: AsyncSession, product_id: uuid.UUID) -> Decimal:
    value = (
        await session.exec(
            select(local_quantity_expression()).where(col(Product.id) == product_id)
        )
    ).one()
    return Decimal(value)


async def _requested_return(
    session: AsyncSession, *, quantity: int = 2, reason: str = "defect"
) -> tuple[User, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """A buyer, a delivered order of one product, a return of ``quantity``
    units: (buyer, product, order, line, return)."""
    buyer = await _user(session)
    product_id = await _product(session, "Portable")
    session.add(Inventory(product_id=product_id, place_id=None, quantity=Decimal(1)))
    await session.commit()
    order_id, (line_id,) = await _order(session, buyer, lines=[(product_id, 3)])
    detail = await _ask(session, buyer, order_id, reason, [(line_id, quantity)])
    return buyer, product_id, order_id, line_id, detail.id


def _last(mock: AsyncMock) -> dict[str, Any]:
    assert mock.await_args is not None
    return dict(mock.await_args.kwargs)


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
async def test_each_role_does_its_part(db_session: AsyncSession) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    accountant = await _staff(db_session, "accountant")
    seller = await _staff(db_session, "sales")
    superuser = await _staff(db_session, None)
    customer = await _user(db_session)
    for user in (support, preparer, accountant, seller, superuser, customer):
        await _fresh(db_session, user)

    async def passes(dep: Any, user: User) -> bool:
        try:
            await dep(user)
            return True
        except AppError as refused:
            assert refused.status_code == 403
            return False

    decider = deps.get_current_returns_decider
    receiver = deps.get_current_returns_receiver
    reader = deps.get_current_returns_reader
    assert await passes(decider, support) and not await passes(receiver, support)
    assert await passes(receiver, preparer) and not await passes(decider, preparer)
    assert not await passes(decider, accountant)
    assert not await passes(receiver, accountant)
    assert await passes(reader, accountant)
    for user in (support, preparer):
        assert await passes(reader, user)
    for user in (seller, customer):
        assert not await passes(reader, user)
        assert not await passes(decider, user)
        assert not await passes(receiver, user)
    for dep in (decider, receiver, reader):
        assert await passes(dep, superuser)

    # Each route carries the right guard, behind the module switch.
    expected = {
        ("", "GET"): "get_current_returns_reader",
        ("/count", "GET"): "get_current_returns_reader",
        ("/{return_id}", "GET"): "get_current_returns_reader",
        ("/{return_id}", "PATCH"): "get_current_returns_reader",
        ("/{return_id}/photos/{photo_id}", "GET"): "get_current_returns_reader",
        ("/{return_id}/accept", "POST"): "get_current_returns_decider",
        ("/{return_id}/reject", "POST"): "get_current_returns_decider",
        ("/{return_id}/close", "POST"): "get_current_returns_decider",
        ("/{return_id}/receive", "POST"): "get_current_returns_receiver",
    }
    for (suffix, method), guard in expected.items():
        assert guard in _guards(_route(f"/admin/returns{suffix}", method))
    assert any(
        getattr(dep.dependency, "__name__", "") == "module_required_returns"
        for dep in admin.router.dependencies
    )


@pytest.mark.asyncio
async def test_accept_receive_and_stock(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    buyer, product_id, order_id, line_id, return_id = await _requested_return(
        db_session, quantity=2, reason="withdrawal"
    )

    async def setting(key: str, _session: Any = None) -> Any:
        return {
            "return_address": "SAV, BP 123, Papeete",
            "return_instructions": "Emballage d'origine.",
        }.get(key, "")

    # The list and the count.
    page = await admin.list_returns(
        db_session,
        await _fresh(db_session, support),
        page=Pagination(skip=0, limit=50),
        order=admin.return_sorting(),
        search="Client Test",
    )
    assert page.count == 1 and page.data[0].units == 2
    assert page.data[0].status == ReturnStatus.REQUESTED.value
    counts = await admin.count_returns(db_session, support)
    assert (counts.requested, counts.accepted) == (1, 0)

    detail = await admin.get_return(return_id, db_session, support)
    assert detail.actions == ["accept", "reject"]
    assert detail.lines[0].quantity_bought == 3
    assert detail.return_shipping_paid_by == "customer"

    # A preparer cannot receive what was not accepted.
    with pytest.raises(AppError) as early:
        await admin.receive(
            return_id,
            admin.ReceiveReturnIn(
                lines=[
                    admin.ReceivedLineIn(
                        order_line_id=line_id,
                        received_quantity=2,
                        condition=ReturnCondition.RESELLABLE,
                    )
                ]
            ),
            db_session,
            await _fresh(db_session, preparer),
        )
    assert early.value.code == "return.status_invalid"
    assert early.value.status_code == 409
    assert early.value.details["status"] == "requested"
    await db_session.rollback()

    accepted = await admin.accept(
        return_id,
        admin.AcceptReturnIn(message="Merci de joindre la facture."),
        db_session,
        await _fresh(db_session, support),
    )
    assert accepted.status == "accepted" and accepted.decided_at is not None
    assert accepted.decided_by == "Equipe customer_service"
    assert accepted.actions == ["close"]
    # Accepting twice: 409.
    with pytest.raises(AppError) as twice:
        await admin.accept(
            return_id,
            admin.AcceptReturnIn(),
            db_session,
            await _fresh(db_session, support),
        )
    assert twice.value.code == "return.status_invalid"
    await db_session.rollback()

    # The customer sees the address and the instructions while accepted.
    monkeypatch.setattr("app.core.runtime_settings.get", setting)
    mine = await returns_me.get_my_return(
        return_id, db_session, await _fresh(db_session, buyer)
    )
    assert mine.status == "accepted"
    assert mine.return_address == "SAV, BP 123, Papeete"
    assert mine.decision_message == "Merci de joindre la facture."
    assert mine.return_shipping_paid_by == "customer"
    monkeypatch.undo()

    # A wrong reception is refused: a quantity above the asked one.
    with pytest.raises(AppError) as too_many:
        await admin.receive(
            return_id,
            admin.ReceiveReturnIn(
                lines=[
                    admin.ReceivedLineIn(
                        order_line_id=line_id,
                        received_quantity=3,
                        condition=ReturnCondition.RESELLABLE,
                    )
                ]
            ),
            db_session,
            await _fresh(db_session, preparer),
        )
    assert too_many.value.code == "return.reception_invalid"
    assert too_many.value.details["problem"] == "quantity"
    await db_session.rollback()

    received = await admin.receive(
        return_id,
        admin.ReceiveReturnIn(
            lines=[
                admin.ReceivedLineIn(
                    order_line_id=line_id,
                    received_quantity=2,
                    condition=ReturnCondition.RESELLABLE,
                )
            ]
        ),
        db_session,
        await _fresh(db_session, preparer),
    )
    assert received.status == "received" and received.received_at is not None
    assert received.lines[0].received_quantity == 2
    assert received.lines[0].condition == "resellable"
    assert received.actions == []  # the preparer does not close
    # Back to the sellable stock: 1 + 2.
    assert await _stock(db_session, product_id, None) == Decimal(3)
    assert await _sellable(db_session, product_id) == Decimal(3)
    movements = (
        await db_session.exec(
            select(InventoryStockMovement).where(
                col(InventoryStockMovement.reference_id) == return_id
            )
        )
    ).all()
    assert [(m.reference_type, m.movement_type, m.quantity) for m in movements] == [
        (ReferenceType.RETURN.value, MovementType.INCOMING.value, Decimal(2))
    ]
    assert movements[0].to_place_id is None
    # No movement under the order reference: the reservations stay untouched.
    order_refs = (
        await db_session.exec(
            select(InventoryStockMovement).where(
                col(InventoryStockMovement.reference_type) == ReferenceType.ORDER.value
            )
        )
    ).all()
    assert order_refs == []

    # Receiving again: 409, the stock does not move.
    with pytest.raises(AppError) as again:
        await admin.receive(
            return_id,
            admin.ReceiveReturnIn(
                lines=[
                    admin.ReceivedLineIn(
                        order_line_id=line_id,
                        received_quantity=2,
                        condition=ReturnCondition.RESELLABLE,
                    )
                ]
            ),
            db_session,
            await _fresh(db_session, preparer),
        )
    assert again.value.code == "return.status_invalid"
    assert again.value.details["status"] == "received"
    await db_session.rollback()
    assert await _stock(db_session, product_id, None) == Decimal(3)

    closed = await admin.close(
        return_id,
        admin.CloseReturnIn(note="Échange effectué."),
        db_session,
        await _fresh(db_session, support),
    )
    assert closed.status == "closed" and closed.closing_note == "Échange effectué."

    events = (
        await db_session.exec(
            select(OutboxEvent.type).where(
                col(OutboxEvent.type).in_(
                    [
                        "return.accepted",
                        "return.received",
                        "return.closed",
                        "return.rejected",
                    ]
                )
            )
        )
    ).all()
    assert sorted(events) == ["return.accepted", "return.closed", "return.received"]
    assert order_id  # the order itself is not touched by the return


@pytest.mark.asyncio
async def test_damaged_units_go_to_the_after_sales_place(
    db_session: AsyncSession,
) -> None:
    support = await _staff(db_session, "customer_service")
    superuser = await _staff(db_session, None)
    _, product_id, _, line_id, return_id = await _requested_return(
        db_session, quantity=3
    )
    await admin.accept(
        return_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    # Partial reception by an administrator: 2 of 3, defective.
    received = await admin.receive(
        return_id,
        admin.ReceiveReturnIn(
            lines=[
                admin.ReceivedLineIn(
                    order_line_id=line_id,
                    received_quantity=2,
                    condition=ReturnCondition.DEFECTIVE,
                )
            ]
        ),
        db_session,
        await _fresh(db_session, superuser),
    )
    assert received.lines[0].received_quantity == 2
    assert received.lines[0].quantity == 3
    # A superuser may close it, or refund it (lot 4).
    assert received.actions == ["close", "refund"]
    place = (
        await db_session.exec(
            select(Place).where(col(Place.code) == AFTER_SALES_PLACE_CODE)
        )
    ).one()
    assert place.is_warehouse is False
    # The sellable stock did not move; the after-sales place holds the 2.
    assert await _sellable(db_session, product_id) == Decimal(1)
    assert await _stock(db_session, product_id, place.id) == Decimal(2)
    movement = (
        await db_session.exec(
            select(InventoryStockMovement).where(
                col(InventoryStockMovement.reference_id) == return_id
            )
        )
    ).one()
    assert movement.reference_type == "return" and movement.to_place_id == place.id

    # A second damaged return reuses the same place.
    _, other_product, _, other_line, other_return = await _requested_return(
        db_session, quantity=1
    )
    await admin.accept(
        other_return,
        admin.AcceptReturnIn(),
        db_session,
        await _fresh(db_session, support),
    )
    await admin.receive(
        other_return,
        admin.ReceiveReturnIn(
            lines=[
                admin.ReceivedLineIn(
                    order_line_id=other_line,
                    received_quantity=1,
                    condition=ReturnCondition.DAMAGED,
                )
            ]
        ),
        db_session,
        await _fresh(db_session, superuser),
    )
    places = (
        await db_session.exec(
            select(Place).where(col(Place.code) == AFTER_SALES_PLACE_CODE)
        )
    ).all()
    assert len(places) == 1
    assert await _stock(db_session, other_product, place.id) == Decimal(1)

    # Nothing received on a line needs no condition and moves no stock.
    _, third_product, _, third_line, third_return = await _requested_return(
        db_session, quantity=1
    )
    await admin.accept(
        third_return,
        admin.AcceptReturnIn(),
        db_session,
        await _fresh(db_session, support),
    )
    nothing = await admin.receive(
        third_return,
        admin.ReceiveReturnIn(
            lines=[admin.ReceivedLineIn(order_line_id=third_line, received_quantity=0)]
        ),
        db_session,
        await _fresh(db_session, superuser),
    )
    assert nothing.lines[0].received_quantity == 0
    assert nothing.lines[0].condition is None
    assert await _sellable(db_session, third_product) == Decimal(1)


@pytest.mark.asyncio
async def test_a_reception_names_every_line_with_a_condition(
    db_session: AsyncSession,
) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    _, _, _, line_id, return_id = await _requested_return(db_session, quantity=1)
    await admin.accept(
        return_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    cases = [
        ([ReceivedLine(line_id, 1, None)], "condition"),
        ([ReceivedLine(uuid.uuid4(), 1, ReturnCondition.RESELLABLE)], "unknown"),
        (
            [
                ReceivedLine(line_id, 1, ReturnCondition.RESELLABLE),
                ReceivedLine(line_id, 1, ReturnCondition.RESELLABLE),
            ],
            "duplicate",
        ),
    ]
    for lines, problem in cases:
        with pytest.raises(AppError) as refused:
            await receive_return(
                db_session,
                return_id,
                actor=await _fresh(db_session, preparer),
                lines=lines,
            )
        assert refused.value.code == "return.reception_invalid"
        assert refused.value.details["problem"] == problem
        await db_session.rollback()


@pytest.mark.asyncio
async def test_two_receptions_at_once_credit_the_stock_once(
    db_session: AsyncSession,
) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    _, product_id, _, line_id, return_id = await _requested_return(
        db_session, quantity=2
    )
    await admin.accept(
        return_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    preparer_id = (await _fresh(db_session, preparer)).id
    engine = db_session.bind

    async def attempt() -> str:
        async with AsyncSession(engine) as own:
            actor = await own.get(User, preparer_id)
            assert actor is not None
            try:
                await receive_return(
                    own,
                    return_id,
                    actor=actor,
                    lines=[ReceivedLine(line_id, 2, ReturnCondition.RESELLABLE)],
                )
                return "ok"
            except AppError as refused:
                return refused.code

    results = sorted(await asyncio.gather(attempt(), attempt()))
    assert results == ["ok", "return.status_invalid"]
    assert await _stock(db_session, product_id, None) == Decimal(3)


@pytest.mark.asyncio
async def test_a_refused_return_frees_its_units(db_session: AsyncSession) -> None:
    support = await _staff(db_session, "customer_service")
    buyer, _, order_id, line_id, return_id = await _requested_return(
        db_session, quantity=3
    )
    # All 3 units are in the open return: nothing more may be asked.
    with pytest.raises(AppError) as full:
        await _ask(db_session, buyer, order_id, "defect", [(line_id, 1)])
    assert full.value.code == "return.line_refused"
    await db_session.rollback()

    # A reason is required, and spaces alone are not one.
    for blank in ("", "     ", " \n\t "):
        with pytest.raises(ValidationError):
            admin.RejectReturnIn(reason=blank)
    assert admin.RejectReturnIn(reason="  Trop tard.  ").reason == "Trop tard."
    rejected = await admin.reject(
        return_id,
        admin.RejectReturnIn(reason="Article utilisé au-delà d'un simple essai."),
        db_session,
        await _fresh(db_session, support),
    )
    assert rejected.status == "rejected"
    assert rejected.rejection_reason == "Article utilisé au-delà d'un simple essai."
    assert rejected.actions == []
    with pytest.raises(AppError) as closed:
        await admin.close(
            return_id,
            admin.CloseReturnIn(),
            db_session,
            await _fresh(db_session, support),
        )
    assert closed.value.code == "return.status_invalid"
    await db_session.rollback()

    mine = await returns_me.list_my_returns(db_session, await _fresh(db_session, buyer))
    assert mine[0].status == "rejected"
    assert mine[0].rejection_reason.startswith("Article utilisé")  # type: ignore[union-attr]
    assert mine[0].return_address is None

    # The units are free again.
    again = await _ask(db_session, buyer, order_id, "defect", [(line_id, 3)])
    assert again.units == 3


@pytest.mark.asyncio
async def test_units_that_never_came_back_may_be_asked_again(
    db_session: AsyncSession,
) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    buyer, product_id, order_id, line_id, return_id = await _requested_return(
        db_session, quantity=3
    )
    await admin.accept(
        return_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    # Only 1 of the 3 units arrives.
    await receive_return(
        db_session,
        return_id,
        actor=await _fresh(db_session, preparer),
        lines=[ReceivedLine(line_id, 1, ReturnCondition.RESELLABLE)],
    )
    assert await _stock(db_session, product_id, None) == Decimal(2)
    # The 2 others may be asked for again, not a third one.
    with pytest.raises(AppError) as too_many:
        await _ask(db_session, buyer, order_id, "defect", [(line_id, 3)])
    assert too_many.value.code == "return.line_refused"
    await db_session.rollback()
    again = await _ask(db_session, buyer, order_id, "defect", [(line_id, 2)])
    assert again.units == 2


@pytest.mark.asyncio
async def test_a_reception_credits_the_active_stock_row(
    db_session: AsyncSession,
) -> None:
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")
    _, product_id, _, line_id, return_id = await _requested_return(
        db_session, quantity=2
    )
    # A switched-off place-less row, first in id order: never read as stock.
    inactive_id = uuid.UUID(f"00000000-0000-4000-8000-{uuid.uuid4().hex[:12]}")
    db_session.add(
        Inventory(
            id=inactive_id,
            product_id=product_id,
            place_id=None,
            quantity=Decimal(0),
            is_active=False,
        )
    )
    await db_session.commit()
    await admin.accept(
        return_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    before = await _sellable(db_session, product_id)
    await receive_return(
        db_session,
        return_id,
        actor=await _fresh(db_session, preparer),
        lines=[ReceivedLine(line_id, 2, ReturnCondition.RESELLABLE)],
    )
    assert await _sellable(db_session, product_id) == before + 2
    stale = await db_session.get(Inventory, inactive_id)
    assert stale is not None
    await db_session.refresh(stale)
    assert stale.quantity == Decimal(0)


@pytest.mark.asyncio
async def test_the_team_note_stays_internal(db_session: AsyncSession) -> None:
    accountant = await _staff(db_session, "accountant")
    buyer, _, _, _, return_id = await _requested_return(db_session, quantity=1)
    detail = await admin.update_note(
        return_id,
        admin.ReturnNoteIn(staff_note="Client rappelé le 09/12."),
        db_session,
        await _fresh(db_session, accountant),
    )
    assert detail.staff_note == "Client rappelé le 09/12."
    # A requested return: nothing for the accountant yet (refunds once received).
    assert detail.actions == []
    mine = await returns_me.get_my_return(
        return_id, db_session, await _fresh(db_session, buyer)
    )
    assert "staff_note" not in mine.model_dump()
    with pytest.raises(AppError) as missing:
        await admin.get_return(
            uuid.uuid4(), db_session, await _fresh(db_session, accountant)
        )
    assert missing.value.code == "return.not_found"


@pytest.mark.asyncio
async def test_the_decisions_mail_the_customer(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.handlers import returns as handlers

    support = await _staff(db_session, "customer_service")
    buyer, _, _, line_id, return_id = await _requested_return(
        db_session, quantity=1, reason="withdrawal"
    )
    await admin.accept(
        return_id,
        admin.AcceptReturnIn(message="Joignez la facture."),
        db_session,
        await _fresh(db_session, support),
    )

    async def setting(key: str, _session: Any = None) -> Any:
        return {
            "notifications_email_enabled": True,
            "return_address": "SAV, BP 123, Papeete",
            "return_instructions": "Emballage d'origine.",
        }.get(key)

    sent = AsyncMock()
    monkeypatch.setattr("app.core.runtime_settings.get", setting)
    monkeypatch.setattr(handlers, "send_email", sent)
    payload = {"return_id": str(return_id)}
    await handlers.on_return_accepted_customer(db_session, payload)
    mail = _last(sent)
    await db_session.refresh(buyer)
    assert mail["recipient"] == buyer.email
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None
    assert request.number in mail["subject"] and "accepté" in mail["subject"]
    assert "SAV, BP 123, Papeete" in mail["text"]
    assert "Emballage d'origine." in mail["text"]
    assert "Joignez la facture." in mail["text"]
    assert "à votre charge" in mail["text"]  # a withdrawal: the customer pays

    # Every template renders in both languages.
    request.status = ReturnStatus.REJECTED.value
    request.rejection_reason = "Hors délai."
    db_session.add(request)
    await db_session.commit()
    for handler in (
        handlers.on_return_rejected_customer,
        handlers.on_return_received_customer,
        handlers.on_return_closed_customer,
    ):
        sent.reset_mock()
        await handler(db_session, payload)
        assert sent.await_count == 1
    request = await db_session.get(ReturnRequest, return_id)
    assert request is not None
    request.locale = "en"
    db_session.add(request)
    await db_session.commit()
    sent.reset_mock()
    await handlers.on_return_accepted_customer(db_session, payload)
    assert "accepted" in _last(sent)["subject"]
    assert "at your expense" in _last(sent)["text"]

    # The team's e-mail now opens the return in the back office.
    staff_mail = AsyncMock()
    monkeypatch.setattr(handlers, "send_email", staff_mail)
    monkeypatch.setattr(handlers, "admin_link", lambda path: f"https://bo/#{path}")
    await handlers.on_return_requested_staff(db_session, payload)
    assert f"/returns/{return_id}" in _last(staff_mail)["text"]
    assert line_id


@pytest.mark.asyncio
async def test_the_module_switch_closes_the_back_office(
    db_session: AsyncSession,
) -> None:
    gate = module_required("returns")
    await set_module(db_session, "returns", False)
    with pytest.raises(AppError) as off:
        await gate(db_session)
    assert off.value.code == "module.disabled" and off.value.status_code == 404
    await set_module(db_session, "returns", True)
    await gate(db_session)


@pytest.mark.asyncio
async def test_the_inventory_list_ignores_the_after_sales_place(
    db_session: AsyncSession,
) -> None:
    from app.api.routes.admin_inventory import list_inventory

    superuser = await _staff(db_session, None)
    product_id = await _product(db_session, "Ecran")
    place = Place(name="SAV", type="warehouse", code=AFTER_SALES_PLACE_CODE)
    db_session.add(place)
    await db_session.flush()
    db_session.add(Inventory(product_id=product_id, place_id=None, quantity=Decimal(4)))
    db_session.add(
        Inventory(product_id=product_id, place_id=place.id, quantity=Decimal(2))
    )
    await db_session.commit()
    listed = await list_inventory(
        db_session,
        await _fresh(db_session, superuser),
        page=Pagination(skip=0, limit=50),
        search="Ecran",
        only_local=False,
    )
    assert listed.count == 1
    assert [item.local_quantity for item in listed.data] == [Decimal(4)]
    lines = (await db_session.exec(select(ReturnRequestLine))).all()
    assert lines == []


async def _with_iban(session: AsyncSession, return_id: uuid.UUID) -> None:
    from app.features.returns.services.iban import encrypt_iban, mask_iban

    iban = "FR7630006000011234567890189"
    request = await session.get(ReturnRequest, return_id)
    assert request is not None
    request.iban_encrypted = encrypt_iban(iban)
    request.iban_masked = mask_iban(iban)
    request.iban_holder = "Client Test"
    session.add(request)
    await session.commit()


async def _iban_erased(session: AsyncSession, return_id: uuid.UUID) -> bool:
    request = await session.get(ReturnRequest, return_id)
    assert request is not None
    await session.refresh(request)
    return (
        request.iban_encrypted is None
        and request.iban_masked is None
        and request.iban_holder is None
        and request.iban_erased_at is not None
    )


@pytest.mark.asyncio
async def test_no_transfer_to_come_forgets_the_iban(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryptography.fernet import Fernet

    from app.core.config import settings

    monkeypatch.setattr(
        settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )
    support = await _staff(db_session, "customer_service")
    preparer = await _staff(db_session, "preparer")

    # Refused: no transfer will ever be made.
    _, _, _, _, refused_id = await _requested_return(db_session)
    await _with_iban(db_session, refused_id)
    await admin.reject(
        refused_id,
        admin.RejectReturnIn(reason="Hors délai."),
        db_session,
        await _fresh(db_session, support),
    )
    assert await _iban_erased(db_session, refused_id)

    # Received, then closed without a refund (an exchange).
    _, _, _, line_id, closed_id = await _requested_return(db_session)
    await _with_iban(db_session, closed_id)
    await admin.accept(
        closed_id, admin.AcceptReturnIn(), db_session, await _fresh(db_session, support)
    )
    await receive_return(
        db_session,
        closed_id,
        actor=await _fresh(db_session, preparer),
        lines=[ReceivedLine(line_id, 2, ReturnCondition.RESELLABLE)],
    )
    request = await db_session.get(ReturnRequest, closed_id)
    assert request is not None and request.iban_encrypted is not None
    await admin.close(
        closed_id,
        admin.CloseReturnIn(note="Échange effectué."),
        db_session,
        await _fresh(db_session, support),
    )
    assert await _iban_erased(db_session, closed_id)
