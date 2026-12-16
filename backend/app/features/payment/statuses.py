"""The payment status catalogue: every status a payment can take, by name.

The seed writes these rows at every deploy, and
:func:`app.features.base.status.get_or_create_status` creates a missing one
from the same entry, so the two never differ.
"""

from app.features.payment.providers.document_validated import (
    DOCUMENT_STATUS_DOCUMENT_REQUIRED,
    DOCUMENT_STATUS_DOCUMENT_UPLOADED,
    DOCUMENT_STATUS_UNDER_REVIEW,
)
from app.features.payment.providers.manual import (
    MANUAL_STATUS_AWAITING_VALIDATION,
    MANUAL_STATUS_COMPLETED,
    MANUAL_STATUS_FAILED,
)

#: Name → description, in seeding order.
PAYMENT_STATUS_CATALOGUE: dict[str, str] = {
    "Pending": "Payment initiated, awaiting provider action",
    MANUAL_STATUS_AWAITING_VALIDATION: "Awaiting manual admin validation",
    DOCUMENT_STATUS_DOCUMENT_REQUIRED: "Waiting for document upload from client",
    DOCUMENT_STATUS_DOCUMENT_UPLOADED: "Document uploaded, awaiting AV scan",
    DOCUMENT_STATUS_UNDER_REVIEW: "Document under admin review",
    MANUAL_STATUS_COMPLETED: "Payment confirmed and captured",
    MANUAL_STATUS_FAILED: "Payment failed or was rejected",
    "Authorized": "Card authorised (funds reserved), awaiting capture at shipment",
    "Voided": "Card authorisation released, never captured",
    "Refunded": "Payment fully refunded to the customer",
    "PartiallyRefunded": "Payment partially refunded to the customer",
    "Cancelled": "Order cancelled before any payment",
}
