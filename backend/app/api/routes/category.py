import datetime
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel
from sqlmodel import col, func, select

from app.api.base_router import BaseRouter, Routes
from app.api.deps import CurrentUser, SessionDep, get_current_user_optional
from app.core.content_i18n import CATEGORY_FIELDS, localize_all
from app.core.errors import AppError
from app.core.i18n import request_locale
from app.features.base.crud import RecordNotFoundError
from app.features.media.service import alts_for_urls
from app.features.product.crud.category import CategoryCrud, crud_category
from app.features.product.crud.product import crud_product
from app.features.product.models.category import (
    CategoriesPublic,
    Category,
    CategoryCreate,
    CategoryPublic,
    CategoryUpdate,
)
from app.features.product.models.product import Product
from app.features.product.services.category_guard import ensure_not_mirror


async def _fill_image_alts(
    session: SessionDep, publics: list[CategoryPublic], *, localized: bool
) -> None:
    """The alt text of each tile image taken from the media library (in the
    visitor's language when it was translated, lot 6)."""
    alts = await alts_for_urls(
        session,
        (p.image_url for p in publics),
        request_locale() if localized else None,
    )
    for public in publics:
        if public.image_url:
            public.image_alt = alts.get(public.image_url)


class CategoryRouter(
    BaseRouter[
        Category,
        CategoryCreate,
        CategoryUpdate,
        CategoryPublic,
        CategoriesPublic,
        CategoryCrud,
    ]
):
    """Represents category router."""

    async def check_write(
        self, session: SessionDep, data: Any, id: uuid.UUID | None = None
    ) -> None:
        """The generated writes skip the back-office guards: they never touch
        a mirror nor file a category under one."""
        if id is not None:
            await ensure_not_mirror(session, id)
        await ensure_not_mirror(
            session, getattr(data, "parent_id", None), field="parent_id"
        )

    def generate_read_multi_endpoint(self) -> Callable[..., Any]:
        """Override: a visitor reads the categories in their language (R9 / T3)."""

        async def read_multi(
            session: SessionDep,
            skip: Annotated[int, Query(ge=0)] = 0,
            limit: Annotated[int, Query(ge=1, le=500)] = 100,
            order_by: str | None = None,
            include_archived: bool = False,
            current_user: CurrentUser | None = Depends(get_current_user_optional),
        ) -> CategoriesPublic:
            await self._check_auth(session, "read", current_user)
            result = await self.crud.read_multi(
                session,
                skip=skip,
                limit=limit,
                filter=None,
                order_by=order_by,
                include_archived=include_archived,
                user=current_user,
            )
            publics = [CategoryPublic.model_validate(c) for c in result["data"]]
            localized = current_user is None or not current_user.is_superuser
            if localized:
                localize_all(publics, CATEGORY_FIELDS)
            await _fill_image_alts(session, publics, localized=localized)
            return CategoriesPublic(data=publics, count=result["count"])

        read_multi.__name__ = "get_multiple_categorys"
        return read_multi

    def generate_read_endpoint(self) -> Callable[..., Any]:
        """Override: a visitor reads a category in their language (R9 / T3)."""

        async def read(
            session: SessionDep,
            id: uuid.UUID,
            current_user: CurrentUser | None = Depends(get_current_user_optional),
        ) -> CategoryPublic:
            await self._check_auth(session, "read", current_user)
            try:
                record = await self.crud.read(session, id=id, user=current_user)
            except RecordNotFoundError:
                raise AppError(
                    code="resource.not_found",
                    status_code=404,
                    message="Item not found.",
                    details={"resource": self.resource_name, "id": str(id)},
                )
            public = CategoryPublic.model_validate(record)
            localized = current_user is None or not current_user.is_superuser
            if localized:
                localize_all([public], CATEGORY_FIELDS)
            await _fill_image_alts(session, [public], localized=localized)
            return public

        read.__name__ = "get_one_category"
        return read


class CategorySitemapEntry(BaseModel):
    """One catalogue category page (``/catalogue?cat=<id>``) for the
    storefront's ``sitemap.xml``."""

    id: uuid.UUID
    #: The later of the category's own change and its products' last change
    #: (the page lists them); None when neither is known.
    modify_at: datetime.datetime | None = None


async def category_sitemap(session: SessionDep) -> list[CategorySitemapEntry]:
    """The category pages search engines should know.

    A category the storefront offers (active, switched on by the admin, not
    merged into another — the rule of the storefront's category filter) and
    whose page lists at least one product: one of the storefront's products
    sits in it or in a category below it (the catalogue lists a category with
    its descendants' products). An empty category page is not worth indexing.

    Only the category's own flags count, not its ancestors': the storefront
    lifts a shown category whose parent is hidden to the first level of its
    tree (``categoryChildren`` / ``pickCategoryTiles``), so that page is
    reachable from the navigation and belongs here.

    A mirror is never listed: its link is its main category's page. Its
    parent's page lists the main category's products, so they count for the
    parent and its ancestors.
    """
    # The whole tree is a few dozen rows: read at once, walked in memory.
    categories = (await session.exec(select(Category))).all()
    # Latest change of the storefront's products, per category holding them.
    product_rows = (
        await session.exec(
            select(Product.category_id, func.max(Product.modify_at))
            .where(
                col(Product.category_id).is_not(None),
                *crud_product.storefront_conditions(),
            )
            .group_by(col(Product.category_id))
        )
    ).all()
    # The pages listing a category's products: its parent's, and each of
    # its mirrors' (a mirror stands in its own parent's list), then upwards.
    shown_by: dict[uuid.UUID, list[uuid.UUID]] = {}
    for c in categories:
        if c.parent_id is not None:
            shown_by.setdefault(c.id, []).append(c.parent_id)
        if c.mirror_of_id is not None:
            shown_by.setdefault(c.mirror_of_id, []).append(c.id)
    has_products: set[uuid.UUID] = set()
    latest: dict[uuid.UUID, datetime.datetime] = {}
    for category_id, last_change in product_rows:
        if category_id is None:
            continue
        # Up the chain: a product makes every ancestor's page non-empty too.
        # Each category is visited once, so a loop a bug wrote ends.
        frontier: list[uuid.UUID] = [category_id]
        seen: set[uuid.UUID] = {category_id}
        while frontier:
            current = frontier.pop()
            has_products.add(current)
            if last_change is not None and (
                current not in latest or last_change > latest[current]
            ):
                latest[current] = last_change
            for above in shown_by.get(current, []):
                if above not in seen:
                    seen.add(above)
                    frontier.append(above)
    entries: list[CategorySitemapEntry] = []
    for category in categories:
        if not (category.is_active and category.is_admin_active):
            continue
        if category.merged_into_id is not None or category.id not in has_products:
            continue
        if category.mirror_of_id is not None:
            continue
        stamps = [
            d for d in (category.modify_at, latest.get(category.id)) if d is not None
        ]
        entries.append(
            CategorySitemapEntry(
                id=category.id, modify_at=max(stamps) if stamps else None
            )
        )
    entries.sort(key=lambda e: str(e.id))
    return entries


class Auth:
    """Represents auth."""

    read = False  # Lecture publique des catégories
    create = True  # Création réservée aux admins
    update = True  # Modification réservée aux admins
    delete = True  # Suppression réservée aux admins
    read_superuser = False  # public catalogue
    create_superuser = True
    update_superuser = True
    delete_superuser = True


router = CategoryRouter(
    name="category",
    tags=["category"],
    crud=crud_category,
    schema_public=CategoryPublic,
    schema_publics=CategoriesPublic,
    schema_create=CategoryCreate,
    schema_update=CategoryUpdate,
    auth=Auth(),
    # Before ``/{id}``: « sitemap » is never read as a category id.
    routes_before=[
        Routes(
            path="/sitemap",
            endpoint=category_sitemap,
            methods=["GET"],
            tags=["category"],
            response_model=list[CategorySitemapEntry],
        )
    ],
    auto=True,
)
