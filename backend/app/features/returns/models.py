"""Return requests (chantier « Retours et rétractation », lot 2).

A customer asks, from « Mes commandes », to send back some units of a
delivered order: :class:`ReturnRequest` (one reason, one comment, the
customer's bank details when the order was paid by transfer, cheque or cash),
its :class:`ReturnRequestLine` rows (an order line and a quantity) and, for a
defect or a delivery error, a few photos (:class:`ReturnRequestPhoto`).

A return has its own life (:class:`ReturnStatus`); the order's status does
not move when a return is opened.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import CheckConstraint, Sequence, Text, UniqueConstraint
from sqlmodel import Column, Field, SQLModel

from app.features.base.models import Base

# Backs ReturnRequest.number (RET-YYYY-NNNNN). Attached to the metadata like
# ``order_number_seq``: the integration tests build their schema from it.
return_number_seq = Sequence("return_number_seq", metadata=SQLModel.metadata)

COMMENT_MAX = 2000
HOLDER_MAX = 140
#: Bounds of the team's texts: the note kept for the team, and the message,
#: the refusal reason and the closing note sent to the customer.
STAFF_NOTE_MAX = 4000
CUSTOMER_MESSAGE_MAX = 2000


class ReturnStatus(StrEnum):
    """``requested`` → ``accepted`` | ``rejected``; ``accepted`` →
    ``received`` → ``refunded``, or ``closed`` without a refund (an
    exchange). Lot 2 creates ``requested``; the back office (lot 3) moves it
    to ``accepted``, ``rejected``, ``received`` and ``closed``; the refund
    (lot 4) to ``refund_pending`` (money on its way: a transfer to make, a
    provider to confirm, a failed refund to retry) and ``refunded`` (every
    refund completed)."""

    REQUESTED = "requested"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    RECEIVED = "received"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"
    CLOSED = "closed"


#: A refused return gives its units back: they may be asked for again.
RELEASING_STATUSES: frozenset[str] = frozenset({ReturnStatus.REJECTED.value})


class ReturnCondition(StrEnum):
    """What the team finds on reception. Only ``resellable`` units go back
    to the sellable stock; the others go to the after-sales place."""

    RESELLABLE = "resellable"
    DAMAGED = "damaged"
    DEFECTIVE = "defective"


class ReturnShippingPayer(StrEnum):
    """Who pays the return shipping: the customer for a withdrawal, the shop
    for a defect or a delivery error."""

    CUSTOMER = "customer"
    SHOP = "shop"


def return_shipping_payer(reason: str) -> ReturnShippingPayer:
    return (
        ReturnShippingPayer.CUSTOMER
        if reason == "withdrawal"
        else ReturnShippingPayer.SHOP
    )


class ReturnRequest(Base, table=True):
    """A customer's request to return units of one order."""

    __tablename__ = "return_requests"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    #: ``RET-YYYY-NNNNN``, drawn from ``return_number_seq``.
    number: str = Field(max_length=20, unique=True, index=True)
    order_id: uuid.UUID = Field(foreign_key="orders.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    #: :class:`app.features.returns.eligibility.ReturnReason`.
    reason: str = Field(max_length=20)
    comment: str | None = Field(default=None, max_length=COMMENT_MAX)
    status: str = Field(default=ReturnStatus.REQUESTED.value, max_length=20, index=True)
    # Bank details for an order paid by transfer, cheque or cash: the IBAN is
    # encrypted (``app.core.secrets_box``) and never returned in clear; the
    # masked form is what the screens show. Erased once refunded (lot 4).
    iban_encrypted: str | None = Field(default=None, sa_column=Column(Text))
    iban_masked: str | None = Field(default=None, max_length=40)
    iban_holder: str | None = Field(default=None, max_length=HOLDER_MAX)
    # The withdrawal declaration as the customer made it (reason withdrawal).
    declaration_text: str | None = Field(default=None, sa_column=Column(Text))
    declaration_version: str | None = Field(default=None, max_length=20)
    declared_at: datetime.datetime | None = None
    #: Language of the request (the order's): e-mails and the declaration.
    locale: str | None = Field(default=None, max_length=10)
    requested_at: datetime.datetime
    decided_at: datetime.datetime | None = None
    received_at: datetime.datetime | None = None
    closed_at: datetime.datetime | None = None
    # Back office (lot 3). Who decided, received, closed; the texts sent to
    # the customer (a message with the acceptance, the refusal reason, a
    # closing note) and the team's own note, never shown to the customer.
    decided_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    received_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    closed_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    decision_message: str | None = Field(default=None, sa_column=Column(Text))
    rejection_reason: str | None = Field(default=None, sa_column=Column(Text))
    closing_note: str | None = Field(default=None, sa_column=Column(Text))
    staff_note: str | None = Field(default=None, sa_column=Column(Text))
    # Refund (lot 4), frozen when the accountant refunds: the lines' amount
    # before deduction, the deduction (« décote ») and its reason, the fees
    # given back (outbound shipping, payment and deposit fees), the customer's
    # return postage reimbursed (defect, delivery error: never on the credit
    # note), what the credit note credits and what goes back to the customer.
    currency: str | None = Field(default=None, max_length=8)
    lines_amount: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    deduction_amount: Decimal = Field(
        default=Decimal("0"), max_digits=12, decimal_places=2
    )
    deduction_reason: str | None = Field(default=None, sa_column=Column(Text))
    fees_amount: Decimal = Field(default=Decimal("0"), max_digits=12, decimal_places=2)
    return_shipping_amount: Decimal = Field(
        default=Decimal("0"), max_digits=12, decimal_places=2
    )
    #: The part of the return postage the payments could no longer give
    #: back, credited at once to the customer's wallet (no payment refund).
    postage_wallet_amount: Decimal = Field(
        default=Decimal("0"), max_digits=12, decimal_places=2
    )
    credited_amount: Decimal | None = Field(
        default=None, max_digits=12, decimal_places=2
    )
    refund_amount: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    refund_requested_at: datetime.datetime | None = None
    refund_requested_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id"
    )
    refunded_at: datetime.datetime | None = None
    refunded_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    #: When the bank details were erased (once refunded).
    iban_erased_at: datetime.datetime | None = None


class ReturnRequestLine(SQLModel, table=True):
    """Units of one order line in a return."""

    __tablename__ = "return_request_lines"
    __table_args__ = (
        UniqueConstraint(
            "return_request_id",
            "order_line_id",
            name="uq_return_request_lines_request_line",
        ),
        CheckConstraint("quantity >= 1", name="ck_return_request_lines_quantity"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    return_request_id: uuid.UUID = Field(
        foreign_key="return_requests.id", index=True, ondelete="CASCADE"
    )
    order_line_id: uuid.UUID = Field(foreign_key="order_lines.id", index=True)
    quantity: int = Field(ge=1)
    #: What the team found on reception (lot 3): :class:`ReturnCondition`.
    condition: str | None = Field(default=None, max_length=20)
    #: Units actually received (0 to ``quantity``); None before reception.
    received_quantity: int | None = None
    # Frozen at the refund (lot 4): the amount credited for the received
    # units after this line's deduction, the deduction, the net unit price
    # and the invoiced tax rate.
    refund_amount: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    deduction_amount: Decimal = Field(
        default=Decimal("0"), max_digits=12, decimal_places=2
    )
    unit_price_incl_tax: Decimal | None = Field(
        default=None, max_digits=12, decimal_places=2
    )
    tax_rate_pct: Decimal | None = Field(default=None, max_digits=6, decimal_places=3)


class ReturnRequestPhoto(SQLModel, table=True):
    """A photo (or a PDF) joined to a return for a defect or a delivery
    error. Same pipeline as the messaging files: only clean files are stored,
    images re-encoded without their metadata."""

    __tablename__ = "return_request_photos"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    return_request_id: uuid.UUID = Field(
        foreign_key="return_requests.id", index=True, ondelete="CASCADE"
    )
    #: Name shown to the reader (sanitised); never part of the storage key.
    filename: str = Field(max_length=255)
    mime: str = Field(max_length=100)
    size: int
    sha256: str = Field(max_length=64)
    object_key: str = Field(max_length=500)
    created_at: datetime.datetime


__all__ = [
    "COMMENT_MAX",
    "CUSTOMER_MESSAGE_MAX",
    "HOLDER_MAX",
    "RELEASING_STATUSES",
    "STAFF_NOTE_MAX",
    "ReturnCondition",
    "ReturnRequest",
    "ReturnRequestLine",
    "ReturnRequestPhoto",
    "ReturnShippingPayer",
    "ReturnStatus",
    "return_number_seq",
    "return_shipping_payer",
]
