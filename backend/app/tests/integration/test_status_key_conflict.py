"""The generated admin routes of the status tables, over HTTP on a real
database: creating, renaming or reactivating a status while another active
one has its key (an order status's name; a shipping status's entity and
code) is refused, 409 ``status.key.conflict``, and nothing is written; a
deactivated status may share the key of the active one."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import httpx2
import pytest
import pytest_asyncio
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.status import get_or_create_status
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order_status import OrderStatus
from app.features.shipping.crud.status import crud_status_definition
from app.features.shipping.models.status import StatusDefinition
from app.main import app
from app.tests import factories

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_rate_limit")]

ORDER_STATUSES = "/api/v1/order-status/"
SHIPPING_STATUSES = "/api/v1/shipping/status_definition/"
CONFLICT = (409, "status.key.conflict")


@pytest_asyncio.fixture
async def api(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[httpx2.AsyncClient, None]:
    """The application over HTTP on the test database, as an administrator."""
    monkeypatch.setattr("app.core.db.engine", db_session.bind)
    admin = await factories.make_admin(db_session)
    headers = factories.bearer(admin)
    await db_session.commit()
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as client:
        yield client


def _answer(response: httpx2.Response) -> tuple[int, str | None]:
    error = response.json().get("error") or {}
    return response.status_code, error.get("code")


async def _rows(session: AsyncSession, model: Any) -> dict[str, tuple[str, bool]]:
    """Each row of ``model``'s table, by id: its name, whether it is active."""
    session.expire_all()
    found = await session.exec(select(model))
    return {str(row.id): (row.name, row.is_active) for row in found.all()}


async def test_an_order_status_name_stays_unique_among_the_active_ones(
    api: httpx2.AsyncClient, db_session: AsyncSession
) -> None:
    pending = (await get_or_create_status(db_session, crud_order_status, "Pending")).id
    paid = (await get_or_create_status(db_session, crud_order_status, "Paid")).id
    await db_session.commit()
    before = await _rows(db_session, OrderStatus)

    created = await api.post(ORDER_STATUSES, json={"name": "Pending"})
    renamed = await api.put(f"{ORDER_STATUSES}{paid}", json={"name": "Pending"})

    assert _answer(created) == CONFLICT
    assert created.json()["error"]["message"] == (
        "Another active status already has this name or code: deactivate it first."
    )
    assert _answer(renamed) == CONFLICT
    assert await _rows(db_session, OrderStatus) == before

    # Deactivated, the status keeps its name beside the active one created
    # again; reactivating it while that one is active is refused.
    off = await api.put(f"{ORDER_STATUSES}{pending}", json={"is_active": False})
    again = await api.post(ORDER_STATUSES, json={"name": "Pending"})
    back_on = await api.put(f"{ORDER_STATUSES}{pending}", json={"is_active": True})

    assert off.status_code == 200 and again.status_code == 200
    assert _answer(back_on) == CONFLICT
    rows = await _rows(db_session, OrderStatus)
    assert rows[str(pending)] == ("Pending", False)
    assert rows[again.json()["id"]] == ("Pending", True)


async def test_a_shipping_status_code_stays_unique_per_entity_among_the_active_ones(
    api: httpx2.AsyncClient, db_session: AsyncSession
) -> None:
    shipped = await get_or_create_status(
        db_session, crud_status_definition, ("route_tracking", "shipped")
    )
    shipped_id, shipped_name = shipped.id, shipped.name
    delivered = (
        await get_or_create_status(
            db_session, crud_status_definition, ("route_tracking", "delivered")
        )
    ).id
    await db_session.commit()
    before = await _rows(db_session, StatusDefinition)

    created = await api.post(
        SHIPPING_STATUSES,
        json={"entity": "route_tracking", "code": "shipped", "name": "Bis"},
    )
    recoded = await api.put(f"{SHIPPING_STATUSES}{delivered}", json={"code": "shipped"})
    other_entity = await api.post(
        SHIPPING_STATUSES,
        json={"entity": "consolidation", "code": "shipped", "name": "Expédiée"},
    )

    assert _answer(created) == CONFLICT
    assert _answer(recoded) == CONFLICT
    assert other_entity.status_code == 200
    after = await _rows(db_session, StatusDefinition)
    assert after == {**before, other_entity.json()["id"]: ("Expédiée", True)}
    assert after[str(shipped_id)] == (shipped_name, True)
