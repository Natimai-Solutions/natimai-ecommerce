"""The list dependencies of ``app.api.pagination``: the page (``skip`` /
``limit`` within each list's bounds), the sort (``sort_by`` /
``descending`` against an allow-list, ``query.order_by_not_allowed``
otherwise) and :func:`fetch_page` (a count without the ORDER BY, like
``CrudBase.count``)."""

from __future__ import annotations

from collections.abc import Generator
from typing import Annotated, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlmodel import col, select

from app.api.pagination import (
    Pagination,
    fetch_page,
    order_by_clauses,
    pagination,
    sorting,
)
from app.core.errors import AppError, register_error_handlers
from app.features.product.crud.brand import crud_brand
from app.features.product.models.brand import Brand

PG = postgresql.dialect()  # type: ignore[no-untyped-call]

SORTS: dict[str, Any] = {"name": Brand.name, "created_at": Brand.created_at}


def _sql(clauses: list[Any]) -> str:
    statement = select(Brand).order_by(*clauses)
    compiled = str(statement.compile(dialect=PG))
    return compiled.split("ORDER BY ", 1)[1]


@pytest.fixture
def list_client() -> Generator[TestClient, None, None]:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/brands")
    async def list_brands(
        page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
        order: Annotated[
            list[Any],
            Depends(sorting(SORTS, default="created_at", tiebreak=col(Brand.id))),
        ],
    ) -> dict[str, Any]:
        return {"skip": page.skip, "limit": page.limit, "order": _sql(order)}

    with TestClient(app) as test_client:
        yield test_client


def test_the_page_defaults_to_the_lists_size(list_client: TestClient) -> None:
    body = list_client.get("/brands").json()

    assert (body["skip"], body["limit"]) == (0, 50)


def test_the_page_asked_for(list_client: TestClient) -> None:
    body = list_client.get("/brands", params={"skip": 100, "limit": 200}).json()

    assert (body["skip"], body["limit"]) == (100, 200)


@pytest.mark.parametrize(
    "params", [{"limit": 201}, {"limit": 0}, {"skip": -1}], ids=str
)
def test_a_page_out_of_bounds_is_refused(
    list_client: TestClient, params: dict[str, int]
) -> None:
    assert list_client.get("/brands", params=params).status_code == 422


def test_the_default_sort_is_the_lists(list_client: TestClient) -> None:
    body = list_client.get("/brands").json()

    assert body["order"] == ("brands.created_at DESC NULLS LAST, brands.id")


def test_the_sort_asked_for(list_client: TestClient) -> None:
    body = list_client.get(
        "/brands", params={"sort_by": "name", "descending": "false"}
    ).json()

    assert body["order"] == "brands.name ASC, brands.id"


def test_an_unknown_sort_is_refused(list_client: TestClient) -> None:
    response = list_client.get("/brands", params={"sort_by": "id; drop table"})

    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "query.order_by_not_allowed",
        "message": "Sorting not allowed on this field.",
        "details": {
            "sort_by": "id; drop table",
            "allowed": ["created_at", "name"],
        },
    }


def test_the_schema_lists_the_allowed_sorts(list_client: TestClient) -> None:
    parameters = {
        p["name"]: p
        for p in list_client.app.openapi()["paths"]["/brands"]["get"]["parameters"]  # type: ignore[attr-defined]
    }

    assert parameters["sort_by"]["schema"]["enum"] == ["created_at", "name"]
    assert parameters["sort_by"]["schema"]["default"] == "created_at"
    assert parameters["descending"]["schema"]["default"] is True
    assert parameters["limit"]["schema"]["maximum"] == 200
    assert parameters["limit"]["schema"]["default"] == 50


def test_a_default_sort_outside_the_allow_list_is_a_bug() -> None:
    with pytest.raises(ValueError):
        sorting(SORTS, default="id", tiebreak=col(Brand.id))


def test_order_by_clauses_refuses_an_unknown_column() -> None:
    with pytest.raises(AppError) as refused:
        order_by_clauses(
            SORTS, "hashed_password", descending=False, tiebreak=col(Brand.id)
        )

    assert refused.value.status_code == 400
    assert refused.value.code == "query.order_by_not_allowed"
    assert refused.value.details == {
        "sort_by": "hashed_password",
        "allowed": ["created_at", "name"],
    }


def test_a_pagination_restricts_a_statement() -> None:
    statement = Pagination(skip=20, limit=10).apply(select(Brand))
    compiled = statement.compile(dialect=PG)

    assert "LIMIT" in str(compiled) and "OFFSET" in str(compiled)
    assert compiled.params["param_1"] == 10
    assert compiled.params["param_2"] == 20


@pytest.mark.asyncio
async def test_fetch_page_counts_without_the_order() -> None:
    executed: list[Any] = []
    brands = [Brand(name="A"), Brand(name="B")]

    async def exec_(statement: Any) -> Any:
        executed.append(statement)
        result = MagicMock()
        result.one.return_value = 12
        result.all.return_value = brands
        return result

    session = AsyncMock()
    session.exec.side_effect = exec_
    statement = (
        select(Brand).where(col(Brand.name) != "Z").order_by(col(Brand.created_at))
    )

    rows, count = await fetch_page(
        session,
        statement,
        Pagination(skip=10, limit=5),
        [col(Brand.name).desc(), col(Brand.id)],
    )

    assert (rows, count) == (brands, 12)
    count_sql, rows_sql = (str(s.compile(dialect=PG)) for s in executed)
    assert "count(*)" in count_sql
    assert "ORDER BY" not in count_sql
    assert "!=" in count_sql
    # The order asked for replaces the statement's own.
    assert rows_sql.split("ORDER BY ", 1)[1].startswith("brands.name DESC, brands.id")
    assert "created_at" not in rows_sql.split("ORDER BY ", 1)[1]
    assert "LIMIT" in rows_sql and "OFFSET" in rows_sql


@pytest.mark.asyncio
async def test_the_crud_count_drops_the_order() -> None:
    """``CrudBase.count`` (the generated lists' total) counts without the
    ORDER BY of the statement it is given."""
    result = MagicMock()
    result.one.return_value = 3
    session = AsyncMock()
    session.exec.return_value = result
    statement = (
        select(Brand).where(col(Brand.name) != "Z").order_by(col(Brand.name).desc())
    )

    assert await crud_brand.count(session, statement) == 3

    count_sql = str(session.exec.await_args.args[0].compile(dialect=PG))
    assert "count(*)" in count_sql
    assert "!=" in count_sql
    assert "ORDER BY" not in count_sql
