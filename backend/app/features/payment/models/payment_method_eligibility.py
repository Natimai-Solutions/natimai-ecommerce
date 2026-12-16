"""Join table: which price groups are allowed to use a payment method."""

import uuid

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class PaymentMethodEligibility(SQLModel, table=True):
    """Restricts a payment method to specific price groups.

    If no rows exist for a method, it is available to all groups (open default).
    When at least one row exists, only the listed groups may use that method.
    """

    __tablename__ = "payment_method_eligibility"
    __table_args__ = (
        # The primary key starts with the method: the group needs its own.
        Index("ix_pme_price_group_id", "price_group_id"),
    )

    payment_method_id: uuid.UUID = Field(
        foreign_key="payment_methods.id",
        ondelete="CASCADE",
        primary_key=True,
    )
    price_group_id: uuid.UUID = Field(
        foreign_key="price_groups.id",
        ondelete="CASCADE",
        primary_key=True,
    )
