from app.api.base_router import BaseRouter
from app.api.policy import Policy
from app.features.payment.crud.payment import (
    PaymentCrud,
    crud_payment,
)
from app.features.payment.models.payment import (
    Payment,
    PaymentCreate,
    PaymentPublic,
    PaymentsPublic,
    PaymentUpdate,
)


class PaymentRouter(
    BaseRouter[
        Payment,
        PaymentCreate,
        PaymentUpdate,
        PaymentPublic,
        PaymentsPublic,
        PaymentCrud,
    ]
):
    """Represents payment router."""

    pass


# Superusers only: raw payment records are financial data. Customers go
# through the dedicated checkout/payments flows, never this CRUD.
router = PaymentRouter(
    name="payment",
    tags=["payment"],
    crud=crud_payment,
    schema_public=PaymentPublic,
    schema_publics=PaymentsPublic,
    schema_create=PaymentCreate,
    schema_update=PaymentUpdate,
    policy=Policy(),
    sortable_fields={"created_at": Payment.created_at, "amount": Payment.amount},
    auto=True,
)
