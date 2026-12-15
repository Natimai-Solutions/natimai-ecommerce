"""Status tables: one active row per key, created from a catalogue when
missing.

Order statuses (by name), payment statuses (by name) and shipping status
definitions (by entity and code) are seeded at every deploy
(:mod:`app.features.initial_data`) and created on the fly where a flow needs
one that is missing (a database never seeded, a status deactivated by an
admin). Both build the row from the same catalogue entry, so a row created on
the fly is the row the seed would have written.

Each table has a partial unique index on its key over the active rows (the
rows its lookup reads): a deactivated status stays beside the active one
created again, but two active rows never share a key. Two first creations of
the same status at the same instant both insert it; the index makes the
second wait for the first transaction and, once it has committed, refuse the
row: :func:`get_or_create_status` then returns the row the first one
created.
"""

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar

from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.base.crud import (
    CreateSchemaType,
    CrudBase,
    ModelType,
    UpdateSchemaType,
)

KeyType = TypeVar("KeyType")


def _violated_constraint(exc: IntegrityError) -> str | None:
    """The name of the constraint or unique index the database refused the
    write on (None when the driver does not say)."""
    diag = getattr(exc.orig, "diag", None)
    name = getattr(diag, "constraint_name", None)
    return name if isinstance(name, str) else None


class StatusCrud(
    CrudBase[ModelType, CreateSchemaType, UpdateSchemaType],
    ABC,
    Generic[ModelType, CreateSchemaType, UpdateSchemaType, KeyType],
):
    """The CRUD of a status table: rows found by a natural key."""

    #: The partial unique index on the key of the active rows, as the model
    #: declares it.
    key_index: ClassVar[str]

    @abstractmethod
    async def find_by_key(
        self, session: AsyncSession, key: KeyType
    ) -> ModelType | None:
        """The row with ``key``, through the table's own lookup (and its
        filter on active rows)."""

    @abstractmethod
    def catalogue_entry(self, key: KeyType) -> CreateSchemaType:
        """The row to create for ``key``, as the catalogue (and the seed)
        describes it."""

    def is_key_conflict(self, exc: IntegrityError) -> bool:
        """Whether the database refused a write because another active row
        has the same key (:attr:`key_index`)."""
        return _violated_constraint(exc) == self.key_index


def key_conflict(
    crud: StatusCrud[Any, Any, Any, Any], exc: IntegrityError
) -> AppError | None:
    """The 409 of a write (an admin creating, renaming or reactivating a
    status) refused because another active status has its key; None for any
    other refusal."""
    if not crud.is_key_conflict(exc):
        return None
    return AppError(
        code="status.key.conflict",
        status_code=409,
        message="Another active status already has this name or code: deactivate it first.",
    )


async def get_or_create_status(
    session: AsyncSession,
    crud: StatusCrud[ModelType, CreateSchemaType, Any, KeyType],
    key: KeyType,
) -> ModelType:
    """The active status with ``key``; when there is none, the catalogue's
    row is created (``created_at`` set, flushed, never committed: the caller
    owns the transaction).

    The creation runs in a savepoint: when another transaction created the
    same status meanwhile, the unique index refuses this row once that
    transaction has committed, only the savepoint is rolled back, and the
    row it created is returned (read again: the application's READ COMMITTED
    sees it)."""
    existing = await crud.find_by_key(session, key)
    if existing is not None:
        return existing
    entry = crud.catalogue_entry(key)
    try:
        async with session.begin_nested():
            return await crud.create_draft(session=session, data=entry, user=None)
    except IntegrityError as exc:
        if not crud.is_key_conflict(exc):
            raise
        created = await crud.find_by_key(session, key)
        if created is None:
            raise
        return created


__all__ = ["StatusCrud", "get_or_create_status", "key_conflict"]
