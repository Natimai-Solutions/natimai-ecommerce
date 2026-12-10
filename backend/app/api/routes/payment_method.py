from app.api.base_router import BaseRouter
from app.api.policy import PUBLIC, Policy
from app.features.payment.crud.payment_method import (
    PaymentMethodCrud,
    crud_payment_method,
)
from app.features.payment.models.payment_method import (
    PaymentMethod,
    PaymentMethodCreate,
    PaymentMethodPublic,
    PaymentMethodsPublic,
    PaymentMethodUpdate,
)


class PaymentMethodRouter(
    BaseRouter[
        PaymentMethod,
        PaymentMethodCreate,
        PaymentMethodUpdate,
        PaymentMethodPublic,
        PaymentMethodsPublic,
        PaymentMethodCrud,
    ]
):
    """Represents payment method router."""

    pass


# Offered at checkout: public reads; writes are superuser-only.
router = PaymentMethodRouter(
    name="payment_method",
    tags=["payment"],
    crud=crud_payment_method,
    schema_public=PaymentMethodPublic,
    schema_publics=PaymentMethodsPublic,
    schema_create=PaymentMethodCreate,
    schema_update=PaymentMethodUpdate,
    policy=Policy(read=PUBLIC),
    sortable_fields={
        "name": PaymentMethod.name,
        "sort_order": PaymentMethod.sort_order,
        "created_at": PaymentMethod.created_at,
    },
    auto=True,
)
