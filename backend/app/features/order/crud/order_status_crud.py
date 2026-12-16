from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.status import StatusCrud
from app.features.order.models.order_status import (
    ORDER_STATUS_KEY_INDEX,
    OrderStatus,
    OrderStatusCreate,
    OrderStatusUpdate,
)


class OrderStatusCrud(
    StatusCrud[OrderStatus, OrderStatusCreate, OrderStatusUpdate, str]
):
    """Represents order status crud."""

    key_index = ORDER_STATUS_KEY_INDEX

    async def get_by_name(self, session: AsyncSession, name: str) -> OrderStatus | None:
        """Get by name."""
        statement = select(OrderStatus).where(
            OrderStatus.name == name,
            col(OrderStatus.is_active).is_(True),
        )
        result = await session.exec(statement)
        return result.first()

    async def find_by_key(self, session: AsyncSession, key: str) -> OrderStatus | None:
        """The active status named ``key``."""
        return await self.get_by_name(session, name=key)

    def catalogue_entry(self, key: str) -> OrderStatusCreate:
        """An order status is its name alone: the row seeded from
        ``ALL_ORDER_STATUSES`` (app.features.order.services.status) is
        ``OrderStatusCreate(name=...)`` too."""
        return OrderStatusCreate(name=key)


crud_order_status = OrderStatusCrud(
    model=OrderStatus,
    schema_create=OrderStatusCreate,
    schema_update=OrderStatusUpdate,
    order_by=col(OrderStatus.created_at).desc(),
)
