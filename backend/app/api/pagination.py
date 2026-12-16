"""Server-side lists: which page, in which order, how many rows in all.

A list route takes its page and its order as dependencies and runs its
filtered statement through :func:`fetch_page`::

    ORDER_SORTS = {"created_at": Order.created_at, "order_number": ...}

    @router.get("", response_model=AdminOrdersPage)
    async def list_orders(
        session: SessionDep,
        _reader: CurrentOrderReader,
        page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
        order: Annotated[
            list[Any],
            Depends(sorting(ORDER_SORTS, default="created_at", tiebreak=Order.id)),
        ],
    ) -> AdminOrdersPage:
        rows, count = await fetch_page(session, statement, page, order)
        return AdminOrdersPage(data=rows, count=count)

The query parameters keep the names every screen sends: ``skip`` and
``limit``, ``sort_by`` and ``descending``. A column outside the list's
allow-list is refused with ``query.order_by_not_allowed`` (400), never
handed to the database. Declare the caller's guard before the sort:
dependencies are solved in order, so a caller without access is refused
before the list tells them which columns it sorts on.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar, TypeVarTuple, overload

from fastapi import Query
from sqlalchemy.sql.expression import GenerativeSelect
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import Select, SelectOfScalar

from app.core.errors import AppError

RowType = TypeVar("RowType")
Columns = TypeVarTuple("Columns")
StatementType = TypeVar("StatementType", bound=GenerativeSelect)


@dataclass(frozen=True, slots=True)
class Pagination:
    """The rows asked for: ``limit`` rows after the first ``skip``."""

    skip: int
    limit: int

    def apply(self, statement: StatementType) -> StatementType:
        """``statement`` restricted to this page."""
        return statement.offset(self.skip).limit(self.limit)


def pagination(*, default: int, maximum: int) -> Callable[..., Pagination]:
    """The ``skip`` / ``limit`` query parameters of a list: ``limit`` rows by
    default, at most ``maximum`` (a larger one is refused, 422)."""

    def dependency(
        skip: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=maximum)] = default,
    ) -> Pagination:
        return Pagination(skip=skip, limit=limit)

    return dependency


def order_by_not_allowed(sort_by: str, fields: Mapping[str, Any]) -> AppError:
    """The 400 of a sort on a column the list does not offer."""
    return AppError(
        code="query.order_by_not_allowed",
        status_code=400,
        message="Sorting not allowed on this field.",
        details={"sort_by": sort_by, "allowed": sorted(fields)},
    )


def order_by_clauses(
    fields: Mapping[str, Any], sort_by: str, *, descending: bool, tiebreak: Any
) -> list[Any]:
    """The ORDER BY of ``sort_by``, one of ``fields`` (name → column), then
    ``tiebreak`` (a unique column: a page never shifts on equal values).
    Descending puts the rows without a value last, like ascending does."""
    if sort_by not in fields:
        raise order_by_not_allowed(sort_by, fields)
    column = col(fields[sort_by])
    return [column.desc().nulls_last() if descending else column.asc(), tiebreak]


def sorting(
    fields: Mapping[str, Any],
    *,
    default: str,
    descending: bool = True,
    tiebreak: Any,
) -> Callable[..., list[Any]]:
    """The ``sort_by`` / ``descending`` query parameters of a list, checked
    against ``fields`` (name → column): the dependency gives the ORDER BY
    clauses (:func:`order_by_clauses`). The allowed names are published in
    the schema, so the generated types know them."""
    if default not in fields:
        raise ValueError(f"default sort {default!r} is not one of {sorted(fields)}")
    descending_by_default = descending

    def dependency(
        sort_by: Annotated[
            str, Query(json_schema_extra={"enum": sorted(fields)})
        ] = default,
        descending: bool = descending_by_default,
    ) -> list[Any]:
        return order_by_clauses(
            fields, sort_by, descending=descending, tiebreak=tiebreak
        )

    return dependency


@overload
async def fetch_page(
    session: AsyncSession,
    statement: SelectOfScalar[RowType],
    page: Pagination,
    order_by: Sequence[Any],
) -> tuple[list[RowType], int]:
    """A single-entity select: the page's rows are the entities."""


@overload
async def fetch_page(
    session: AsyncSession,
    statement: Select[*Columns],
    page: Pagination,
    order_by: Sequence[Any],
) -> tuple[list[tuple[*Columns]], int]:
    """A select of several columns: the page's rows are tuples."""


async def fetch_page(
    session: AsyncSession,
    statement: Any,
    page: Pagination,
    order_by: Sequence[Any],
) -> tuple[list[Any], int]:
    """The rows of ``page`` of ``statement`` in ``order_by`` order, and the
    number of rows ``statement`` matches in all (counted without its ORDER
    BY: the order changes nothing to the count). A statement of several
    columns gives one tuple per row."""
    count = (
        await session.exec(
            select(func.count()).select_from(statement.order_by(None).subquery())
        )
    ).one()
    rows = (
        await session.exec(page.apply(statement.order_by(None).order_by(*order_by)))
    ).all()
    return list(rows), count
