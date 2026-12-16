from __future__ import annotations

from app.features.payment.providers.base import (
    InitiationRequest,
    InitiationResult,
    ManualPaymentProvider,
    ValidationResult,
)
from app.features.system.payment_instructions import default_instructions

MANUAL_STATUS_AWAITING_VALIDATION = "AwaitingValidation"
MANUAL_STATUS_COMPLETED = "Completed"
MANUAL_STATUS_FAILED = "Failed"


class _ManualProviderBase(ManualPaymentProvider):
    """Represents manual provider base."""

    @property
    def instructions(self) -> str:
        """The default instructions of this type, in the request's language
        (the shop's own text, when it has one, replaces them)."""
        return default_instructions(self.code)

    async def register_intent(self, request: InitiationRequest) -> InitiationResult:
        """Execute register intent."""
        return InitiationResult(
            provider_code=self.code,
            provider_reference=request.order_id,
            instructions=self.instructions,
        )

    async def confirm_received(
        self,
        *,
        payment_reference: str,
        admin_user_id: str,
        reference: str | None = None,
    ) -> ValidationResult:
        """Execute confirm received."""
        metadata: dict[str, object] = {"admin_user_id": admin_user_id}
        if reference is not None:
            metadata["reference"] = reference

        return ValidationResult(
            provider_code=self.code,
            payment_status=MANUAL_STATUS_COMPLETED,
            provider_reference=reference or payment_reference,
            metadata=metadata,
        )

    async def reject(
        self,
        *,
        payment_reference: str,
        admin_user_id: str,
        reason: str,
    ) -> ValidationResult:
        """Execute reject."""
        return ValidationResult(
            provider_code=self.code,
            payment_status=MANUAL_STATUS_FAILED,
            provider_reference=payment_reference,
            metadata={
                "admin_user_id": admin_user_id,
                "reason": reason,
            },
        )


class ManualCheckProvider(_ManualProviderBase):
    """Represents manual check provider."""

    code = "manual_check"


class ManualTransferProvider(_ManualProviderBase):
    """Represents manual transfer provider."""

    code = "manual_transfer"


class ManualCashProvider(_ManualProviderBase):
    """Cash paid at the shop's office, possibly in several instalments.

    Proposed to every customer (some have no bank card): the order is placed
    online, the customer comes to the office to pay all or part of it, and an
    admin records each amount received (``payment_receipts``).
    """

    code = "manual_cash"
