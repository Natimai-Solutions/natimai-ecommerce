import uuid
from collections.abc import Callable
from typing import Annotated, Any, cast

from fastapi import Depends, Query
from pydantic import WithJsonSchema
from sqlalchemy import and_
from sqlmodel import col, not_, select

from app.api.base_router import BaseRouter, ListQuery
from app.api.deps import CurrentUser, SessionDep, get_current_user_optional
from app.api.pagination import order_by_not_allowed
from app.api.policy import PUBLIC, Policy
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
            query: Annotated[ListQuery, Depends(self.list_query())],
            status: str | None = None,
            search: str | None = None,
            sort: Annotated[
                str | None,
                Query(
                    description=(
                        "Admin only: a price, cost or margin order (products "
                        "without the figure last)"
                    )
                ),
                WithJsonSchema({"type": "string", "enum": sorted(ADMIN_SORTS)}),
            ] = None,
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
            sort_expression = ADMIN_SORTS.get(sort) if sort else None
            if sort and sort_expression is None:
                raise order_by_not_allowed(sort, ADMIN_SORTS)
            # Checked for every caller, even when an admin sort replaces it.
            order = self.list_order(query.sort_by, descending=query.descending)
            # The admin sorts (price, cost, margin) are the back office's: a
            # visitor never orders the catalogue by cost or margin.
            is_admin = current_user is not None and current_user.is_superuser
            if is_admin and sort_expression is not None:
                order = [
                    sort_expression,
                    col(Product.created_at),
                    col(Product.id),
                ]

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
                if conditions and sort_expression is None:
                    # A filtered list looks at every product, archived ones
                    # included (the status filter says which).
                    statement = select(Product).where(*conditions)
                else:
                    statement = await self.crud.read_multi_statement(
                        session,
                        include_archived=query.include_archived
                        and self.policy.may_include_archived(current_user),
                        filter=and_(*conditions) if conditions else None,
                    )
            statement = statement.order_by(None).order_by(*order)

            result = await self.crud.read_multi(
                session,
                statement=statement,
                skip=query.page.skip,
                limit=query.page.limit,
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


# Public catalogue; writes are the back office's.
router = ProductRouter(
    name="product",
    tags=["product"],
    crud=crud_product,
    schema_public=ProductPublic,
    schema_publics=ProductsPublic,
    schema_create=ProductCreate,
    schema_update=ProductUpdate,
    policy=Policy(read=PUBLIC),
    sortable_fields={
        "name": Product.name,
        "created_at": Product.created_at,
        "modify_at": Product.modify_at,
    },
    auto=True,
)
