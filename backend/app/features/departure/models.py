"""Grouped departures (« départs groupés », the « vague » of the pre-order spec).

One object carries everything the admin needs for a consolidated shipment:
the order cutoff shown on the storefront, the estimated delivery date, the
orders attached to it and its logistics status. Orders are attached at
checkout to the open, published departure with the nearest cutoff; an admin
can move them by hand. With no open departure the shop behaves as before.
"""

# mypy: disable-error-code="assignment,misc,override"

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import field_validator
from sqlalchemy import JSON, Column, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.core.config import reference_currency
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page

# Lifecycle, in order. ``open`` is the only status that accepts new orders.
DEPARTURE_STATUSES: tuple[str, ...] = (
    "draft",
    "open",
    "closed",
    "ordered",
    "in_transit",
    "at_customs",
    "received",
    "distributed",
)


#: The steps a departure may go to from each one, by the « next step » button,
#: the edit form or a purchase order. Taking orders → closed is the assisted
#: close (``POST /{id}/close``) and nothing else: jumping over it skipped the
#: thresholds, the shortages and the next departure of a recurring one. Then
#: one step at a time, customs being the only one a shipment may not have;
#: one step back undoes a mistake (a closed departure may take orders again).
DEPARTURE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open",),
    "open": ("draft",),
    "closed": ("open", "ordered"),
    "ordered": ("closed", "in_transit"),
    "in_transit": ("ordered", "at_customs", "received"),
    "at_customs": ("in_transit", "received"),
    "received": ("in_transit", "at_customs", "distributed"),
    "distributed": ("received",),
}


def _tz_datetime(*, index: bool = False, nullable: bool = True) -> Column:  # type: ignore[type-arg]
    return Column(DateTime(timezone=True), index=index, nullable=nullable)


def check_status(value: str | None) -> str | None:
    """Reject a status outside the lifecycle (shared by the write schemas)."""
    if value is not None and value not in DEPARTURE_STATUSES:
        raise ValueError(
            f"statut inconnu '{value}', attendu : {', '.join(DEPARTURE_STATUSES)}"
        )
    return value


class GroupedDepartureBase(Base):
    """Fields shared by the table and its schemas."""

    name: str = Field(max_length=200, description="E.g. “October departure”")
    order_cutoff_at: datetime = Field(
        sa_column=_tz_datetime(index=True, nullable=False),
        description="Order deadline — the date shown on the storefront",
    )
    estimated_delivery_at: datetime | None = Field(
        default=None,
        sa_column=_tz_datetime(),
        description="Estimated date of handover to the customer",
    )
    departure_at: datetime | None = Field(
        default=None,
        sa_column=_tz_datetime(),
        description=(
            "Physical departure of the grouped shipment, if different from the closing"
        ),
    )
    status: str = Field(
        default="open",
        max_length=30,
        index=True,
        description="draft | open | closed | ordered | in_transit | at_customs | received | distributed",
    )
    is_published: bool = Field(
        default=False,
        index=True,
        description="Visible on the storefront (banner, product page, checkout)",
    )
    min_amount: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Amount threshold below which the departure is postponed",
    )
    min_units: int | None = Field(
        default=None,
        ge=0,
        description="Unit threshold below which the departure is postponed",
    )
    recurrence_days: int | None = Field(
        default=None,
        ge=1,
        description="At closing, creates the next departure N days later",
    )
    # The import mode the departure carries (rapide = air, economique = sea…):
    # an order paid on a mode goes to the next departure of that mode. Null =
    # any mode (a shop with one departure at a time). Functional audit D1.
    service_level: str | None = Field(
        default=None,
        max_length=50,
        index=True,
        description="Import mode of the departure (null = all modes)",
    )
    notes: str | None = Field(default=None, max_length=2000)
    # Real purchase orders placed for this departure (one per supplier):
    # [{supplier_name, order_number, ordered_at, total_amount, currency}].
    supplier_orders: list[dict[str, Any]] | None = Field(
        default=None, sa_column=Column(JSON), description="Purchase orders placed"
    )
    consolidation_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="shipping_route_tracking_consolidations.id",
        index=True,
        description="Logistics consolidation carrying the transport of this departure",
    )
    # Real costs of the shipment, typed by the admin (XPF) for the margin
    # dashboard: what the freight, customs and other fees actually cost.
    freight_cost: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Actual freight",
    )
    customs_cost: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Actual customs",
    )
    other_costs: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Other actual costs (insurance, freight forwarder…)",
    )

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        return check_status(value) or value


class GroupedDeparture(GroupedDepartureBase, table=True):
    """Represents a grouped departure."""

    __tablename__ = "grouped_departures"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    # The following departure of a recurring one, once created: in advance
    # when this one waits below its threshold past its cut-off (the new
    # orders go there meanwhile), else at its close. Created once.
    next_departure_id: uuid.UUID | None = Field(
        default=None, foreign_key="grouped_departures.id", index=True
    )


class GroupedDepartureCreate(GroupedDepartureBase, BaseCreate):
    """Represents grouped departure create."""

    pass


class GroupedDepartureUpdate(BaseUpdate):
    """Represents grouped departure update (partial)."""

    name: str | None = None
    order_cutoff_at: datetime | None = None
    estimated_delivery_at: datetime | None = None
    departure_at: datetime | None = None
    status: str | None = None
    is_published: bool | None = None
    min_amount: Decimal | None = None
    min_units: int | None = None
    recurrence_days: int | None = None
    service_level: str | None = None
    notes: str | None = None
    consolidation_id: uuid.UUID | None = None
    supplier_orders: list[dict[str, Any]] | None = None
    freight_cost: Decimal | None = None
    customs_cost: Decimal | None = None
    other_costs: Decimal | None = None

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str | None) -> str | None:
        return check_status(value)


class GroupedDeparturePublic(GroupedDepartureBase, BasePublic):
    """Admin view: every field plus the audit columns."""

    id: uuid.UUID
    orders_count: int = 0
    orders_total: Decimal = Decimal("0")
    # Steps this departure may be moved to (the close excepted, which has its
    # own endpoint): what the edit form offers.
    next_statuses: list[str] = Field(default_factory=list)
    # Orders moved by the status change of this update (PATCH only).
    orders_updated: int = 0


class GroupedDeparturesPublic(Page[GroupedDeparturePublic]):
    """Represents grouped departures public."""


class GroupedDepartureSummary(SQLModel):
    """Storefront view (no auth): what a customer needs to know, nothing more."""

    id: uuid.UUID
    name: str
    order_cutoff_at: datetime
    estimated_delivery_at: datetime | None = None
    departure_at: datetime | None = None
    status: str
    service_level: str | None = None


class SupplierOrderEntry(SQLModel):
    """A real purchase order recorded on a departure (typed by the admin)."""

    supplier_name: str = Field(max_length=100)
    order_number: str = Field(max_length=100)
    ordered_at: datetime
    total_amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    currency: str = Field(default_factory=reference_currency, max_length=8)
    notes: str | None = Field(default=None, max_length=500)


# --- Social / e-mail reminders before the cutoff --------------------------

REMINDER_CHANNELS: tuple[str, ...] = ("webhook",)
REMINDER_ANCHORS: tuple[str, ...] = ("cutoff", "departure")
REMINDER_STATUSES: tuple[str, ...] = ("scheduled", "sent", "failed", "cancelled")

#: Variables usable in a reminder template.
REMINDER_TEMPLATE_VARIABLES: tuple[str, ...] = (
    "name",
    "cutoff_date",
    "days_left",
    "delivery_date",
    "shop_url",
)

#: Default reminders created with each departure (days before the cutoff).
DEFAULT_REMINDERS: tuple[tuple[int, str], ...] = (
    (
        7,
        "📦 Départ groupé « {name} » : commandez avant le {cutoff_date}, "
        "plus que {days_left} jours ! Livraison estimée le {delivery_date}. {shop_url}",
    ),
    (
        2,
        "⏰ Plus que {days_left} jours pour rejoindre le départ groupé « {name} » "
        "(clôture le {cutoff_date}). {shop_url}",
    ),
    (
        0,
        "🚨 Dernier jour ! Le départ groupé « {name} » se clôture aujourd'hui. "
        "{shop_url}",
    ),
)


class DepartureReminderBase(Base):
    """A social-media / newsletter reminder scheduled before a departure."""

    grouped_departure_id: uuid.UUID = Field(
        foreign_key="grouped_departures.id", index=True
    )
    offset_days: int = Field(
        ge=0, description="Days before the anchor date (0 = the day itself)"
    )
    anchor: str = Field(
        default="cutoff", max_length=20, description="cutoff | departure"
    )
    channel: str = Field(default="webhook", max_length=20)
    message_template: str = Field(
        max_length=2000, description="Text with {name}, {cutoff_date}, {days_left}…"
    )
    image_url: str | None = Field(default=None, max_length=500)
    status: str = Field(default="scheduled", max_length=20, index=True)
    scheduled_at: datetime = Field(
        sa_column=_tz_datetime(index=True, nullable=False),
        description="When it fires (anchor − offset, 09:00 local)",
    )
    sent_at: datetime | None = Field(default=None, sa_column=_tz_datetime())
    error: str | None = Field(
        default=None,
        max_length=500,
        description="Why it did not go: English diagnostic (status, exception)",
    )
    error_code: str | None = Field(
        default=None,
        max_length=100,
        description="Code of the API error catalogue, when the cause is a known one",
    )

    @field_validator("anchor")
    @classmethod
    def _known_anchor(cls, value: str) -> str:
        if value not in REMINDER_ANCHORS:
            raise ValueError(f"unknown anchor '{value}'")
        return value

    @field_validator("channel")
    @classmethod
    def _known_channel(cls, value: str) -> str:
        if value not in REMINDER_CHANNELS:
            raise ValueError(f"canal inconnu '{value}'")
        return value


class DepartureReminder(DepartureReminderBase, table=True):
    """Represents a departure reminder."""

    __tablename__ = "departure_reminders"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class DepartureReminderWrite(SQLModel):
    """Admin create / update payload (the fire time is derived)."""

    offset_days: int = Field(ge=0)
    anchor: str = "cutoff"
    channel: str = "webhook"
    message_template: str = Field(max_length=2000)
    image_url: str | None = None


class DepartureReminderPublic(DepartureReminderBase, BasePublic):
    """Admin view, with the message as it will be posted."""

    id: uuid.UUID
    rendered_text: str = ""


# --- Goods receipt: one tally per product and departure -------------------


class ReceiptLineWrite(SQLModel):
    """What the admin types when checking in a product of the shipment."""

    quantity_received: int = Field(ge=0, description="Units received (any condition)")
    quantity_damaged: int = Field(
        default=0, ge=0, description="Of which damaged / non-compliant"
    )
    serial_numbers: list[str] = Field(
        default_factory=list, description="Serial numbers of the compliant units"
    )
    notes: str | None = Field(default=None, max_length=500)
    received_at: datetime | None = Field(
        default=None, description="Reception date (default: now)"
    )

    @field_validator("serial_numbers")
    @classmethod
    def _clean_serials(cls, value: list[str]) -> list[str]:
        cleaned = [s.strip() for s in value if s and s.strip()]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("duplicate serial number")
        return cleaned


class DepartureReceiptLine(ReceiptLineWrite, Base, table=True):
    """The tally of one product received for a departure (upserted by the
    admin from the « Réception » section; expected quantities come from the
    attached orders, never stored)."""

    __tablename__ = "departure_receipt_lines"
    __table_args__ = (
        UniqueConstraint(
            "grouped_departure_id", "product_id", name="uq_receipt_line_product"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    grouped_departure_id: uuid.UUID = Field(
        foreign_key="grouped_departures.id", index=True
    )
    product_id: uuid.UUID = Field(foreign_key="products.id", index=True)
    serial_numbers: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    received_at: datetime | None = Field(default=None, sa_column=_tz_datetime())
