import uuid

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.core.datetimes import utcnow
from app.features.base.crud import CrudBase
from app.features.user.models.address import Address, AddressCreate, AddressUpdate


class AddressCrud(CrudBase[Address, AddressCreate, AddressUpdate]):
    """Represents address crud."""

    def by_user_statement(self, *, user_id: uuid.UUID) -> SelectOfScalar[Address]:
        """The addresses of a user (not deleted), unordered."""
        return select(self.model).where(
            self.model.user_id == user_id,
            col(self.model.is_admin_active).is_(True),
            col(self.model.is_active).is_(True),
        )

    async def get_by_user_and_type(
        self, session: AsyncSession, *, user_id: uuid.UUID, address_type: str
    ) -> list[Address]:
        """Get by user and type."""
        statement = select(self.model).where(
            self.model.user_id == user_id,
            self.model.type == address_type,
            col(self.model.is_admin_active).is_(True),
            col(self.model.is_active).is_(True),
        )
        exec_result = await session.exec(statement)
        return list(exec_result.all())

    async def create_for_user(
        self,
        session: AsyncSession,
        *,
        data: AddressCreate,
        user_id: uuid.UUID,
        current_user: uuid.UUID | None = None,
    ) -> Address:
        """Create an address for a specific user."""
        obj_data = data.model_dump()
        obj_data["user_id"] = (
            user_id  # Override user_id to ensure it matches the URL parameter
        )
        if current_user:
            obj_data["created_by_id"] = current_user
        # The address book is listed oldest first.
        obj_data["created_at"] = utcnow()
        record = self.model(**obj_data)
        session.add(record)
        await session.commit()
        await session.refresh(record)
        return record

    def admin_list_statement(
        self, *, validated: bool | None = None
    ) -> SelectOfScalar[Address]:
        """The addresses of every user the admin list shows (not deleted);
        ``validated`` filters on the admin-validation flag when provided."""
        statement = select(self.model).where(
            col(self.model.is_admin_active).is_(True),
            col(self.model.is_active).is_(True),
        )
        if validated is not None:
            statement = statement.where(col(self.model.is_validated).is_(validated))
        return statement

    async def validate_address(
        self,
        session: AsyncSession,
        *,
        address: Address,
    ) -> Address:
        """Mark an address as admin-validated."""
        address.is_validated = True
        session.add(address)
        await session.commit()
        await session.refresh(address)
        return address


#: A customer's address book: oldest first, the id settling equal dates.
OLDEST_FIRST = (col(Address.created_at), col(Address.id))

crud_address = AddressCrud(
    model=Address,
    schema_create=AddressCreate,
    schema_update=AddressUpdate,
    order_by=Address.created_at,
)
