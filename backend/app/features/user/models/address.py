# mypy: disable-error-code="assignment,misc,override"

import uuid

from pydantic import field_validator
from sqlmodel import Field

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page


def validate_address_type(v: str, field_name: str = "Address type") -> str:
    """Validate address type field."""
    allowed_types = {"billing", "shipping", "other"}
    if v not in allowed_types:
        raise ValueError(f"{field_name} must be one of: {', '.join(allowed_types)}")
    return v


class AddressBase(Base):
    """Represents address base."""

    #: Who receives the parcel, a company, a phone the carrier calls — the
    #: islands and the pickups need them (functional audit, November 2026, M8).
    recipient_name: str | None = Field(default=None, max_length=150)
    company: str | None = Field(default=None, max_length=150)
    phone: str | None = Field(default=None, max_length=40)
    #: Business identifier printed on the invoice (n° TAHITI, SIRET, VAT
    #: number…) — a billing address of a company.
    tax_id: str | None = Field(default=None, max_length=40)
    street: str = Field(description="Street address")
    city: str = Field(description="City of the address")
    state: str | None = Field(default=None, description="State of the address")
    postal_code: str = Field(description="Postal code of the address")
    country: str = Field(description="Country of the address")
    type: str = Field(
        index=True,
        description="Address type: billing, shipping, or other",
    )
    place_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="places.id",
        index=True,
        description=(
            "Geographic zone of the address (island, municipality...). "
            "Auto-resolved from country + postal code when not provided; "
            "drives the delivery modes offered at checkout."
        ),
    )

    @field_validator("type")
    @classmethod
    def validate_type(cls, v: str) -> str:
        """Validate type."""
        return validate_address_type(v)


class AddressCreate(AddressBase, BaseCreate):
    """Represents address create."""

    user_id: uuid.UUID = Field(description="ID of the user")


class AddressUpdate(AddressBase, BaseUpdate):
    """Represents address update."""

    # The limits are repeated: redeclaring a field drops the base's.
    recipient_name: str | None = Field(default=None, max_length=150)
    company: str | None = Field(default=None, max_length=150)
    phone: str | None = Field(default=None, max_length=40)
    tax_id: str | None = Field(default=None, max_length=40)
    street: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    type: str | None = None
    place_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None

    @field_validator("type")
    @classmethod
    def validate_type(cls, v: str | None) -> str | None:
        """Validate type."""
        if v is not None:
            return validate_address_type(v)
        return v


class Address(AddressBase, table=True):
    """Represents address."""

    __tablename__ = "addresses"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(
        foreign_key="users.id", nullable=False, index=True, description="ID of the user"
    )
    is_validated: bool = Field(
        default=False, description="Whether the address has been verified by an admin"
    )


class AddressPublic(AddressBase, BasePublic):
    """Represents address public."""

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(description="ID of the user")
    is_validated: bool = False


class AddressesPublic(Page[AddressPublic]):
    """Represents addresses public."""


class AdminAddressPublic(AddressPublic):
    """Address enriched with the owner's email for the admin validation screen."""

    user_email: str | None = None


class AdminAddressesPublic(Page[AdminAddressPublic]):
    """Paginated admin address listing."""
