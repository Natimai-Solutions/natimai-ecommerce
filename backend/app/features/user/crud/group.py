from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.features.base.crud import CrudBase, track_crud_operation
from app.features.user.models.group import Group, GroupCreate, GroupUpdate
from app.features.user.models.user import User


class GroupCrud(CrudBase[Group, GroupCreate, GroupUpdate]):
    """CRUD operations for Group model"""

    @track_crud_operation
    async def get_by_name(
        self,
        session: AsyncSession,
        *,
        name: str,
    ) -> Group | None:
        """
        Get a group by its unique name.

        Args:
            session: Database session
            name: Group name

        Returns:
            Group if found, None otherwise
        """
        statement = select(Group).where(
            Group.name == name,
            col(Group.is_active).is_(True),
        )
        result = await session.exec(statement)
        return result.first()

    def by_type_statement(self, *, group_type: str) -> SelectOfScalar[Group]:
        """The active groups of a type ('security', 'pricing', 'discount',
        'general')."""
        return select(Group).where(
            Group.group_type == group_type,
            col(Group.is_active).is_(True),
        )

    def pricing_statement(self) -> SelectOfScalar[Group]:
        """The active pricing/discount groups (a discount percentage set)."""
        return select(Group).where(
            col(Group.discount_percentage).is_not(None),
            col(Group.is_active).is_(True),
        )

    @track_crud_operation
    async def before_create(
        self,
        session: AsyncSession,
        *,
        data: GroupCreate,
        user: User | None,
    ) -> None:
        """
        Validation before creating a group.

        Args:
            session: Database session
            data: Group creation data
            user: User creating the group

        Raises:
            ValueError: If group name already exists
        """
        existing = await self.get_by_name(session, name=data.name)
        if existing:
            raise ValueError(f"Group with name '{data.name}' already exists")


# Singleton instance
crud_group = GroupCrud(
    model=Group,
    schema_create=GroupCreate,
    schema_update=GroupUpdate,
    order_by=col(Group.priority).desc(),
)
