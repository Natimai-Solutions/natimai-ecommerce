import uuid
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Enum as SAEnum
from sqlalchemy import Index
from sqlmodel import Field, SQLModel

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page


class CurrencyRateSource(StrEnum):
    manual = "manual"
    auto = "auto"


class CurrencyRateBase(Base):
    """Represents currency rate base."""

    currency_code: str = Field(
        max_length=8,
        index=True,
        description="ISO currency code (ex: USD, EUR)",
    )
    rate_to_reference: Decimal = Field(
        gt=0,
        decimal_places=6,
        max_digits=16,
        description=(
            "Conversion rate: 1 unit of currency_code = rate_to_reference "
            "units of the reference currency"
        ),
    )
    valid_from: date = Field(description="Start date of validity")
    valid_until: date | None = Field(default=None, description="Optional end date")
    source: CurrencyRateSource = Field(
        default=CurrencyRateSource.manual,
        # A plain VARCHAR, not a PostgreSQL enum type: that is what the
        # migrations created.
        sa_type=SAEnum(CurrencyRateSource, native_enum=False, length=16),
        description="Origin of the rate (manual entry or automatic update)",
    )
    updated_by_user_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="users.id",
        description="Admin who last updated this rate",
    )


class CurrencyRateCreate(CurrencyRateBase, BaseCreate):
    """Represents currency rate create."""

    pass


class CurrencyRateUpdate(BaseUpdate):
    """Represents currency rate update."""

    valid_until: date | None = None


class CurrencyRate(CurrencyRateBase, table=True):
    """Represents currency rate."""

    __tablename__ = "currency_rates"
    __table_args__ = (
        # The rate in force on a date: one currency, a validity window.
        Index(
            "ix_currency_rates_code_active",
            "currency_code",
            "valid_from",
            "valid_until",
        ),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class CurrencyRatePublic(CurrencyRateBase, BasePublic):
    """Represents currency rate public."""

    id: uuid.UUID


class CurrencyDisplaySettings(SQLModel):
    """Which currencies the storefront offers for display (R9 / T2)."""

    reference_currency: str
    default_display_currency: str
    #: Currencies with a rate that the visitor cannot pick.
    hidden_display_currencies: list[str] = Field(default_factory=list)


class CurrencyRatesPublic(Page[CurrencyRatePublic]):
    """The currency rates, with the storefront's display settings."""

    # The fields of CurrencyDisplaySettings, redeclared: a Page cannot also
    # subclass that SQLModel (their model configurations differ).
    reference_currency: str = ""
    default_display_currency: str = ""
    hidden_display_currencies: list[str] = Field(default_factory=list)


class CurrencyDisplayRequest(SQLModel):
    """Body of ``PATCH /admin/currency-rates/{code}/display``."""

    offered: bool


class CurrencyDisplayDefaultRequest(SQLModel):
    """Body of ``PUT /admin/currency-rates/display-default``."""

    currency_code: str = Field(min_length=3, max_length=8)


class CurrencyRateUpsertRequest(SQLModel):
    """Request body for admin PUT /admin/currency-rates/{code}."""

    rate_to_reference: Decimal = Field(
        gt=0,
        decimal_places=6,
        max_digits=16,
        description="New conversion rate",
    )
    valid_from: date = Field(description="Start date for the new rate")
