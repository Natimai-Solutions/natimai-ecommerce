"""Invoice model (M3) — an issued invoice is immutable.

Deliberately **not** built on ``Base``/``BaseRouter``: invoices carry no
soft-delete or admin-toggle semantics, and exposing a generic CRUD router
would allow editing an issued accounting document. Only creation (via
``invoice_service.issue_invoice_for_order``) and reads exist.

Everything printed on the PDF is frozen in ``snapshot`` at issuance: seller
and buyer identity, lines, and the VAT breakdown. Re-rendering the PDF later
therefore reproduces the original document even if the product catalogue,
tax rates or the customer's address have changed since.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlmodel import JSON, Column, Field, SQLModel

from app.features.base.page import Page


class Invoice(SQLModel, table=True):
    """An issued invoice, tied 1-to-1 to a paid order."""

    __tablename__ = "invoices"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the invoice",
    )
    invoice_number: str = Field(
        max_length=32,
        unique=True,
        description="Legal invoice number (FAC-AAAA-NNNNN), continuous sequence",
    )
    fiscal_year: int = Field(
        index=True,
        description="Fiscal year it is attached to (year of issue)",
    )
    sequence_number: int = Field(
        description="Rank in the sequence of the fiscal year (1, 2, 3… without a gap)",
    )
    order_id: uuid.UUID = Field(
        foreign_key="orders.id",
        unique=True,
        description="Invoiced order (one invoice per order)",
    )
    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        index=True,
        description="Customer invoiced",
    )
    issued_at: datetime = Field(
        index=True,
        description="Date of issue (authoritative for the fiscal year)",
    )
    currency: str = Field(
        max_length=8,
        description="Invoicing currency",
    )
    total_excl_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description="Total excluding taxes",
    )
    total_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description="Total of the taxes (TVA)",
    )
    total_incl_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description="Total including all taxes — equal to the total of the order",
    )
    snapshot: dict[str, Any] = Field(
        sa_column=Column(JSON, nullable=False),
        description=(
            "Frozen copy of the invoice at issue (seller, customer, lines, "
            "tax breakdown) — source of truth of the PDF rendering"
        ),
    )
    previous_hash: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Hash of the previous document of the series and of the fiscal year "
            "(integrity chain, services/integrity.py)"
        ),
    )
    chain_hash: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "SHA-256 of the previous hash and of the frozen content of the "
            "document: any modification after issue breaks the chain"
        ),
    )
    emailed_at: datetime | None = Field(
        default=None,
        description=(
            "Date the invoice was sent to the customer. Distribution metadata, "
            "not content: the document itself stays frozen. Serves as "
            "idempotency — the outbox guarantees at-least-once delivery, and "
            "without this mark a replay would send the invoice to the customer again."
        ),
    )


class InvoiceCounter(SQLModel, table=True):
    """Gap-free per-year invoice counter.

    Allocation locks the year's row (``SELECT … FOR UPDATE``) inside the
    issuing transaction, so a rollback releases the number instead of burning
    it — unlike a PostgreSQL sequence. A legal invoice sequence must have no
    gaps, which is exactly why the order number (M5) uses a different
    mechanism.
    """

    __tablename__ = "invoice_counters"

    fiscal_year: int = Field(
        primary_key=True,
        description="Fiscal year",
    )
    last_value: int = Field(
        default=0,
        description="Last number assigned for this fiscal year",
    )


class InvoicePublic(SQLModel):
    """Invoice metadata exposed by the API (the PDF has its own endpoint)."""

    id: uuid.UUID
    invoice_number: str
    fiscal_year: int
    order_id: uuid.UUID
    issued_at: datetime
    currency: str
    total_excl_tax: Decimal
    total_tax: Decimal
    total_incl_tax: Decimal
    order_number: str | None = None


class InvoicesPublic(Page[InvoicePublic]):
    """Paginated list of invoices."""
