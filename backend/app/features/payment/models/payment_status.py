import uuid

from sqlalchemy import Index, text
from sqlmodel import Field, SQLModel

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate

#: One active payment status per name (:mod:`app.features.base.status`):
#: active as the lookup reads it, ``is_active`` and ``is_admin_active``.
PAYMENT_STATUS_KEY_INDEX = "ux_payment_status_name_active"


class PaymentStatusBase(Base):
    """Represents payment status base."""

    name: str = Field(
        description="Name of the payment status (e.g., 'Pending', 'Completed', 'Failed')"
    )
    description: str | None = Field(
        default=None, description="Description of the payment status"
    )


class PaymentStatusCreate(PaymentStatusBase, BaseCreate):
    """Represents payment status create."""

    pass


class PaymentStatusUpdate(BaseUpdate):
    """Represents payment status update."""

    name: str | None = None
    description: str | None = None


class PaymentStatus(PaymentStatusBase, table=True):
    """Represents payment status."""

    __tablename__ = "payment_status"
    __table_args__ = (
        Index(
            PAYMENT_STATUS_KEY_INDEX,
            "name",
            unique=True,
            postgresql_where=text("is_active AND is_admin_active"),
        ),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class PaymentStatusPublic(PaymentStatusBase, BasePublic):
    """Represents payment status public."""

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class PaymentStatusesPublic(SQLModel):
    """Represents payment statuses public."""

    data: list[PaymentStatusPublic] = Field(
        default_factory=list, description="List of payment statuses"
    )
    count: int = Field(default=0, description="Total number of payment statuses")
