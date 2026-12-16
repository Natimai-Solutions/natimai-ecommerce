import datetime
import uuid
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Index, text
from sqlmodel import Field

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page


class DiscountType(StrEnum):
    """Represents discount type."""

    COUPON = "coupon"  # Code à saisir
    PROMOTION = "promotion"  # Automatique


class DiscountTarget(StrEnum):
    """Represents discount target."""

    PRODUCT = "product"  # Produit spécifique
    CATEGORY = "category"  # Catégorie de produits
    ORDER = "order"  # Commande entière


class DiscountBase(Base):
    """Represents discount base."""

    name: str = Field(
        description="Name of the discount",
        max_length=100,
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Description of the discount",
    )
    discount_type: DiscountType = Field(
        description="Type of discount (coupon or promotion)",
    )
    code: str | None = Field(
        default=None,
        max_length=50,
        index=True,
        description="Coupon code (for coupons only)",
    )
    percentage: Decimal | None = Field(
        default=None,
        gt=0,
        le=100,
        max_digits=5,
        decimal_places=2,
        description="Discount percentage (0.01-100.00) — or `amount`",
    )
    amount: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=2,
        description="Fixed-amount discount (reference currency) — or `percentage`",
    )
    min_order_amount: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Minimum amount of the eligible items for the discount to apply",
    )
    max_uses_per_customer: int | None = Field(
        default=None,
        ge=1,
        description="Maximum uses per customer (None = unlimited)",
    )
    target: DiscountTarget = Field(
        description="Target of the discount",
    )
    product_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="products.id",
        index=True,
        description="ID of the targeted product (if target=PRODUCT)",
    )
    category_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="categories.id",
        index=True,
        description="ID of the targeted category (if target=CATEGORY)",
    )
    start_date: datetime.datetime | None = Field(
        default=None,
        description="Start date of validity",
    )
    end_date: datetime.datetime | None = Field(
        default=None,
        description="End date of validity",
    )
    max_uses: int | None = Field(
        default=None,
        ge=0,
        description="Maximum number of uses (None = unlimited)",
    )
    current_uses: int = Field(
        default=0,
        ge=0,
        description="Current number of uses",
    )
    applies_to_promoted: bool = Field(
        default=True,
        description=(
            "Promo code: also applies to the items covered by a running "
            "promotion (false = these items are excluded from the code)"
        ),
    )


class DiscountCreate(DiscountBase, BaseCreate):
    """Represents discount create."""

    pass


class DiscountUpdate(BaseUpdate):
    """Represents discount update."""

    name: str | None = None
    description: str | None = None
    discount_type: DiscountType | None = None
    code: str | None = None
    percentage: Decimal | None = None
    amount: Decimal | None = None
    min_order_amount: Decimal | None = None
    max_uses_per_customer: int | None = None
    target: DiscountTarget | None = None
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    start_date: datetime.datetime | None = None
    end_date: datetime.datetime | None = None
    max_uses: int | None = None
    current_uses: int | None = None
    applies_to_promoted: bool | None = None


class Discount(DiscountBase, table=True):
    """Represents discount."""

    __tablename__ = "discounts"
    __table_args__ = (
        # A promo code is unique whatever its case; automatic discounts
        # have none.
        Index(
            "ux_discounts_code_ci",
            text("upper(code)"),
            unique=True,
            postgresql_where=text("code IS NOT NULL"),
        ),
    )
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the discount",
    )


class DiscountPublic(DiscountBase, BasePublic):
    """Represents discount public."""

    id: uuid.UUID


class DiscountsPublic(Page[DiscountPublic]):
    """Represents discounts public."""
