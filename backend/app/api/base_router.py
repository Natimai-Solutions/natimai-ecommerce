import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Annotated, Any, Generic, TypeVar, cast

from fastapi import APIRouter, Depends, Query
from pydantic import WithJsonSchema
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, col, select

from app.api.deps import CurrentUser, SessionDep, get_current_user_optional
from app.api.pagination import Pagination, order_by_clauses, pagination
from app.api.policy import Action, Policy
from app.core.errors import AppError
from app.features.base.crud import CrudBase, RecordNotFoundError
from app.features.base.models import Message
from app.features.base.page import Page
from app.features.user.models.user import User

ModelType = TypeVar("ModelType", bound=SQLModel)
CreateSchemaType = TypeVar("CreateSchemaType", bound=SQLModel)
UpdateSchemaType = TypeVar("UpdateSchemaType", bound=SQLModel)
PublicSchemaType = TypeVar("PublicSchemaType", bound=SQLModel)
PublicsSchemaType = TypeVar("PublicsSchemaType", bound=Page[Any])
CrudType = TypeVar("CrudType", bound=CrudBase[Any, Any, Any])


@dataclass(frozen=True, slots=True)
class ListQuery:
    """What the generated list is asked for. The sort is checked against the
    router's ``sortable_fields`` once the caller is let in
    (:meth:`BaseRouter.read_list`): a closed list never tells an anonymous
    caller which columns it sorts on."""

    page: Pagination
    sort_by: str | None = None
    descending: bool = False
    include_archived: bool = False


@dataclass
class Routes:
    """Represents routes."""

    path: str
    endpoint: Any
    methods: list[str]
    tags: list[str]
    response_model: Any = None  # Optional response model for the route


class BaseRouter(
    Generic[
        ModelType,
        CreateSchemaType,
        UpdateSchemaType,
        PublicSchemaType,
        PublicsSchemaType,
        CrudType,
    ],
    APIRouter,
):
    """Represents base router."""

    def __init__(
        self,
        name: str,
        crud: CrudType,
        schema_public: type[PublicSchemaType] | None = None,
        schema_publics: type[PublicsSchemaType] | None = None,
        schema_create: type[CreateSchemaType] | None = None,
        schema_update: type[UpdateSchemaType] | None = None,
        policy: Policy | None = None,
        sortable_fields: Mapping[str, Any] | None = None,
        tags: list[str] | None = None,
        routes_before: list[Routes] | None = None,
        routes_after: list[Routes] | None = None,
        auto: bool = False,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Initialize the base router instance."""
        self.resource_name = name.lower().replace(" ", "_")
        self.name = "".join(
            [
                c.upper() if (i == 0 or name[i - 1] == "_" or name[i - 1] == " ") else c
                for i, c in enumerate(name)
            ]
        )
        self.crud = crud

        #: Who may call each generated route (superusers only by default).
        self.policy = policy or Policy()
        #: The columns the generated list sorts on (``sort_by``), by name.
        self.sortable_fields: Mapping[str, Any] = dict(sortable_fields or {})

        self.schema_create = schema_create
        self.schema_update = schema_update
        self.schema_public = schema_public
        self.schema_publics = schema_publics

        if not kwargs.get("prefix"):
            path = name.lower()
            path = path.replace(" ", "_")
            kwargs["prefix"] = f"/{path}"

        self.route_tags = tags or [self.name]

        kwargs["tags"] = self.route_tags

        super().__init__(*args, **kwargs)

        # Stocker les routes personnalisées
        self.routes_before = routes_before or []
        self.routes_after = routes_after or []

        if auto:
            self.generate_endpoints()

    async def check_write(
        self, session: SessionDep, data: Any, id: uuid.UUID | None = None
    ) -> None:
        """Refuse a generated create (``id`` None) or update: business rules
        a subclass enforces on the payload. Accepts everything by default."""
        return None

    def write_conflict(self, exc: IntegrityError) -> AppError | None:
        """The answer (409) to a generated create or update the database
        refused on a constraint (``exc``); None, the default, lets the error
        through (500)."""
        return None

    @asynccontextmanager
    async def _answering_conflicts(self, session: SessionDep) -> AsyncIterator[None]:
        """Raise the :meth:`write_conflict` of a write the database refuses,
        the transaction rolled back."""
        try:
            yield
        except IntegrityError as exc:
            conflict = self.write_conflict(exc)
            if conflict is None:
                raise
            await session.rollback()
            raise conflict from exc

    def caller(self, action: Action) -> Callable[..., Awaitable[User | None]]:
        """The dependency giving the caller of ``action`` on this resource
        (None: anonymous) once the router's :class:`~app.api.policy.Policy`
        lets them in, refusing them otherwise (403).

        A route takes it as its user (``current_user: User | None =
        Depends(self.caller("read"))``), or in its ``dependencies`` when it
        does not need the user. FastAPI solves it before it validates the
        request's parameters and body: a refused caller gets the refusal, not
        a 422 for what they sent (only a body that is not JSON at all is
        refused first)."""

        async def caller(
            session: SessionDep,
            current_user: User | None = Depends(get_current_user_optional),
        ) -> User | None:
            await self.policy.check(
                action,
                current_user,
                session=session,
                crud=self.crud,
                resource=self.resource_name,
            )
            return current_user

        return caller

    def list_order(self, sort_by: str | None, *, descending: bool = False) -> list[Any]:
        """The ORDER BY of the list: ``sort_by``, one of
        :attr:`sortable_fields` (anything else is refused, 400), else the
        CRUD's own order; the id last, so a page never shifts on ties."""
        tiebreak = col(self.crud.model.id)
        if sort_by is not None:
            return order_by_clauses(
                self.sortable_fields,
                sort_by,
                descending=descending,
                tiebreak=tiebreak,
            )
        default = self.crud.order_by
        if default is None:
            return [tiebreak]
        if isinstance(default, tuple | list):
            return [*default, tiebreak]
        return [default, tiebreak]

    def list_query(self) -> Callable[..., ListQuery]:
        """The query parameters of the generated list, as a dependency:
        ``skip`` / ``limit``, ``sort_by`` (one of :attr:`sortable_fields`,
        published in the schema) / ``descending``, ``order_by`` (the former
        name of ``sort_by``) and ``include_archived``."""
        sort_schema: dict[str, Any] = {"type": "string"}
        if self.sortable_fields:
            sort_schema["enum"] = sorted(self.sortable_fields)

        def dependency(
            page: Annotated[Pagination, Depends(pagination(default=100, maximum=500))],
            sort_by: Annotated[
                str | None,
                Query(description="Column to sort on."),
                WithJsonSchema(sort_schema),
            ] = None,
            descending: bool = False,
            order_by: Annotated[
                str | None,
                Query(deprecated=True, description="Former name of sort_by."),
                WithJsonSchema(sort_schema),
            ] = None,
            include_archived: bool = False,
        ) -> ListQuery:
            return ListQuery(
                page=page,
                sort_by=sort_by if sort_by is not None else order_by,
                descending=descending,
                include_archived=include_archived,
            )

        return dependency

    async def read_list(
        self, session: SessionDep, query: ListQuery, current_user: CurrentUser | None
    ) -> dict[str, Any]:
        """The page the generated list answers, ``{data, count}``: the rows
        of the caller's scope, in the order asked for (checked here, once the
        caller is let in), archived rows only for whom the policy allows."""
        return await self.crud.read_multi(
            session,
            skip=query.page.skip,
            limit=query.page.limit,
            filter=self.policy.row_filter(current_user),
            order_by=self.list_order(query.sort_by, descending=query.descending),
            include_archived=query.include_archived
            and self.policy.may_include_archived(current_user),
            user=current_user,
        )

    async def _in_scope(
        self, session: SessionDep, id: uuid.UUID, current_user: CurrentUser | None
    ) -> bool:
        """Whether row ``id`` is one the caller may read (the policy's
        ``scope``; every row when it has none, or for a superuser)."""
        row_filter = self.policy.row_filter(current_user)
        if row_filter is None:
            return True
        model = self.crud.model
        found = await session.exec(
            select(col(model.id)).where(col(model.id) == id, row_filter)
        )
        return found.first() is not None

    def generate_read_multi_endpoint(self) -> Callable[..., Any]:
        """Generate read multi endpoint."""

        async def read_multi(
            session: SessionDep,
            query: Annotated[ListQuery, Depends(self.list_query())],
            filter: str | None = None,
            current_user: User | None = Depends(self.caller("read")),
        ) -> Any:
            """One page of the rows the caller may read, and how many there
            are in all."""
            if filter is not None:
                raise AppError(
                    code="resource.filter.unsupported",
                    status_code=400,
                    message="This filter is not supported here.",
                    details={"resource": self.resource_name, "filter": filter},
                )
            return await self.read_list(session, query, current_user)

        read_multi.__name__ = f"get_multiple_{self.name}s"
        return read_multi

    def generate_read_endpoint(self) -> Callable[..., Any]:
        """Generate read endpoint."""

        async def read(
            session: SessionDep,
            id: uuid.UUID,  # Fixed: use UUID instead of int
            current_user: User | None = Depends(self.caller("read")),
        ) -> PublicSchemaType:
            """Execute read."""
            try:
                record = await self.crud.read(session, id=id, user=current_user)
            except RecordNotFoundError:
                record = None
            if record is None or not await self._in_scope(session, id, current_user):
                raise AppError(
                    code="resource.not_found",
                    status_code=404,
                    message="Item not found.",
                    details={"resource": self.resource_name, "id": str(id)},
                )
            return cast(PublicSchemaType, record)

        read.__name__ = f"get_one_{self.name}"
        return read

    def generate_create_endpoint(self) -> Callable[..., Any]:
        """Generate create endpoint."""

        async def create(
            session: SessionDep,
            data: CreateSchemaType,
            current_user: User | None = Depends(self.caller("create")),
        ) -> PublicSchemaType:
            """Execute create."""
            await self.check_write(session, data)
            async with self._answering_conflicts(session):
                created = await self.crud.create(session, data=data, user=current_user)
            return cast(PublicSchemaType, created)

        create.__name__ = f"create_{self.name}"
        if self.schema_create is not None:
            create.__annotations__["data"] = self.schema_create
        return create

    def generate_update_endpoint(self) -> Callable[..., Any]:
        """Generate update endpoint."""

        async def update(
            session: SessionDep,
            id: uuid.UUID,  # Fixed: use UUID
            data: UpdateSchemaType,
            current_user: User | None = Depends(self.caller("update")),
        ) -> PublicSchemaType:
            """Execute update."""
            await self.check_write(session, data, id)
            async with self._answering_conflicts(session):
                updated = await self.crud.update(
                    session, id=id, data=data, user=current_user
                )
            return cast(PublicSchemaType, updated)

        update.__name__ = f"update_{self.name}"
        if self.schema_update is not None:
            update.__annotations__["data"] = self.schema_update
        return update

    def generate_delete_endpoint(self) -> Callable[..., Any]:
        """Generate delete endpoint."""

        async def delete(
            session: SessionDep,
            id: uuid.UUID,  # Fixed: use UUID
            current_user: User | None = Depends(self.caller("delete")),
        ) -> Message:
            """Execute delete."""
            await self.crud.delete(session, id=id, user=current_user)
            return Message(message="Deleted successfully")

        delete.__name__ = f"delete_{self.name}"
        return delete

    def generate_endpoints(
        self,
        routes: list[Routes] | None = None,
    ) -> APIRouter:
        """Generate endpoints."""
        default_routes = [
            Routes(
                path="/",
                endpoint=self.generate_read_multi_endpoint(),
                methods=["GET"],
                tags=self.route_tags,
                response_model=self.schema_publics,
            ),
            Routes(
                path="/{id}",
                endpoint=self.generate_read_endpoint(),
                methods=["GET"],
                tags=self.route_tags,
                response_model=self.schema_public,
            ),
            Routes(
                path="/",
                endpoint=self.generate_create_endpoint(),
                methods=["POST"],
                tags=self.route_tags,
                response_model=self.schema_public,
            ),
            Routes(
                path="/{id}",
                endpoint=self.generate_update_endpoint(),
                methods=["PUT"],
                tags=self.route_tags,
                response_model=self.schema_public,
            ),
            Routes(
                path="/{id}",
                endpoint=self.generate_delete_endpoint(),
                methods=["DELETE"],
                tags=self.route_tags,
                response_model=Message,
            ),
        ]

        if routes is None or len(routes) == 0:
            routes = default_routes

        if self.routes_before is not None and len(self.routes_before) > 0:
            routes = self.routes_before + routes

        if self.routes_after is not None and len(self.routes_after) > 0:
            routes.extend(self.routes_after)

        for route in routes:
            self.add_api_route(**asdict(route))

        return self
