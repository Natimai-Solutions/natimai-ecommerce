"""Which single payment waits for an admin decision (order detail actions)."""

from __future__ import annotations

import pytest

from app.features.payment.services.pending_validation import awaits_admin_decision


@pytest.mark.parametrize(
    ("provider_code", "status_name", "is_admin_active", "expected"),
    [
        ("manual_transfer", "AwaitingValidation", True, True),
        ("manual_check", "AwaitingValidation", True, True),
        ("po_public", "DocumentUploaded", True, True),
        ("po_public", "UnderReview", True, True),
        # Decided, or not a manual / document provider.
        ("manual_transfer", "Completed", True, False),
        ("manual_transfer", "Failed", True, False),
        ("payzen", "AwaitingValidation", True, False),
        (None, "AwaitingValidation", True, False),
        ("manual_cash", None, True, False),
        # Hidden by an admin: not in « Validation paiements » either.
        ("manual_transfer", "AwaitingValidation", False, False),
    ],
)
def test_awaits_admin_decision(
    provider_code: str | None,
    status_name: str | None,
    is_admin_active: bool,
    expected: bool,
) -> None:
    assert (
        awaits_admin_decision(
            provider_code, status_name, is_admin_active=is_admin_active
        )
        is expected
    )
