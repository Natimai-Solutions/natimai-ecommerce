import uuid

from sqlmodel import col, select
from sqlmodel.sql.expression import SelectOfScalar

from app.features.base.crud import CrudBase
from app.features.order.models.order import Order, OrderCreate, OrderUpdate


class OrderCrud(CrudBase[Order, OrderCreate, OrderUpdate]):
    """Represents order crud."""

    def by_user_statement(self, *, user_id: uuid.UUID) -> SelectOfScalar[Order]:
        """The orders of a user (archived ones left out), unordered."""
        return select(Order).where(
            Order.user_id == user_id,
            col(Order.is_active).is_(True),
        )

    def by_status_statement(
        self, *, order_status_id: uuid.UUID
    ) -> SelectOfScalar[Order]:
        """The orders in a status (archived ones left out), unordered."""
        return select(Order).where(
            Order.order_status_id == order_status_id,
            col(Order.is_active).is_(True),
        )


#: The order lists' order: most recent first, the id settling equal dates.
NEWEST_FIRST = (col(Order.created_at).desc(), col(Order.id))

crud_order = OrderCrud(
    model=Order,
    schema_create=OrderCreate,
    schema_update=OrderUpdate,
    order_by=col(Order.created_at).desc(),
)
