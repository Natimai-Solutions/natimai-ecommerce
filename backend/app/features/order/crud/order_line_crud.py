import uuid
from decimal import Decimal

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.features.base.crud import CrudBase
from app.features.order.models.order_line import (
    OrderLine,
    OrderLineCreate,
    OrderLineUpdate,
)


class OrderLineCrud(CrudBase[OrderLine, OrderLineCreate, OrderLineUpdate]):
    """Represents order line crud."""

    async def get_by_order(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
    ) -> list[OrderLine]:
        """Get by order."""
        statement = select(OrderLine).where(
            OrderLine.order_id == order_id,
            col(OrderLine.is_active).is_(True),
        )
        result = await session.exec(statement)
        return list(result.all())

    def by_product_statement(
        self, *, product_id: uuid.UUID
    ) -> SelectOfScalar[OrderLine]:
        """The order lines of a product (not deleted), unordered."""
        return select(OrderLine).where(
            OrderLine.product_id == product_id,
            col(OrderLine.is_active).is_(True),
        )

    async def calculate_order_total(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
    ) -> Decimal:
        """Calculate order total."""
        lines = await self.get_by_order(session, order_id)
        total = sum(
            (
                (line.unit_price * line.quantity) - line.discount_amount
                for line in lines
            ),
            Decimal("0.00"),
        )
        return total


#: The order lines of a product: most recent first, the id settling equal
#: dates.
NEWEST_FIRST = (col(OrderLine.created_at).desc(), col(OrderLine.id))

crud_order_line = OrderLineCrud(
    model=OrderLine,
    schema_create=OrderLineCreate,
    schema_update=OrderLineUpdate,
    order_by=col(OrderLine.created_at).desc(),
)
