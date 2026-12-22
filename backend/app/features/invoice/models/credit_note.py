"""Credit note model (Z2) — the accounting counterpart of a refund.

A refund used to change a payment status and nothing else. Money went back to
the customer while the invoice stayed in the books, unchanged, claiming a sale
that no longer held. An issued invoice cannot be edited or cancelled — that is
the whole point of a gap-free sequence — so the correction is a *separate*
document that references the original.

Like :class:`~app.features.invoice.models.invoice.Invoice`, this is
deliberately not built on ``Base``: no soft delete, no admin toggle, no
generic CRUD router. Issued, then read-only.

Amounts are stored **positive**. The document type carries the sign, which is
how an accountant reads it and how the total ties back to the refund amount
without a sign convention to remember.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlmodel import JSON, Column, Field, SQLModel


class CreditNote(SQLModel, table=True):
    """An issued credit note, correcting an invoice after a refund."""

    __tablename__ = "credit_notes"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the credit note",
    )
    credit_note_number: str = Field(
        max_length=32,
        unique=True,
        description="Legal credit note number (AV-AAAA-NNNNN), continuous sequence",
    )
    fiscal_year: int = Field(
        index=True,
        description="Fiscal year it is attached to (year of issue)",
    )
    sequence_number: int = Field(
        description="Rank in the sequence of the fiscal year (1, 2, 3… without a gap)",
    )
    invoice_id: uuid.UUID = Field(
        foreign_key="invoices.id",
        index=True,
        description=(
            "Corrected invoice. Not unique: a partial refund can be followed "
            "by another, each giving rise to its own credit note."
        ),
    )
    refund_id: uuid.UUID = Field(
        foreign_key="refunds.id",
        unique=True,
        description=(
            "Refund at the origin of the credit note. Unique: it is the "
            "idempotency key, the outbox guaranteeing at-least-once delivery."
        ),
    )
    order_id: uuid.UUID = Field(
        foreign_key="orders.id",
        index=True,
        description="Order concerned",
    )
    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        index=True,
        description="Customer credited",
    )
    issued_at: datetime = Field(
        index=True,
        description="Date of issue (authoritative for the fiscal year)",
    )
    currency: str = Field(
        max_length=8,
        description="Currency of the credit note (that of the original invoice)",
    )
    total_excl_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description="Total credited excluding taxes (positive)",
    )
    total_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description="Total of the taxes credited (positive)",
    )
    total_incl_tax: Decimal = Field(
        max_digits=12,
        decimal_places=2,
        description=(
            "Total credited including taxes (positive) — equal to the refunded amount"
        ),
    )
    reason: str | None = Field(
        default=None,
        max_length=1024,
        description="Reason for the refund, taken from the Refund",
    )
    snapshot: dict[str, Any] = Field(
        sa_column=Column(JSON, nullable=False),
        description=(
            "Frozen copy of the credit note at issue (seller, customer, original "
            "invoice, tax breakdown) — source of truth of the PDF rendering"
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
            "Date the credit note was sent to the customer (idempotency of the e-mail)"
        ),
    )


class CreditNoteCounter(SQLModel, table=True):
    """Gap-free per-year credit-note counter.

    A separate table from ``invoice_counters`` on purpose: the two sequences
    are legally distinct and must never share numbers. Same locking discipline
    (``SELECT … FOR UPDATE`` inside the issuing transaction).
    """

    __tablename__ = "credit_note_counters"

    fiscal_year: int = Field(
        primary_key=True,
        description="Fiscal year",
    )
    last_value: int = Field(
        default=0,
        description="Last number assigned for this fiscal year",
    )


class CreditNotePublic(SQLModel):
    """Credit note metadata exposed by the API (the PDF has its own endpoint)."""

    id: uuid.UUID
    credit_note_number: str
    fiscal_year: int
    invoice_id: uuid.UUID
    order_id: uuid.UUID
    issued_at: datetime
    currency: str
    total_excl_tax: Decimal
    total_tax: Decimal
    total_incl_tax: Decimal
    reason: str | None
    #: Human-readable references read from the frozen snapshot, so a screen
    #: can label the row without a second lookup (None on legacy documents).
    order_number: str | None = None
    invoice_number: str | None = None
    #: The return the note credits (``RET-…``), for a return's note.
    return_number: str | None = None
