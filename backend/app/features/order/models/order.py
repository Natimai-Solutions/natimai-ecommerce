import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Index, Sequence, text
from sqlmodel import JSON, Column, Field, SQLModel

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page

# Backs Order.order_number (M5). Attached to the metadata so it is created by
# both Alembic (migration e4b1c7d9a250) and SQLModel.metadata.create_all —
# the integration-test harness builds its schema from the metadata alone.
order_number_seq = Sequence("order_number_seq", metadata=SQLModel.metadata)


class CustomerKind(StrEnum):
    """Who bought, frozen at checkout: the right of withdrawal is a
    consumer's (a professional has the returns for a defect or a delivery
    error only)."""

    CONSUMER = "consumer"
    PROFESSIONAL = "professional"


class DeliveryType(StrEnum):
    """Last-leg delivery mode chosen by the customer at checkout."""

    PICKUP = "pickup"  # retrait en magasin
    HOME_DELIVERY = "home_delivery"  # livraison à domicile
    AIR_FREIGHT = "air_freight"  # fret aérien (vers les archipels)


class OrderBase(Base):
    """Represents order base."""

    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        index=True,
        description="ID of the user who placed the order",
    )
    order_status_id: uuid.UUID = Field(
        foreign_key="order_statuses.id",
        index=True,
        description="ID of the order status",
    )
    total_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=10,
        decimal_places=2,
        description="Total amount of the order",
    )
    subtotal_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Subtotal of the lines at checkout",
    )
    shipping_fee_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Delivery fee frozen at checkout",
    )
    payment_fee_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Payment fee frozen at checkout",
    )
    total_fees_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Total of the fees frozen at checkout",
    )
    discount_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="discounts.id",
        index=True,
        description="Discount applied at checkout (promo code)",
    )
    discount_code: str | None = Field(
        default=None,
        max_length=50,
        description="Promo code as typed (frozen, even if the discount changes)",
    )
    discount_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Total discount deducted from the items at checkout",
    )
    # The configurations' part of discount_amount (lot D2): the rest is the
    # promo code's. Each line goes to the discount that wins it.
    pack_discount_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Configuration discount, part of discount_amount",
    )
    pack_discounts: list[dict[str, Any]] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "Configurations bought whole, frozen at checkout: pack_id, slug, "
            "name (source language), translations (name by language), times, "
            "discount_pct, amount"
        ),
    )
    currency: str | None = Field(
        default=None,
        max_length=8,
        description=(
            "Invoicing currency frozen at checkout (null for the earlier orders "
            "— the currency of the payment is then the fallback)"
        ),
    )
    shipping_address: str | None = Field(
        default=None,
        max_length=500,
        description=(
            "Delivery address (company, street, city, country), frozen at the "
            "order; built by the server from the saved address"
        ),
    )
    shipping_recipient: str | None = Field(
        default=None,
        max_length=150,
        description="Recipient of the parcel, frozen at the order",
    )
    shipping_phone: str | None = Field(
        default=None,
        max_length=40,
        description="Phone of the recipient for the carrier",
    )
    # Billing identity chosen at checkout, when it is not the shipping one
    # (a company paying for goods delivered elsewhere). None = the invoice
    # bills the account at the shipping address, as before.
    billing_name: str | None = Field(
        default=None, max_length=150, description="Name invoiced (company or person)"
    )
    billing_address: str | None = Field(
        default=None, max_length=500, description="Frozen billing address"
    )
    billing_tax_id: str | None = Field(
        default=None,
        max_length=40,
        description="Identifier of the buyer (TAHITI number, SIRET, TVA)",
    )
    shipping_cost_breakdown: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "Detailed snapshot of the delivery costs per leg at checkout "
            "(selected routes, flat fee/weight/value, ETA, carbon footprint)"
        ),
    )
    notes: str | None = Field(
        default=None,
        max_length=1000,
        description="Notes on the order",
    )
    delivery_type: str | None = Field(
        default=None,
        max_length=50,
        description="Delivery mode of the last leg chosen at checkout",
    )
    # Départ groupé (vague) auquel la commande est rattachée : posé au checkout
    # sur le départ ouvert le plus proche, déplaçable par l'admin. Null = hors
    # départ (boutique classique).
    grouped_departure_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="grouped_departures.id",
        index=True,
        description="Grouped departure it is attached to",
    )
    # Preuve d'acceptation des CGV. La case cochée dans le front n'engage rien :
    # sans trace serveur, l'acceptation n'est pas opposable et un appel direct
    # à l'API la contourne. Horodatage + version des CGV figés au checkout.
    cgv_accepted_at: datetime | None = Field(
        default=None,
        description="UTC timestamp of the acceptance of the CGV at checkout",
    )
    cgv_version: str | None = Field(
        default=None,
        max_length=50,
        description="Version of the CGV accepted at checkout",
    )
    # Langue du client au checkout (R7) : e-mails et documents de la commande
    # la suivent, même envoyés plus tard par le worker.
    locale: str | None = Field(
        default=None, max_length=8, description="Language of the order (fr, en…)"
    )
    # Acompte : « full » = tout payé à la commande ; « deposit » = acompte à la
    # commande (deposit_amount, frais deposit_fee_amount inclus dans le total)
    # puis solde demandé à la réception des marchandises.
    payment_plan: str = Field(
        default="full", max_length=20, description="full | deposit"
    )
    deposit_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Deposit paid at the order (0 on the full plan)",
    )
    deposit_fee_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Fee of the deposit option, included in total_fees_amount",
    )
    balance_requested_at: datetime | None = Field(
        default=None, description="Sending of the balance request to the customer"
    )
    balance_paid_at: datetime | None = Field(
        default=None, description="Collection of the balance"
    )
    balance_cancelled_at: datetime | None = Field(
        default=None,
        description=(
            "Balance waived: the whole order came back (return) before "
            "the balance was paid"
        ),
    )


class OrderCreate(OrderBase, BaseCreate):
    """Represents order create."""

    pass


class OrderUpdate(BaseUpdate):
    """Represents order update."""

    user_id: uuid.UUID | None = None
    order_status_id: uuid.UUID | None = None
    total_amount: Decimal | None = None
    subtotal_amount: Decimal | None = None
    shipping_fee_amount: Decimal | None = None
    payment_fee_amount: Decimal | None = None
    total_fees_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    currency: str | None = None
    shipping_address: str | None = None
    shipping_cost_breakdown: dict[str, Any] | None = None
    notes: str | None = None
    delivery_type: str | None = None
    grouped_departure_id: uuid.UUID | None = None
    # cgv_accepted_at / cgv_version sont volontairement absents : la preuve
    # d'acceptation est figée au checkout et ne doit pas être modifiable via
    # la route de mise à jour générique.


class Order(OrderBase, table=True):
    """Represents order."""

    __tablename__ = "orders"
    __table_args__ = (
        Index(
            "uq_orders_user_checkout_key",
            "user_id",
            "checkout_key",
            unique=True,
            postgresql_where=text("checkout_key IS NOT NULL"),
        ),
    )
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the order",
    )
    # Deliberately NOT on OrderBase: server-allocated at checkout, never
    # accepted from an OrderCreate payload (no mass assignment). Nullable —
    # orders created before M5 have none.
    order_number: str | None = Field(
        default=None,
        max_length=32,
        unique=True,
        index=True,
        description="Readable order number (CMD-AAAA-NNNNN)",
    )
    # Idempotency key of the checkout that created the order, unique per
    # customer: a retry of the same submission (a timeout, a lost response)
    # gets this order back instead of creating a second one. Server-side
    # only, like order_number.
    checkout_key: str | None = Field(
        default=None,
        max_length=64,
        description="Idempotency key of the checkout (unique per customer)",
    )
    # Server-side only, like order_number: set by set_order_status when the
    # order moves to « Delivered » (the start of the withdrawal period), and
    # by the checkout.
    delivered_at: datetime | None = Field(
        default=None,
        description="Delivery date (move to the “Delivered” status)",
    )
    customer_kind: str = Field(
        default=CustomerKind.CONSUMER.value,
        max_length=20,
        sa_column_kwargs={"server_default": CustomerKind.CONSUMER.value},
        description="consumer | professional, frozen at checkout",
    )


class OrderPublic(OrderBase, BasePublic):
    """Represents order public."""

    id: uuid.UUID
    order_number: str | None = None
    delivered_at: datetime | None = None
    customer_kind: str = CustomerKind.CONSUMER.value


class OrdersPublic(Page[OrderPublic]):
    """Represents orders public."""
