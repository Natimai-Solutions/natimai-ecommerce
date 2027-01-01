import datetime
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.core.config import reference_currency
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page


class QuoteRequestStatus(StrEnum):
    """Life cycle of a quote request, on the back-office side.

    Deliberately short: the quote itself is negotiated outside the application
    (e-mail, phone). What must be traceable here is that a request was indeed
    taken charge of and how it ended.
    """

    REQUESTED = "requested"
    #: L'email vers le support a échoué — la demande existe malgré tout en base,
    #: c'est justement le cas où l'écran admin est l'unique filet.
    EMAIL_FAILED = "email_failed"
    IN_PROGRESS = "in_progress"
    QUOTED = "quoted"
    WON = "won"
    LOST = "lost"
    CANCELLED = "cancelled"


class QuoteContext(StrEnum):
    """Where a quote request was made from (lot B of the brand and quote
    chantier): the cart, or a page — a brand, a product, a configuration, an
    article of the blog « Conseils » (blog lot 2)."""

    CART = "cart"
    BRAND = "brand"
    PRODUCT = "product"
    PACK = "pack"
    ARTICLE = "article"


#: Statuts terminaux : ils figent `handled_at`.
CLOSED_QUOTE_STATUSES = frozenset(
    {QuoteRequestStatus.WON, QuoteRequestStatus.LOST, QuoteRequestStatus.CANCELLED}
)


class QuoteRequestBase(Base):
    """Represents quote request base."""

    # Nullable : une demande de devis peut venir d'un visiteur non connecté, qui
    # n'a ni compte ni panier serveur. Ces demandes n'étaient auparavant pas
    # persistées du tout et disparaissaient avec l'email.
    user_id: uuid.UUID | None = Field(default=None, foreign_key="users.id", index=True)
    cart_id: uuid.UUID | None = Field(default=None, foreign_key="carts.id", index=True)
    email: str = Field(max_length=255)
    phone: str | None = Field(default=None, max_length=255)
    full_name: str | None = Field(default=None, max_length=255)
    shipping_address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    status: str = Field(default=QuoteRequestStatus.REQUESTED, max_length=50)
    #: Where the request was made from (``QuoteContext``) and, for a page,
    #: the brand / product / configuration / article it was about.
    context_type: str = Field(
        default=QuoteContext.CART.value,
        max_length=16,
        sa_column_kwargs={"server_default": QuoteContext.CART.value},
    )
    context_id: uuid.UUID | None = Field(default=None, index=True)
    items_snapshot: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    admin_comment: str | None = Field(
        default=None,
        max_length=2000,
        description="Internal follow-up: why the quote was lost, reminders…",
    )
    handled_at: datetime.datetime | None = Field(
        default=None, description="Closing date of the request"
    )
    handled_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", nullable=True
    )
    # Le devis émis (« DEV-AAAA-NNNNN ») : figé dans `quote_snapshot` (lignes
    # au prix consenti, livraison, validité, vendeur), rendu en PDF à la
    # demande, convertible en commande par le client jusqu'à `valid_until`.
    quote_number: str | None = Field(
        default=None, max_length=32, unique=True, index=True
    )
    quoted_at: datetime.datetime | None = Field(default=None)
    valid_until: datetime.date | None = Field(default=None)
    quote_snapshot: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    order_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="orders.id",
        nullable=True,
        description="Order created from the quote (status won)",
    )


class QuoteCounter(SQLModel, table=True):
    """Per-year quote counter (``DEV-AAAA-NNNNN``), same discipline as the
    invoice one — declared here so the schema built from the metadata (tests)
    carries it like the migration does."""

    __tablename__ = "quote_counters"

    fiscal_year: int = Field(primary_key=True)
    last_value: int = Field(default=0)


class QuoteRequestCreate(QuoteRequestBase, BaseCreate):
    """Represents quote request create."""

    pass


class QuoteRequestUpdate(BaseUpdate):
    """Represents quote request update."""

    status: str | None = None
    admin_comment: str | None = None


class QuoteRequest(QuoteRequestBase, table=True):
    """Represents quote request."""

    __tablename__ = "quote_requests"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class QuoteRequestPublic(QuoteRequestBase, BasePublic):
    """Represents quote request public."""

    id: uuid.UUID


class QuoteRequestsPublic(Page[QuoteRequestPublic]):
    """Represents quote requests public."""


class QuoteRequestResponse(SQLModel):
    """Represents quote request response."""

    quote_request_id: uuid.UUID
    email_delivered: bool
    message: str


class QuoteRequestSubmit(SQLModel):
    """Represents quote request submit payload."""

    shipping_address: str | None = Field(default=None, max_length=500)
    shipping_address_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "One of the customer's saved addresses: its delivery zone is "
            "proposed for the quote's delivery"
        ),
    )
    notes: str | None = Field(default=None, max_length=2000)


class GuestQuoteRequestItem(SQLModel):
    """Represents a guest quote request line item."""

    product_id: uuid.UUID | None = None
    product_name: str = Field(max_length=255)
    product_image_url: str | None = Field(default=None, max_length=500)
    quantity: int = Field(ge=1)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    line_total: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    import_service_level: str | None = Field(default=None, max_length=50)


class GuestQuoteRequestSubmit(SQLModel):
    """Represents guest quote request submit payload."""

    customer_email: str = Field(max_length=255)
    customer_name: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=255)
    shipping_address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    currency: str = Field(default_factory=reference_currency, max_length=8)
    items: list[GuestQuoteRequestItem] = Field(default_factory=list)


class GuestQuoteRequestResponse(SQLModel):
    """Represents guest quote request response."""

    email_delivered: bool
    message: str
