from sqlalchemy.exc import IntegrityError

from app.api.base_router import BaseRouter
from app.api.policy import PUBLIC, Policy
from app.core.errors import AppError
from app.features.base.status import key_conflict
from app.features.order.crud.order_status_crud import (
    OrderStatusCrud,
    crud_order_status,
)
from app.features.order.models.order_status import (
    OrderStatus,
    OrderStatusCreate,
    OrderStatusesPublic,
    OrderStatusPublic,
    OrderStatusUpdate,
)


class OrderStatusRouter(
    BaseRouter[
        OrderStatus,
        OrderStatusCreate,
        OrderStatusUpdate,
        OrderStatusPublic,
        OrderStatusesPublic,
        OrderStatusCrud,
    ]
):
    """Represents order status router."""

    def write_conflict(self, exc: IntegrityError) -> AppError | None:
        """Another active status already has the name (409)."""
        return key_conflict(self.crud, exc)


# Public labels; writes are superuser-only.
router = OrderStatusRouter(
    name="order-status",
    tags=["order-status"],
    crud=crud_order_status,
    schema_public=OrderStatusPublic,
    schema_publics=OrderStatusesPublic,
    schema_create=OrderStatusCreate,
    schema_update=OrderStatusUpdate,
    policy=Policy(read=PUBLIC),
    sortable_fields={"name": OrderStatus.name, "created_at": OrderStatus.created_at},
    auto=True,
)
