import uuid
from collections.abc import Callable
from typing import Annotated, Any, cast

from fastapi import Depends, Query
from sqlalchemy import and_
from sqlmodel import col, not_, select

from app.api.base_router import BaseRouter
from app.api.deps import CurrentUser, SessionDep, get_current_user_optional
from app.core.errors import AppError
from app.features.ai_writing.selection import content_condition
from app.features.base.crud import RecordNotFoundError
from app.features.inventory.services.availability import (
    STAFF,
    publish_with_availability,
)
from app.features.product.crud.product import (
    ProductCrud,
    crud_product,
)
from app.features.product.models.brand import Brand
from app.features.product.models.product import (
    Product,
    ProductCreate,
    ProductPublic,
    ProductsPublic,
    ProductUpdate,
    SaleMode,
)
from app.features.product.services.category_guard import ensure_not_mirror
from app.features.product.services.publication import (
    content_ready_condition,
    has_storefront_content,
    known_currencies,
    publication_blockers,
    publication_conditions,
    storefront_blockers,
    storefront_ready_condition,
    storefront_visible_condition,
)
from app.features.product.services.sale_mode import quote_condition

#: ``sort`` values of the admin listing (products without the figure last).
ADMIN_SORTS: dict[str, Any] = {
    "price_asc": col(Product.sale_price_cached).asc().nulls_last(),
    "price_desc": col(Product.sale_price_cached).desc().nulls_last(),
    "cost_asc": col(Product.unit_cost_cached).asc().nulls_last(),
    "cost_desc": col(Product.unit_cost_cached).desc().nulls_last(),
    "margin_asc": col(Product.margin_cached).asc().nulls_last(),
    "margin_desc": col(Product.margin_cached).desc().nulls_last(),
    "margin_pct_asc": col(Product.margin_pct_cached).asc().nulls_last(),
    "margin_pct_desc": col(Product.margin_pct_cached).desc().nulls_last(),
}


class ProductRouter(
    BaseRouter[
        Product,
        ProductCreate,
        ProductUpdate,
        ProductPublic,
        ProductsPublic,
        ProductCrud,
    ]
):
    """Represents product router."""

    async def check_write(
        self, session: SessionDep, data: Any, id: uuid.UUID | None = None
    ) -> None:
        """A product is never filed in a mirror category."""
        await ensure_not_mirror(session, getattr(data, "category_id", None))

    def generate_read_endpoint(self) -> Callable[..., Any]:
        """Override: 404 on public reads of products without storefront content."""

        async def read(
            session: SessionDep,
            id: uuid.UUID,
            current_user: CurrentUser | None = Depends(get_current_user_optional),
        ) -> ProductPublic:
            await self._check_auth(session, "read", current_user)
            try:
                record = await self.crud.read(session, id=id, user=current_user)
            except RecordNotFoundError:
                raise AppError(
                    code="product.not_found",
                    status_code=404,
                    message="Product not found.",
                    details={"product_id": str(id), "reason": "record_not_found"},
                )

            is_admin = current_user is not None and current_user.is_superuser
            if not is_admin and not has_storefront_content(record):
                raise AppError(
                    code="product.not_found",
                    status_code=404,
                    message="Product not found.",
                    details={"product_id": str(id), "reason": "not_enriched"},
                )

            if not is_admin:
                blockers = await publication_blockers(session, cast(Product, record))
                if blockers:
                    raise AppError(
                        code="product.not_found",
                        status_code=404,
                        message="Product not found.",
                        details={
                            "product_id": str(id),
                            "reason": "not_publishable",
                            "blockers": blockers,
                        },
                    )

            public = (
                await publish_with_availability(
                    session, [record], customer=STAFF if is_admin else current_user
                )
            )[0]
            brand_id = getattr(record, "brand_id", None)
            if brand_id is not None:
                brand = await session.get(Brand, brand_id)
                if brand is not None and brand.is_validated and brand.is_active:
                    public.brand_name = brand.name
                    public.brand_slug = brand.slug
            return public

        read.__name__ = "get_one_product"
        return read

    def generate_read_multi_endpoint(self) -> Callable[..., Any]:
        """Override: public listing shows only products with storefront content."""

        async def read_multi(
            session: SessionDep,
            skip: Annotated[int, Query(ge=0)] = 0,
            limit: Annotated[int, Query(ge=1, le=500)] = 100,
            order_by: str | None = None,
            include_archived: bool = False,
            status: str | None = None,
            search: str | None = None,
            sort: str | None = None,
            sale_mode: Annotated[
                SaleMode | None,
                Query(
                    description=(
                        "Admin only: direct sale or sold on quote, as the "
                        "storefront applies it (a variant follows its parent)"
                    )
                ),
            ] = None,
            content: Annotated[
                list[str] | None,
                Query(
                    description=(
                        "Admin only: content filters, combined — ai_draft (an "
                        "AI draft waits for review), no_long_text, raw_title "
                        "(supplier title as it came), no_icecat"
                    )
                ),
            ] = None,
            current_user: CurrentUser | None = Depends(get_current_user_optional),
        ) -> Any:
            await self._check_auth(session, "read", current_user)

            is_admin = current_user is not None and current_user.is_superuser
            statement = None
            if not is_admin:
                statement = select(Product).where(
                    col(Product.is_active).is_(True),
                    col(Product.is_admin_active).is_(True),
                    col(Product.parent_product_id).is_(None),
                    content_ready_condition(),
                    *publication_conditions(),
                )
            else:
                conditions: list[Any] = []
                if status == "active":
                    conditions.append(col(Product.is_active).is_(True))
                elif status == "enriched":
                    conditions.append(col(Product.is_enriched).is_(True))
                elif status == "inactive":
                    conditions.append(col(Product.is_active).is_(False))
                elif status == "hidden":
                    # Active but not on the storefront, whatever the reason
                    # (no content yet, draft, no computable price…): the
                    # « Vitrine » column says which (storefront_blockers).
                    conditions.append(col(Product.is_active).is_(True))
                    currencies = await known_currencies(session)
                    conditions.append(
                        not_(
                            storefront_ready_condition(currencies)
                            if currencies is not None
                            else storefront_visible_condition()
                        )
                    )
                elif status == "draft":
                    conditions.append(col(Product.is_draft).is_(True))
                if sale_mode is not None:
                    # The mode the storefront applies: a variant inherits
                    # « on quote » from its parent, a parent whose active
                    # variants are all on quote is on quote too.
                    on_quote = quote_condition()
                    conditions.append(
                        on_quote if sale_mode is SaleMode.QUOTE else not_(on_quote)
                    )
                for name in content or []:
                    condition = content_condition(name)
                    if condition is not None:
                        conditions.append(condition)
                term = (search or "").strip()
                if term:
                    pattern = f"%{term}%"
                    conditions.append(
                        col(Product.name).ilike(pattern)
                        | col(Product.supplier_sku).ilike(pattern)
                        | col(Product.vendor_part_number).ilike(pattern)
                    )
                sort_expression = ADMIN_SORTS.get(sort or "")
                if sort_expression is not None:
                    # Admin sorts (price, cost, margin): explicit ordering,
                    # products without the figure last.
                    statement = await self.crud.read_multi_statement(
                        session,
                        include_archived=include_archived,
                        filter=and_(*conditions) if conditions else None,
                        order_by=(sort_expression, col(Product.created_at)),
                    )
                elif conditions:
                    statement = (
                        select(Product)
                        .where(*conditions)
                        .order_by(col(Product.created_at))
                    )

            result = await self.crud.read_multi(
                session,
                statement=statement,
                skip=skip,
                limit=limit,
                filter=None,
                order_by=order_by,
                include_archived=include_archived,
                user=current_user,
            )
            published = await publish_with_availability(
                session,
                result["data"],
                customer=STAFF if is_admin else current_user,
            )
            if is_admin:
                blockers = await storefront_blockers(
                    session, cast(list[Product], result["data"])
                )
                for public in published:
                    public.storefront_blockers = blockers.get(public.id, [])
            return ProductsPublic(data=published, count=result["count"])

        read_multi.__name__ = "get_multiple_products"
        return read_multi


class Auth:
    """Represents auth."""

    read: bool = False
    create: bool = True
    update: bool = True
    delete: bool = True
    read_superuser = False  # public catalogue
    create_superuser: bool = True
    update_superuser: bool = True
    delete_superuser: bool = True


router = ProductRouter(
    name="product",
    tags=["product"],
    crud=crud_product,
    schema_public=ProductPublic,
    schema_publics=ProductsPublic,
    schema_create=ProductCreate,
    schema_update=ProductUpdate,
    auth=Auth(),
    auto=True,
)
