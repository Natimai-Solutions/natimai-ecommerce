import uuid
from typing import Any

from fastapi import Depends

from app.api.base_router import BaseRouter
from app.api.deps import CurrentUser, SessionDep
from app.api.policy import Policy
from app.core.errors import AppError
from app.core.rate_limit import rate_limited
from app.features.discount.crud import DiscountCrud, crud_discount
from app.features.discount.models import (
    Discount,
    DiscountCreate,
    DiscountPublic,
    DiscountsPublic,
    DiscountUpdate,
)
from app.features.product.services.category_guard import ensure_not_mirror


class DiscountRouter(
    BaseRouter[
        Discount,
        DiscountCreate,
        DiscountUpdate,
        DiscountPublic,
        DiscountsPublic,
        DiscountCrud,
    ]
):
    """Represents discount router."""

    async def check_write(
        self, session: SessionDep, data: Any, id: uuid.UUID | None = None
    ) -> None:
        """A promotion never targets a mirror: no product is filed in it."""
        await ensure_not_mirror(session, getattr(data, "category_id", None))


# Superusers only: a public read would enumerate every coupon code. The
# public flows use the dedicated endpoints (/validate-coupon,
# /promotions/…), which only reveal an already-known code or active
# promotions.
router = DiscountRouter(
    name="discount",
    tags=["discount"],
    crud=crud_discount,
    schema_public=DiscountPublic,
    schema_publics=DiscountsPublic,
    schema_create=DiscountCreate,
    schema_update=DiscountUpdate,
    policy=Policy(),
    sortable_fields={
        "name": Discount.name,
        "code": Discount.code,
        "start_date": Discount.start_date,
        "end_date": Discount.end_date,
        "current_uses": Discount.current_uses,
        "created_at": Discount.created_at,
    },
    auto=True,
)


@router.post(
    "/validate-coupon",
    response_model=dict,
    # Signed-in and rate-limited: anonymous and unlimited, it let anyone
    # enumerate the shop's promo codes.
    dependencies=[Depends(rate_limited("coupon", limit=10, window_seconds=60))],
)
async def validate_coupon(
    session: SessionDep,
    _user: CurrentUser,
    code: str,
) -> dict[str, object]:
    """
    Valider un code coupon.
    Retourne les informations du coupon si valide.
    """
    is_valid, reason, discount = await crud_discount.validate_coupon(session, code)

    if not is_valid:
        raise AppError(
            code="discount.coupon.invalid",
            status_code=400,
            message="This promo code cannot be applied.",
            details={"coupon_code": code, "reason": reason},
        )

    return {
        "valid": True,
        "message": "Valid promo code.",
        "discount": DiscountPublic.model_validate(discount),
    }


@router.get("/promotions/product/{product_id}", response_model=list[DiscountPublic])
async def get_product_promotions(
    session: SessionDep,
    product_id: uuid.UUID,
) -> list[DiscountPublic]:
    """Get product promotions."""
    promotions = await crud_discount.get_active_promotions(
        session=session, product_id=product_id
    )
    return [DiscountPublic.model_validate(promo) for promo in promotions]


@router.get("/promotions/category/{category_id}", response_model=list[DiscountPublic])
async def get_category_promotions(
    session: SessionDep,
    category_id: uuid.UUID,
) -> list[DiscountPublic]:
    """Get category promotions."""
    promotions = await crud_discount.get_active_promotions(
        session=session, category_id=category_id
    )
    return [DiscountPublic.model_validate(promo) for promo in promotions]


@router.post("/{discount_id}/use", response_model=DiscountPublic)
async def use_discount(
    session: SessionDep,
    discount_id: uuid.UUID,
    current_user: CurrentUser,
) -> DiscountPublic:
    """Increment a discount's usage counter (admin/server flows only).

    Left open, any customer could exhaust a coupon's max_uses on purpose.
    """
    if not current_user.is_superuser:
        raise AppError(
            code="discount.admin_required",
            status_code=403,
            message="Administrator access required.",
            details={"discount_id": str(discount_id)},
        )
    discount = await crud_discount.increment_usage(session, discount_id)
    if not discount:
        raise AppError(
            code="discount.not_found",
            status_code=404,
            message="Discount not found.",
            details={"discount_id": str(discount_id)},
        )
    return DiscountPublic.model_validate(discount)
