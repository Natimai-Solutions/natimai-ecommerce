import uuid
from decimal import Decimal

from pydantic import SerializerFunctionWrapHandler, model_serializer
from sqlmodel import JSON, Column, Field

from app.core.field_visibility import redact
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page


class OrderLineBase(Base):
    """Represents order line base."""

    order_id: uuid.UUID = Field(
        foreign_key="orders.id",
        index=True,
        description="ID of the order",
    )
    product_id: uuid.UUID = Field(
        foreign_key="products.id",
        index=True,
        description="ID of the product",
    )
    quantity: int = Field(
        ge=1,
        description="Quantity of the product",
    )
    unit_price: Decimal = Field(
        ge=0,
        max_digits=10,
        decimal_places=2,
        description="Unit price at the time of the order",
    )
    discount_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=10,
        decimal_places=2,
        description="Amount of the discount applied",
    )
    notes: str | None = Field(
        default=None,
        max_length=500,
        description="Notes on this order line",
    )
    tax_rate_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="tax_rates.id",
        index=True,
        description="Snapshot of the tax rate applied to the line",
    )
    import_service_level: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Service level of the import route the unit price is computed on "
            "(rapide / economique…). Null = the default import route."
        ),
    )
    cost_amount_snapshot: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Snapshot of the product cost at the time of the order",
    )
    cost_currency_snapshot: str | None = Field(
        default=None,
        max_length=8,
        description="Currency of the supplier cost at the time of the order",
    )
    fx_rate_used: Decimal | None = Field(
        default=None,
        decimal_places=6,
        max_digits=16,
        description="FX rate used for the conversion to XPF. Null if already in XPF.",
    )
    customs_rate_pct_snapshot: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=8,
        decimal_places=2,
        description="Snapshot of the customs rate applied",
    )
    margin_rate_pct_snapshot: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=8,
        decimal_places=2,
        description="Snapshot of the margin rate applied",
    )
    price_group_id_snapshot: uuid.UUID | None = Field(
        default=None,
        description="Snapshot of the ID of the price group applied",
    )
    unit_cost_snapshot: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=14,
        decimal_places=2,
        description=(
            "Unit cost price excluding tax at the time of the order, in the "
            "reference currency (converted cost, insurance and customs on "
            "import). Basis of the margin of the line; None = unknown cost."
        ),
    )
    serial_numbers: list[str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Serial numbers of the units handed over to the customer",
    )


class OrderLineCreate(OrderLineBase, BaseCreate):
    """Represents order line create."""

    pass


class OrderLineUpdate(BaseUpdate):
    """Represents order line update."""

    order_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    quantity: int | None = None
    unit_price: Decimal | None = None
    discount_amount: Decimal | None = None
    notes: str | None = None
    tax_rate_id: uuid.UUID | None = None


class OrderLine(OrderLineBase, table=True):
    """Represents order line."""

    __tablename__ = "order_lines"
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the order line",
    )


#: Cost figures of a line: only a superuser's request receives them.
ORDER_LINE_INTERNAL_FIELDS: frozenset[str] = frozenset(
    {
        "cost_amount_snapshot",
        "cost_currency_snapshot",
        "fx_rate_used",
        "customs_rate_pct_snapshot",
        "margin_rate_pct_snapshot",
        "price_group_id_snapshot",
        "unit_cost_snapshot",
    }
)


class OrderLinePublic(OrderLineBase, BasePublic):
    """Represents order line public (cost figures for superusers only)."""

    id: uuid.UUID

    # Deliberately unannotated: an annotated return type would replace the
    # model's properties in the OpenAPI schema (and the generated TS types).
    @model_serializer(mode="wrap")
    def _hide_internal_fields(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]  # noqa: ANN202
        return redact(handler(self), ORDER_LINE_INTERNAL_FIELDS)


class OrderLinesPublic(Page[OrderLinePublic]):
    """Represents order lines public."""
