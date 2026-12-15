"""get_or_create_status: one helper for the order, payment and shipping
status tables, through each CRUD's own lookup and create_draft (in a
savepoint). The race of two creations: integration/test_status_get_or_create.py."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.features.base.status import get_or_create_status
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.statuses import PAYMENT_STATUS_CATALOGUE
from app.features.shipping.crud.status import crud_status_definition
from app.features.shipping.statuses import SHIPPING_STATUS_CATALOGUE


def _session() -> AsyncMock:
    """A session whose savepoint (``begin_nested``) opens and closes."""
    session = AsyncMock()
    session.begin_nested = MagicMock()
    return session


class _Refusal(Exception):
    """The driver's error of a refused write, naming the constraint."""

    def __init__(self, constraint: str) -> None:
        super().__init__(constraint)
        self.diag = SimpleNamespace(constraint_name=constraint)


def _refused(constraint: str) -> IntegrityError:
    return IntegrityError("INSERT …", {}, _Refusal(constraint))


@pytest.mark.anyio
async def test_an_existing_status_is_returned_and_nothing_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session()
    existing = PaymentStatus(name="Voided")
    lookup = AsyncMock(return_value=existing)
    create = AsyncMock()
    monkeypatch.setattr(crud_payment_status, "get_by_name", lookup)
    monkeypatch.setattr(crud_payment_status, "create_draft", create)

    found = await get_or_create_status(session, crud_payment_status, "Voided")

    assert found is existing
    lookup.assert_awaited_once_with(session, name="Voided")
    create.assert_not_awaited()


@pytest.mark.anyio
async def test_a_missing_payment_status_is_created_from_the_catalogue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session()
    created = PaymentStatus(name="Cancelled")
    create = AsyncMock(return_value=created)
    monkeypatch.setattr(
        crud_payment_status, "get_by_name", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(crud_payment_status, "create_draft", create)

    result = await get_or_create_status(session, crud_payment_status, "Cancelled")

    assert result is created
    create.assert_awaited_once()
    assert create.await_args is not None
    kwargs = create.await_args.kwargs
    assert kwargs["session"] is session and kwargs["user"] is None
    assert kwargs["data"].name == "Cancelled"
    assert kwargs["data"].description == PAYMENT_STATUS_CATALOGUE["Cancelled"]
    session.begin_nested.assert_called_once_with()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_a_missing_shipping_status_is_created_from_the_catalogue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session()
    lookup = AsyncMock(return_value=None)
    create = AsyncMock(return_value=SimpleNamespace())
    monkeypatch.setattr(crud_status_definition, "get_by_code", lookup)
    monkeypatch.setattr(crud_status_definition, "create_draft", create)

    await get_or_create_status(
        session, crud_status_definition, ("consolidation", "delivered")
    )

    lookup.assert_awaited_once_with(session, entity="consolidation", code="delivered")
    assert create.await_args is not None
    data = create.await_args.kwargs["data"]
    spec = next(
        s
        for s in SHIPPING_STATUS_CATALOGUE
        if (s["entity"], s["code"]) == ("consolidation", "delivered")
    )
    assert data.model_dump(exclude_unset=True) == spec
    assert (data.name, data.sequence_order, data.is_terminal) == ("Livrée", 50, True)
    assert (data.ui_color, data.ui_icon) == ("green", "done_all")


@pytest.mark.anyio
async def test_a_missing_order_status_is_created_by_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session()
    create = AsyncMock(return_value=SimpleNamespace())
    monkeypatch.setattr(crud_order_status, "get_by_name", AsyncMock(return_value=None))
    monkeypatch.setattr(crud_order_status, "create_draft", create)

    await get_or_create_status(session, crud_order_status, "Paid")

    assert create.await_args is not None
    assert create.await_args.kwargs["data"].model_dump(exclude_unset=True) == {
        "name": "Paid"
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("crud", "lookup", "key"),
    [
        (crud_payment_status, "get_by_name", "Paid"),  # an order status
        (crud_status_definition, "get_by_code", ("consolidation", "in_progress")),
    ],
)
async def test_a_status_outside_the_catalogue_is_refused(
    monkeypatch: pytest.MonkeyPatch, crud: Any, lookup: str, key: Any
) -> None:
    """Created on the fly, it would differ from every seeded row."""
    monkeypatch.setattr(crud, lookup, AsyncMock(return_value=None))
    create = AsyncMock()
    monkeypatch.setattr(crud, "create_draft", create)

    with pytest.raises(ValueError, match="unknown"):
        await get_or_create_status(AsyncMock(), crud, key)
    create.assert_not_awaited()


@pytest.mark.anyio
async def test_a_status_created_meanwhile_is_the_one_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The unique index refused the row: another transaction created the
    status and committed; its row is read again and returned."""
    winner = PaymentStatus(name="Cancelled")
    lookup = AsyncMock(side_effect=[None, winner])
    monkeypatch.setattr(crud_payment_status, "get_by_name", lookup)
    monkeypatch.setattr(
        crud_payment_status,
        "create_draft",
        AsyncMock(side_effect=_refused(crud_payment_status.key_index)),
    )

    found = await get_or_create_status(_session(), crud_payment_status, "Cancelled")

    assert found is winner
    assert lookup.await_count == 2


@pytest.mark.anyio
async def test_another_refusal_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(crud_order_status, "get_by_name", lookup)
    monkeypatch.setattr(
        crud_order_status,
        "create_draft",
        AsyncMock(side_effect=_refused("order_statuses_created_by_id_fkey")),
    )

    with pytest.raises(IntegrityError):
        await get_or_create_status(_session(), crud_order_status, "Paid")
    lookup.assert_awaited_once()


def test_every_catalogue_entry_is_a_valid_row() -> None:
    for name in PAYMENT_STATUS_CATALOGUE:
        assert crud_payment_status.catalogue_entry(name).name == name
    keys = [(s["entity"], s["code"]) for s in SHIPPING_STATUS_CATALOGUE]
    assert len(keys) == len(set(keys))
    for entity, code in keys:
        entry = crud_status_definition.catalogue_entry((entity, code))
        assert (entry.entity, entry.code) == (entity, code)
