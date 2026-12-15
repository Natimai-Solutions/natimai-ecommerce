import uuid

from sqlalchemy import Index, text
from sqlmodel import Field, SQLModel

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate

#: One active order status per name (:mod:`app.features.base.status`); a
#: status an admin deactivated keeps its name beside the active one.
ORDER_STATUS_KEY_INDEX = "ux_order_statuses_name_active"


class OrderStatusBase(Base):
    """Represents order status base."""

    name: str = Field(
        description="Nom du statut (ex: 'En attente', 'Expédiée')",
        max_length=100,
    )


class OrderStatusCreate(OrderStatusBase, BaseCreate):
    """Represents order status create."""

    pass


class OrderStatusUpdate(BaseUpdate):
    """Represents order status update."""

    name: str | None = None


class OrderStatus(OrderStatusBase, table=True):
    """Represents order status."""

    __tablename__ = "order_statuses"
    __table_args__ = (
        Index(
            ORDER_STATUS_KEY_INDEX,
            "name",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)


class OrderStatusPublic(OrderStatusBase, BasePublic):
    """Represents order status public."""

    id: uuid.UUID


class OrderStatusesPublic(SQLModel):
    """Represents order statuses public."""

    data: list[OrderStatusPublic] = Field(default_factory=list)
    count: int = Field(default=0, description="Nombre total de statuts")
