"""Model for tracking supplier purchase orders created on behalf of local orders."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Enum as SAEnum
from sqlmodel import JSON, Column, Field, SQLModel

from app.features.base.page import Page


class SupplierOrderStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    ERROR = "error"
    SKIPPED = "skipped"


class SupplierOrder(SQLModel, table=True):
    """Tracks one Ingram Micro (or other supplier) PO per local order."""

    __tablename__ = "supplier_orders"

    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)
    supplier_name: str = Field(
        index=True,
        description="Machine name of the supplier (e.g. 'ingram_micro')",
    )
    local_order_id: UUID = Field(
        foreign_key="orders.id",
        index=True,
        description="Local order that triggered this PO",
    )
    customer_order_number: str = Field(
        index=True,
        description="Reference sent to the supplier (local order UUID, deduplicated by Ingram)",
    )
    supplier_order_number: str | None = Field(
        default=None,
        index=True,
        description="PO number returned by the supplier (e.g. ingramOrderNumber)",
    )
    status: SupplierOrderStatus = Field(
        default=SupplierOrderStatus.PENDING,
        # A plain VARCHAR holding the member's name ('PENDING'), not a
        # PostgreSQL enum type: that is what the migrations created.
        sa_type=SAEnum(SupplierOrderStatus, native_enum=False, length=20),
        index=True,
    )
    supplier_status_label: str | None = Field(
        default=None,
        description="Raw status string from the supplier response",
    )
    lines_snapshot: list[dict[str, Any]] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Lines sent to the supplier",
    )
    supplier_response: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Full supplier response payload",
    )
    error_message: str | None = Field(
        default=None,
        description="English text of the recorded error (fallback, logs)",
    )
    error_code: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Stable code of the recorded error, which the admin translates "
            "(shared catalogue of API errors); None for an error without one"
        ),
    )
    error_details: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Details of the recorded error (the placeholders of its text)",
    )
    attempts: int = Field(default=0)
    estimated_delivery: datetime | None = Field(
        default=None,
        description="Delivery estimate returned by the supplier webhook",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )


class SupplierOrderPublic(SQLModel):
    """Public schema for supplier orders (admin endpoints)."""

    id: UUID
    supplier_name: str
    local_order_id: UUID
    customer_order_number: str
    supplier_order_number: str | None
    status: SupplierOrderStatus
    supplier_status_label: str | None
    error_message: str | None
    error_code: str | None = None
    error_details: dict[str, Any] | None = None
    attempts: int
    estimated_delivery: datetime | None
    created_at: datetime
    updated_at: datetime


class SupplierOrdersPublic(Page[SupplierOrderPublic]):
    """One page of the supplier orders and how many the filters match."""
