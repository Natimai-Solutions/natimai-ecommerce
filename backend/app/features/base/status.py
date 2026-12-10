"""Status tables: one row per key, created from a catalogue when missing.

Order statuses (by name), payment statuses (by name) and shipping status
definitions (by entity and code) are seeded at every deploy
(:mod:`app.features.initial_data`) and created on the fly where a flow needs
one that is missing (a database never seeded, a status deactivated by an
admin). Both build the row from the same catalogue entry, so a row created on
the fly is the row the seed would have written.

The tables have no unique index on their key: two first creations of the
same status at the same instant can insert it twice.
"""

from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.crud import (
    CreateSchemaType,
    CrudBase,
    ModelType,
    UpdateSchemaType,
)

KeyType = TypeVar("KeyType")


class StatusCrud(
    CrudBase[ModelType, CreateSchemaType, UpdateSchemaType],
    ABC,
    Generic[ModelType, CreateSchemaType, UpdateSchemaType, KeyType],
):
    """The CRUD of a status table: rows found by a natural key."""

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


async def get_or_create_status(
    session: AsyncSession,
    crud: StatusCrud[ModelType, CreateSchemaType, Any, KeyType],
    key: KeyType,
) -> ModelType:
    """The active status with ``key``; when there is none, the catalogue's
    row is created (``created_at`` set, flushed, never committed: the caller
    owns the transaction)."""
    existing = await crud.find_by_key(session, key)
    if existing is not None:
        return existing
    return await crud.create_draft(
        session=session, data=crud.catalogue_entry(key), user=None
    )


__all__ = ["StatusCrud", "get_or_create_status"]
