from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.status import StatusCrud
from app.features.payment.models.payment_status import (
    PAYMENT_STATUS_KEY_INDEX,
    PaymentStatus,
    PaymentStatusCreate,
    PaymentStatusUpdate,
)
from app.features.payment.statuses import PAYMENT_STATUS_CATALOGUE


class PaymentStatusCrud(
    StatusCrud[PaymentStatus, PaymentStatusCreate, PaymentStatusUpdate, str]
):
    """Represents payment status crud."""

    key_index = PAYMENT_STATUS_KEY_INDEX

    async def get_by_name(
        self,
        session: AsyncSession,
        *,
        name: str,
    ) -> PaymentStatus | None:
        """Get payment status by name."""
        statement = select(self.model).where(
            self.model.name == name,
            col(self.model.is_admin_active).is_(True),
            col(self.model.is_active).is_(True),
        )
        exec_result = await session.exec(statement)
        return exec_result.first()

    async def find_by_key(
        self, session: AsyncSession, key: str
    ) -> PaymentStatus | None:
        """The active status named ``key``."""
        return await self.get_by_name(session, name=key)

    def catalogue_entry(self, key: str) -> PaymentStatusCreate:
        """The status named ``key``, with its catalogue description."""
        try:
            description = PAYMENT_STATUS_CATALOGUE[key]
        except KeyError:
            raise ValueError(f"unknown payment status '{key}'") from None
        return PaymentStatusCreate(name=key, description=description)


crud_payment_status = PaymentStatusCrud(
    model=PaymentStatus,
    schema_create=PaymentStatusCreate,
    schema_update=PaymentStatusUpdate,
    order_by=col(PaymentStatus.created_at),
)
