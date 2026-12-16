"""The lists ``BaseRouter`` generates, over HTTP (mocked session): the sort
is checked against the router's ``sortable_fields`` (``sort_by``, or its
former name ``order_by``) and refused with ``query.order_by_not_allowed``
(400, no longer a 500 on an unknown column, nor any column of the table on
a known one); the id always breaks ties; ``include_archived`` and the row
scope follow the router's policy."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Generator
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlmodel import col

from app.api.base_router import BaseRouter
from app.api.deps import get_current_user_optional
from app.api.policy import AUTHENTICATED, Policy
from app.api.routes.product import ADMIN_SORTS
from app.core.db import get_db
from app.core.errors import AppError
from app.features.order.crud.order_crud import crud_order
from app.features.place.crud import crud_place
from app.features.product.crud.brand import crud_brand
from app.features.product.models.brand import Brand
from app.features.user.models.user import User
from app.main import app

PG = postgresql.dialect()  # type: ignore[no-untyped-call]

CUSTOMER = SimpleNamespace(
    id=uuid.uuid4(), is_superuser=False, is_active=True, staff_role=None
)
SUPERUSER = SimpleNamespace(
    id=uuid.uuid4(), is_superuser=True, is_active=True, staff_role=None
)


@pytest.fixture
def caller() -> list[SimpleNamespace | None]:
    """Who calls: anonymous unless a test signs someone in."""
    return [None]


@pytest.fixture(autouse=True)
def _overrides(caller: list[SimpleNamespace | None]) -> Generator[None, None, None]:
    async def _current_user_optional() -> SimpleNamespace | None:
        return caller[0]

    async def _get_db() -> AsyncGenerator[SimpleNamespace, None]:
        yield SimpleNamespace(commit=AsyncMock())

    app.dependency_overrides[get_current_user_optional] = _current_user_optional
    app.dependency_overrides[get_db] = _get_db
    yield
    app.dependency_overrides.clear()


def _order_sql(read_multi: AsyncMock) -> str:
    assert read_multi.await_args is not None
    clauses = read_multi.await_args.kwargs["order_by"]
    return ", ".join(str(c.compile(dialect=PG)) for c in clauses)


def _refused_sort(response: Any, sort_by: str, allowed: list[str]) -> None:
    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "query.order_by_not_allowed",
        "message": "Sorting not allowed on this field.",
        "details": {"sort_by": sort_by, "allowed": allowed},
    }


@pytest.mark.parametrize("parameter", ["sort_by", "order_by"])
def test_an_unknown_sort_is_refused(
    client: TestClient, caller: list[SimpleNamespace | None], parameter: str
) -> None:
    caller[0] = SUPERUSER

    response = client.get("/api/v1/address/", params={parameter: "hashed_password"})

    _refused_sort(response, "hashed_password", ["city", "created_at", "postal_code"])


@pytest.mark.parametrize("parameter", ["sort_by", "order_by"])
def test_an_unknown_sort_on_a_public_list_is_refused(
    client: TestClient, parameter: str
) -> None:
    for path in ("/api/v1/brand/", "/api/v1/category/", "/api/v1/product/"):
        response = client.get(path, params={parameter: "nope"})
        assert response.status_code == 400, path
        assert response.json()["error"]["code"] == "query.order_by_not_allowed"


def test_a_closed_list_asks_to_sign_in_before_checking_the_sort(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/address/", params={"sort_by": "nope"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "resource.authentication_required"


def test_an_unknown_product_sort_is_refused(client: TestClient) -> None:
    response = client.get("/api/v1/product/", params={"sort": "cheapest"})

    _refused_sort(response, "cheapest", sorted(ADMIN_SORTS))


@pytest.mark.parametrize("user", [None, SUPERUSER], ids=["visitor", "superuser"])
def test_an_admin_product_sort_does_not_let_an_unknown_order_by_through(
    client: TestClient,
    caller: list[SimpleNamespace | None],
    user: SimpleNamespace | None,
) -> None:
    """The admin sort replaces the generic one, which is still checked: the
    same request is refused to a visitor and to a superuser alike."""
    caller[0] = user

    response = client.get(
        "/api/v1/product/",
        params={"sort": "price_asc", "order_by": "hashed_password"},
    )

    _refused_sort(response, "hashed_password", ["created_at", "modify_at", "name"])


def test_the_list_sorts_on_an_allowed_column_then_the_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_brand, "read_multi", read_multi)

    response = client.get(
        "/api/v1/brand/", params={"sort_by": "name", "descending": "true"}
    )

    assert response.status_code == 200
    assert response.json() == {"data": [], "count": 0}
    assert _order_sql(read_multi) == "brands.name DESC NULLS LAST, brands.id"


def test_the_former_order_by_still_sorts(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_brand, "read_multi", read_multi)

    response = client.get("/api/v1/brand/", params={"order_by": "created_at"})

    assert response.status_code == 200
    assert _order_sql(read_multi) == "brands.created_at ASC, brands.id"


def test_without_a_sort_the_list_keeps_the_cruds_order_then_the_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_brand, "read_multi", read_multi)

    client.get("/api/v1/brand/", params={"skip": 500, "limit": 500})

    assert read_multi.await_args is not None
    assert _order_sql(read_multi) == "brands.name, brands.id"
    assert (
        read_multi.await_args.kwargs["skip"],
        read_multi.await_args.kwargs["limit"],
    ) == (500, 500)


@pytest.mark.parametrize(
    ("user", "archived"),
    [(CUSTOMER, False), (SUPERUSER, True)],
    ids=["customer", "superuser"],
)
def test_include_archived_is_a_superusers(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caller: list[SimpleNamespace | None],
    user: SimpleNamespace,
    archived: bool,
) -> None:
    """Any signed-in user lists the places; only a superuser gets the
    switched-off ones when asking for them (a customer's flag is ignored)."""
    caller[0] = user
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_place, "read_multi", read_multi)

    response = client.get("/api/v1/place/", params={"include_archived": "true"})

    assert response.status_code == 200
    assert read_multi.await_args is not None
    assert read_multi.await_args.kwargs["include_archived"] is archived


def test_a_customer_lists_their_own_active_orders(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caller: list[SimpleNamespace | None],
) -> None:
    caller[0] = CUSTOMER
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_order, "read_multi", read_multi)

    response = client.get("/api/v1/order/")

    assert response.status_code == 200
    assert read_multi.await_args is not None
    scope = read_multi.await_args.kwargs["filter"].compile(dialect=PG)
    assert str(scope) == (
        "orders.user_id = %(user_id_1)s::UUID AND orders.is_active IS true"
    )
    assert scope.params == {"user_id_1": CUSTOMER.id}
    assert _order_sql(read_multi) == "orders.created_at DESC, orders.id"


def test_a_superuser_lists_every_order(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caller: list[SimpleNamespace | None],
) -> None:
    caller[0] = SUPERUSER
    read_multi = AsyncMock(return_value={"data": [], "count": 0})
    monkeypatch.setattr(crud_order, "read_multi", read_multi)

    response = client.get("/api/v1/order/", params={"sort_by": "order_number"})

    assert response.status_code == 200
    assert read_multi.await_args is not None
    assert read_multi.await_args.kwargs["filter"] is None
    assert _order_sql(read_multi) == "orders.order_number ASC, orders.id"


def _scoped_brand_router() -> BaseRouter[Any, Any, Any, Any, Any, Any]:
    crud = AsyncMock()
    crud.model = Brand
    crud.check_user_permission.return_value = True
    crud.read.return_value = Brand(name="Acme")
    return BaseRouter(
        name="scoped",
        crud=crud,
        policy=Policy(
            read=AUTHENTICATED,
            scope=lambda user: col(Brand.created_by_id) == (user.id if user else None),
        ),
    )


def _session_finding(row: Any) -> Any:
    found = SimpleNamespace(first=lambda: row)
    return SimpleNamespace(exec=AsyncMock(return_value=found))


@pytest.mark.asyncio
async def test_a_row_outside_the_scope_is_not_found() -> None:
    read = _scoped_brand_router().generate_read_endpoint()
    id = uuid.uuid4()

    with pytest.raises(AppError) as refused:
        await read(
            session=_session_finding(None), id=id, current_user=cast(User, CUSTOMER)
        )

    assert refused.value.status_code == 404
    assert refused.value.code == "resource.not_found"
    assert refused.value.details == {"resource": "scoped", "id": str(id)}


@pytest.mark.asyncio
async def test_a_row_inside_the_scope_is_read() -> None:
    read = _scoped_brand_router().generate_read_endpoint()

    brand = await read(
        session=_session_finding(uuid.uuid4()),
        id=uuid.uuid4(),
        current_user=cast(User, CUSTOMER),
    )

    assert brand.name == "Acme"


@pytest.mark.asyncio
async def test_a_superuser_reads_outside_any_scope() -> None:
    session = _session_finding(None)
    read = _scoped_brand_router().generate_read_endpoint()

    brand = await read(
        session=session, id=uuid.uuid4(), current_user=cast(User, SUPERUSER)
    )

    assert brand.name == "Acme"
    session.exec.assert_not_awaited()
