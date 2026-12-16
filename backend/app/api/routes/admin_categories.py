"""Back-office des catégories (A17 + A12).

GET   /admin/categories               — toutes les catégories, fusionnées comprises,
                                        avec le nombre de produits, dans l'ordre
                                        de l'arbre (parents puis enfants)
POST  /admin/categories               — créer une catégorie (sous un parent ou non),
                                        ou un miroir (``mirror_of_id``)
PATCH /admin/categories/{id}          — titre vitrine, description, image, activation,
                                        parent, marge par défaut
POST  /admin/categories/{id}/merge    — fusionner dans une autre catégorie
DELETE /admin/categories/{id}         — supprimer une catégorie que rien n'utilise

Hiérarchie (« Réseau > WiFi > Point d'accès WiFi ») : ``parent_id``. Une
sous-catégorie hérite des valeurs par défaut que sa branche ne fixe pas (TVA,
douane, marge) — ``inherited_*`` les donne telles qu'en vigueur, avec la
catégorie d'où elles viennent — et la vitrine liste une catégorie avec les
produits de ses descendantes.

Les catégories naissent de la synchronisation fournisseur (``get_or_create_by_name``
sur la sous-catégorie Ingram) : leur ``name`` est la clé de rapprochement et ne se
renomme pas. Ce que l'admin personnalise vit à côté — ``display_name`` pour le
titre vitrine (résolu par ``CategoryPublic.title``), ``description`` et
``image_url`` que la sync ne touche jamais. Le taux de TVA et le taux de douane
par défaut ont déjà leurs endpoints dans ``admin_tax_rates.py``.

Un **miroir** (``mirror_of_id``) est une entrée de menu rangée sous son propre
parent qui mène à une catégorie principale rangée ailleurs (« Composants ›
SSD interne » → « Stockage › SSD interne »). Il ne porte ni produit, ni
sous-catégorie, ni valeur par défaut, ni description : seulement son titre.
Il se crée comme miroir (la cible ne se change plus ensuite) et se supprime
librement ; sa catégorie principale ne se supprime pas tant qu'il existe.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlalchemy import String, func
from sqlalchemy import cast as sa_cast
from sqlalchemy import update as sa_update
from sqlmodel import col, select

from app.api.deps import CurrentSuperUser, SessionDep
from app.core.content_i18n import (
    CATEGORY_FIELDS,
    clean_translations,
    translation_status,
)
from app.core.errors import AppError
from app.features.base.page import Page
from app.features.blog.models import BlogPost
from app.features.content.models import HomepageBlock, HomepageBlockItem
from app.features.discount.models import Discount
from app.features.integrations.models.supplier import Supplier
from app.features.integrations.models.supplier_category_mapping import (
    SupplierCategoryMapping,
)
from app.features.integrations.services.category_mapping import retarget_after_merge
from app.features.product.crud.category import crud_category
from app.features.product.models.category import Category
from app.features.product.models.product import Product
from app.features.product.models.product_link import CategoryLink
from app.features.product.models.spec_definition import SpecDefinition
from app.features.product.services.category_tree import (
    InheritedDefaults,
    Tree,
    build_tree,
    depth_of,
    descendant_ids,
    inherited_defaults,
    load_tree,
    path_titles,
)
from app.features.product.services.category_update import (
    apply_category_update,
    check_category_parent,
    check_merged_tree,
    check_mirror,
)
from app.features.product.services.related import (
    suggested_categories_map,
)
from app.features.product.services.spec_projection import retarget_spec_definitions
from app.tasks.pricing_tasks import schedule_price_refresh

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/admin/categories", tags=["admin-categories"])


class AdminCategoryItem(BaseModel):
    """Une catégorie vue du back-office."""

    id: uuid.UUID
    name: str
    display_name: str | None
    title: str
    description: str | None
    image_url: str | None
    is_active: bool
    default_tax_rate_id: uuid.UUID | None
    default_customs_rate_pct: Decimal | None
    default_margin_rate_pct: Decimal | None = None
    merged_into_id: uuid.UUID | None
    merged_into_name: str | None = None
    #: A mirror: the main category it leads to and that one's path
    #: (« Stockage › SSD interne »). ``mirror_count``: how many mirrors lead
    #: to this category.
    mirror_of_id: uuid.UUID | None = None
    mirror_of_path: list[str] = Field(default_factory=list)
    mirror_count: int = 0
    product_count: int = 0
    #: Hierarchy: the parent, the titles from the root down to this one
    #: (« Réseau › WiFi › Point d'accès »), the level (0 = root) and how
    #: many categories sit directly below.
    parent_id: uuid.UUID | None = None
    parent_name: str | None = None
    path: list[str] = Field(default_factory=list)
    depth: int = 0
    children_count: int = 0
    #: Defaults in force (own value, else the nearest ancestor's), and the
    #: title of the ancestor they come from (None = own value or nothing).
    inherited_tax_rate_id: uuid.UUID | None = None
    inherited_tax_rate_from: str | None = None
    inherited_customs_rate_pct: Decimal | None = None
    inherited_customs_rate_from: str | None = None
    inherited_margin_rate_pct: Decimal | None = None
    inherited_margin_rate_from: str | None = None
    #: Translated display_name / description per language (R9 / T3).
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    translation_status: dict[str, str] = Field(default_factory=dict)
    #: Categories suggested from this one's products (R9 / T7), in order.
    suggested_category_ids: list[uuid.UUID] = Field(default_factory=list)
    #: Supplier categories mapped to this one (« Ingram : Computers / Notebooks »),
    #: from the per-supplier mapping rules (Suppliers → Categories).
    supplier_sources: list[str] = Field(default_factory=list)


class AdminCategoriesPublic(Page[AdminCategoryItem]):
    """Liste complète (pas de pagination : quelques dizaines de lignes)."""


class AdminCategoryUpdate(BaseModel):
    """Champs personnalisables. ``name`` n'en fait pas partie : c'est la clé
    de rapprochement de la sync. Pour renommer côté vitrine, ``display_name``."""

    display_name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    image_url: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None
    #: Marge par défaut des articles de la catégorie (None = celle de la
    #: catégorie parente, sinon du groupe tarifaire). Un article peut la surcharger.
    default_margin_rate_pct: Decimal | None = Field(default=None, ge=0)
    #: Catégorie parente (None = catégorie de premier niveau).
    parent_id: uuid.UUID | None = None
    #: Traductions du titre vitrine et de la description (R9 / T3).
    translations: dict[str, dict[str, Any]] | None = None
    #: Catégories à proposer depuis les articles de celle-ci (R9 / T7).
    suggested_category_ids: list[uuid.UUID] | None = None


class MergeBody(BaseModel):
    """Cible d'une fusion."""

    target_id: uuid.UUID


class MergeResult(BaseModel):
    """Bilan d'une fusion."""

    source: AdminCategoryItem
    target: AdminCategoryItem
    moved_products: int
    moved_discounts: int


def _origin_title(tree: Tree, origin: uuid.UUID | None, own: uuid.UUID) -> str | None:
    """Title of the ancestor a default comes from (None when it is the
    category's own or nothing is set)."""
    if origin is None or origin == own or origin not in tree:
        return None
    return tree[origin].title


def _to_item(
    category: Category,
    *,
    product_count: int,
    merged_into_name: str | None,
    suggested: list[uuid.UUID] | None = None,
    supplier_sources: list[str] | None = None,
    tree: Tree | None = None,
    children_count: int = 0,
) -> AdminCategoryItem:
    tree = tree if tree is not None else build_tree([category])
    mirror = category.mirror_of_id is not None
    # A mirror inherits nothing: no product is ever filed in it.
    effective = InheritedDefaults() if mirror else inherited_defaults(tree, category.id)
    parent = tree.get(category.parent_id) if category.parent_id else None
    return AdminCategoryItem(
        id=category.id,
        name=category.name,
        display_name=category.display_name,
        title=category.display_name or category.name,
        description=category.description,
        image_url=category.image_url,
        is_active=category.is_active,
        default_tax_rate_id=category.default_tax_rate_id,
        default_customs_rate_pct=category.default_customs_rate_pct,
        default_margin_rate_pct=category.default_margin_rate_pct,
        merged_into_id=category.merged_into_id,
        merged_into_name=merged_into_name,
        mirror_of_id=category.mirror_of_id,
        mirror_of_path=(
            path_titles(tree, category.mirror_of_id)
            if category.mirror_of_id in tree
            else []
        ),
        mirror_count=sum(
            1
            for node in tree.values()
            if node.mirror_of_id == category.id and node.merged_into_id is None
        ),
        product_count=product_count,
        translations=dict(category.translations or {}),
        translation_status=translation_status(
            category.translations,
            {f: getattr(category, f, None) for f in CATEGORY_FIELDS},
            CATEGORY_FIELDS,
        ),
        suggested_category_ids=list(suggested or []),
        supplier_sources=list(supplier_sources or []),
        parent_id=category.parent_id,
        parent_name=parent.title if parent else None,
        path=path_titles(tree, category.id),
        depth=depth_of(tree, category.id),
        children_count=children_count,
        inherited_tax_rate_id=effective.tax_rate_id,
        inherited_tax_rate_from=_origin_title(
            tree, effective.tax_rate_from, category.id
        ),
        inherited_customs_rate_pct=effective.customs_rate_pct,
        inherited_customs_rate_from=_origin_title(
            tree, effective.customs_rate_from, category.id
        ),
        inherited_margin_rate_pct=effective.margin_rate_pct,
        inherited_margin_rate_from=_origin_title(
            tree, effective.margin_rate_from, category.id
        ),
    )


def _children_counts(tree: Tree) -> dict[uuid.UUID, int]:
    counts: dict[uuid.UUID, int] = {}
    for node in tree.values():
        if node.parent_id is not None and not node.merged_into_id:
            counts[node.parent_id] = counts.get(node.parent_id, 0) + 1
    return counts


#: Kept under its old name (the create route and the tests use it).
_check_parent = check_category_parent


async def supplier_sources_map(
    session: SessionDep, category_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Per category, the supplier couples whose mapping rule targets it."""
    if not category_ids:
        return {}
    rows = (
        await session.exec(
            select(
                col(SupplierCategoryMapping.category_id),
                col(Supplier.name),
                col(SupplierCategoryMapping.source_category),
                col(SupplierCategoryMapping.source_subcategory),
            )
            .join(
                Supplier, col(Supplier.id) == col(SupplierCategoryMapping.supplier_id)
            )
            .where(col(SupplierCategoryMapping.category_id).in_(category_ids))
            .order_by(
                col(Supplier.name),
                col(SupplierCategoryMapping.source_category),
                col(SupplierCategoryMapping.source_subcategory),
            )
        )
    ).all()
    out: dict[uuid.UUID, list[str]] = {}
    for category_id, supplier_name, source_category, source_subcategory in rows:
        if category_id is None:
            continue
        couple = " / ".join(p for p in (source_category, source_subcategory) if p)
        out.setdefault(category_id, []).append(f"{supplier_name} : {couple}")
    return out


async def _load(session: SessionDep, category_id: uuid.UUID) -> Category:
    category = await session.get(Category, category_id)
    if category is None:
        raise AppError(
            code="category.not_found",
            status_code=404,
            message="Unknown category.",
            details={"category_id": str(category_id)},
        )
    return category


async def _product_count(session: SessionDep, category_id: uuid.UUID) -> int:
    stmt = (
        select(func.count())
        .select_from(Product)
        .where(Product.category_id == category_id)
    )
    return int((await session.exec(stmt)).one())


async def _item_for(session: SessionDep, category: Category) -> AdminCategoryItem:
    merged_name: str | None = None
    if category.merged_into_id is not None:
        target = await session.get(Category, category.merged_into_id)
        merged_name = target.name if target is not None else None
    suggested = await suggested_categories_map(session, [category.id])
    sources = await supplier_sources_map(session, [category.id])
    tree = await load_tree(session)
    return _to_item(
        category,
        product_count=await _product_count(session, category.id),
        merged_into_name=merged_name,
        suggested=suggested.get(category.id),
        supplier_sources=sources.get(category.id),
        tree=tree,
        children_count=_children_counts(tree).get(category.id, 0),
    )


@router.get("", response_model=AdminCategoriesPublic)
async def list_categories(
    session: SessionDep, _current_user: CurrentSuperUser
) -> AdminCategoriesPublic:
    """Toutes les catégories, y compris inactives et fusionnées."""
    categories = list(
        (await session.exec(select(Category).order_by(col(Category.name)))).all()
    )
    counts_stmt = select(col(Product.category_id), func.count()).group_by(
        col(Product.category_id)
    )
    counts = {row[0]: int(row[1]) for row in await session.exec(counts_stmt)}
    names = {c.id: c.name for c in categories}
    suggested = await suggested_categories_map(session, [c.id for c in categories])
    sources = await supplier_sources_map(session, [c.id for c in categories])
    tree = build_tree(categories)
    children = _children_counts(tree)

    data = [
        _to_item(
            c,
            product_count=counts.get(c.id, 0),
            merged_into_name=names.get(c.merged_into_id) if c.merged_into_id else None,
            suggested=suggested.get(c.id),
            supplier_sources=sources.get(c.id),
            tree=tree,
            children_count=children.get(c.id, 0),
        )
        for c in categories
    ]
    # Tree order: a parent, then its children (« Réseau », « Réseau › WiFi »…).
    data.sort(key=lambda item: [p.casefold() for p in item.path])
    return AdminCategoriesPublic(data=data, count=len(data))


class AdminCategoryCreate(BaseModel):
    """Une catégorie créée à la main (le nom devient sa clé de rapprochement)."""

    name: str = Field(min_length=1, max_length=100)
    display_name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    #: Catégorie parente (« Réseau » pour « WiFi »), None = premier niveau.
    parent_id: uuid.UUID | None = None
    #: Crée un miroir de cette catégorie principale, rangé sous ``parent_id``
    #: (obligatoire). ``name`` est alors ignoré : le miroir prend celui de sa
    #: cible, que la synchronisation ne lui fait jamais correspondre.
    mirror_of_id: uuid.UUID | None = None


@router.post("", response_model=AdminCategoryItem, status_code=201)
async def create_category(
    payload: AdminCategoryCreate,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> AdminCategoryItem:
    """Créer une catégorie (cible d'un mappage fournisseur, rayon manuel…).

    Le nom est unique sans tenir compte de la casse, catégories fusionnées ou
    inactives comprises : la synchronisation les résout par leur nom.
    """
    display = (payload.display_name or "").strip()
    if payload.mirror_of_id is not None:
        category = await _new_mirror(session, payload, display)
    else:
        name = " ".join(payload.name.split())
        existing = await crud_category.get_by_name_ilike_any(session, name)
        if existing is not None:
            raise AppError(
                code="category.name.conflict",
                status_code=409,
                message="A category with this name already exists.",
                details={"category_id": str(existing.id)},
            )
        if payload.parent_id is not None:
            _check_parent(await load_tree(session), None, payload.parent_id)
        category = Category(
            name=name,
            display_name=display if display and display != name else None,
            description=payload.description,
            parent_id=payload.parent_id,
            is_active=True,
            is_admin_active=True,
        )
    category.created_by_id = current_user.id
    session.add(category)
    await session.commit()
    await session.refresh(category)
    logger.info(
        "Admin created category %s (%s) mirror_of=%s",
        category.id,
        category.name,
        category.mirror_of_id,
    )
    return await _item_for(session, category)


async def _new_mirror(
    session: SessionDep, payload: AdminCategoryCreate, display: str
) -> Category:
    """A mirror of ``payload.mirror_of_id`` under ``payload.parent_id``.

    It carries its target's name (never matched by the supplier sync, which
    skips mirrors) and, without a title of its own, its target's title and
    translated titles, which the admin may then change."""
    assert payload.mirror_of_id is not None
    check_mirror(
        await load_tree(session), None, payload.parent_id, payload.mirror_of_id
    )
    target = await _load(session, payload.mirror_of_id)
    if display:
        display_name: str | None = display if display != target.name else None
        translations: dict[str, dict[str, Any]] = {}
    else:
        display_name = target.display_name
        translations = {
            lang: {"display_name": values["display_name"]}
            for lang, values in (target.translations or {}).items()
            if isinstance(values, dict) and values.get("display_name")
        }
    if translations:
        translations = clean_translations(
            translations,
            previous=None,
            source_values={"display_name": display_name or target.name},
            fields=CATEGORY_FIELDS,
        )
    return Category(
        name=target.name,
        display_name=display_name,
        translations=translations,
        parent_id=payload.parent_id,
        mirror_of_id=target.id,
        is_active=True,
        is_admin_active=True,
    )


@router.patch("/{category_id}", response_model=AdminCategoryItem)
async def update_category(
    category_id: uuid.UUID,
    payload: AdminCategoryUpdate,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> AdminCategoryItem:
    """Personnaliser une catégorie sans toucher à sa clé de rapprochement."""
    category = await _load(session, category_id)
    # The same path as an accepted AI draft (``category_update``).
    await apply_category_update(
        session, category, payload.model_dump(exclude_unset=True), current_user.id
    )
    return await _item_for(session, category)


@router.post("/{category_id}/merge", response_model=MergeResult)
async def merge_category(
    category_id: uuid.UUID,
    payload: MergeBody,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> MergeResult:
    """Fusionner ``category_id`` dans ``target_id``.

    Les produits et les remises ciblant la source passent sur la cible ; la
    source reste en base, inactive, avec ``merged_into_id`` posé, pour que la
    prochaine synchronisation continue de résoudre son nom vers la cible au
    lieu de la recréer. Les produits sans taux de douane propre héritent dès
    lors de celui de la cible.
    """
    if payload.target_id == category_id:
        raise AppError(
            code="category.merge.self",
            status_code=400,
            message="A category cannot be merged into itself.",
            details={"category_id": str(category_id)},
        )
    source = await _load(session, category_id)
    target = await _load(session, payload.target_id)
    if source.mirror_of_id is not None or target.mirror_of_id is not None:
        raise AppError(
            code="category.merge.mirror",
            status_code=409,
            message="A mirror cannot be merged nor receive a merge: delete it instead.",
            details={"category_id": str(category_id), "target_id": str(target.id)},
        )

    if source.merged_into_id is not None:
        raise AppError(
            code="category.merged",
            status_code=409,
            message="This category was merged: it cannot be reactivated.",
            details={
                "category_id": str(category_id),
                "merged_into_id": str(source.merged_into_id),
            },
        )
    if target.merged_into_id is not None or not target.is_active:
        raise AppError(
            code="category.merge.target_unavailable",
            status_code=409,
            message="The target category is inactive or was itself merged.",
            details={"target_id": str(payload.target_id)},
        )
    tree = await load_tree(session)
    if payload.target_id in descendant_ids(tree, category_id):
        raise AppError(
            code="category.merge.target_below_source",
            status_code=409,
            message=(
                "The target category is a subcategory of the source: move it elsewhere first."
            ),
            details={"target_id": str(payload.target_id)},
        )
    # The source's children move under the target and its mirrors lead to
    # the target: neither may leave a duplicate entry nor a loop.
    check_merged_tree(tree, category_id, payload.target_id)

    admin_id = current_user.id
    source_id, target_id = source.id, target.id

    # The source's sub-categories move under the target.
    moved_children = (
        await session.exec(
            sa_update(Category)
            .where(col(Category.parent_id) == source_id)
            .values(parent_id=target_id)
        )
    ).rowcount

    await session.exec(
        sa_update(Category)
        .where(col(Category.mirror_of_id) == source_id)
        .values(mirror_of_id=target_id)
    )

    moved_products = (
        await session.exec(
            sa_update(Product)
            .where(col(Product.category_id) == source_id)
            .values(category_id=target_id)
        )
    ).rowcount
    moved_discounts = (
        await session.exec(
            sa_update(Discount)
            .where(col(Discount.category_id) == source_id)
            .values(category_id=target_id)
        )
    ).rowcount

    # Supplier category rules aiming at the source now aim at the target,
    # and so do the characteristics scoped to it.
    await retarget_after_merge(session, source_id, target_id)
    await retarget_spec_definitions(session, source_id, target_id)
    source.is_active = False
    source.merged_into_id = target_id
    source.modify_by_id = admin_id
    session.add(source)
    await session.commit()
    await session.refresh(source)
    await session.refresh(target)
    if moved_products:
        # Moved products now inherit the target's margin / customs / tax.
        await schedule_price_refresh(reason="category_merge", category_id=target_id)

    logger.info(
        "Category merged: source=%s target=%s products=%s discounts=%s "
        "children=%s admin=%s",
        source_id,
        target_id,
        moved_products,
        moved_discounts,
        moved_children,
        admin_id,
    )
    return MergeResult(
        source=await _item_for(session, source),
        target=await _item_for(session, target),
        moved_products=int(moved_products),
        moved_discounts=int(moved_discounts),
    )


async def category_usage(session: SessionDep, category: Category) -> dict[str, int]:
    """What still hangs on a category, by kind (only the kinds in use).

    Anything listed here would be lost, orphaned or silently widened by a
    deletion: the products and sub-categories, the categories merged into it
    (their supplier names resolve to it), the supplier rules and discounts
    aiming at it, the characteristics scoped to it (an emptied scope means
    « every category »), the other categories suggesting it, the blog
    articles filed in it, and the home page tiles and « category »
    collections showing it. Its own suggestions go with it.
    """
    category_id = category.id

    async def count(model: Any, column: Any) -> int:
        stmt = select(func.count()).select_from(model).where(column == category_id)
        return int((await session.exec(stmt)).one())

    usage = {
        "products": await count(Product, col(Product.category_id)),
        "subcategories": await count(Category, col(Category.parent_id)),
        "mirrors": await count(Category, col(Category.mirror_of_id)),
        "merged_categories": await count(Category, col(Category.merged_into_id)),
        "supplier_rules": await count(
            SupplierCategoryMapping, col(SupplierCategoryMapping.category_id)
        ),
        "discounts": await count(Discount, col(Discount.category_id)),
        "homepage_items": await count(
            HomepageBlockItem, col(HomepageBlockItem.category_id)
        ),
        # A « collection » section keeps its category in its JSON config.
        "homepage_sections": int(
            (
                await session.exec(
                    select(func.count())
                    .select_from(HomepageBlock)
                    .where(
                        col(HomepageBlock.config)["category_id"].astext
                        == str(category_id)
                    )
                )
            ).one()
        ),
        "suggested_by": await count(
            CategoryLink, col(CategoryLink.suggested_category_id)
        ),
        "blog_posts": await count(BlogPost, col(BlogPost.category_id)),
        "spec_definitions": int(
            (
                await session.exec(
                    select(func.count())
                    .select_from(SpecDefinition)
                    .where(
                        sa_cast(col(SpecDefinition.category_ids), String).contains(
                            str(category_id)
                        )
                    )
                )
            ).one()
        ),
    }
    return {kind: n for kind, n in usage.items() if n}


@router.delete("/{category_id}", status_code=204)
async def delete_category(
    category_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> Response:
    """Supprimer une catégorie que rien n'utilise (créée par erreur, mal nommée).

    Refusée tant qu'un produit, une sous-catégorie, un miroir, une règle fournisseur, une
    remise, une caractéristique, une suggestion d'une autre catégorie, un
    article de blog ou une section d'accueil s'y rattache, et pour
    une catégorie fusionnée : sa ligne est ce qui envoie encore son nom
    fournisseur vers la cible. Si un fournisseur envoie de nouveau ce nom, la
    synchronisation recrée la catégorie.
    """
    category = await _load(session, category_id)
    if category.merged_into_id is not None:
        raise AppError(
            code="category.delete.merged",
            status_code=409,
            message=(
                "This category was merged: it stays so that its supplier name "
                "keeps leading to the target."
            ),
            details={
                "category_id": str(category_id),
                "merged_into_id": str(category.merged_into_id),
            },
        )
    usage = await category_usage(session, category)
    if usage:
        raise AppError(
            code="category.delete.in_use",
            status_code=409,
            message=(
                "This category is still in use (products, subcategories, mirrors, "
                "merged categories, supplier rules, discounts, characteristics, "
                "suggestions, blog articles or home page): empty it or merge it "
                "into another one."
            ),
            details={"category_id": str(category_id), "usage": usage},
        )
    name, admin_id = category.name, current_user.id
    await session.delete(category)
    await session.commit()
    logger.info("Admin deleted category %s (%s) admin=%s", category_id, name, admin_id)
    return Response(status_code=204)
