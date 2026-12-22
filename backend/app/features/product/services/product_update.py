"""Saving an admin edit of a product, the one path every manual write takes.

The ``PUT /admin/products/{id}`` route and the acceptance of an AI draft
(:mod:`app.features.ai_writing.apply`) both go through
:func:`apply_product_update`: every content field written is locked against
the supplier sync and Icecat (``merge_locks``), the long description is
cleaned (``clean_html``, the same allow-list as the brands and the blog), the
translations are stamped, a variant's derived price and its parent's roll-up
follow.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.content_i18n import (
    PRODUCT_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.errors import AppError
from app.core.html_clean import clean_html
from app.features.base.crud import RecordNotFoundError
from app.features.integrations.models.supplier import Supplier
from app.features.integrations.suppliers import load_supplier
from app.features.product.crud.product import crud_product, restore_reference_price
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductUpdate,
)
from app.features.product.services.category_guard import ensure_not_mirror
from app.features.product.services.overrides import clean_gallery_urls, merge_locks
from app.features.product.services.pricing import PricingContext
from app.features.product.services.variant_options import (
    checked_variant_options,
    is_composed_name,
)
from app.features.product.services.variants import (
    apply_price_extras,
    list_variants,
    refresh_parent_from_variants,
    supplemented_price,
    variant_display_name,
)
from app.features.user.models.user import User


async def read_product(session: AsyncSession, product_id: uuid.UUID) -> Product:
    """The product, or the API's 404 ``product.not_found``."""
    try:
        return await crud_product.read(session=session, id=product_id)
    except RecordNotFoundError as exc:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        ) from exc


async def resolve_supplier(session: AsyncSession, code: str | None) -> Supplier | None:
    """Load the supplier a payload points at (404 when the code is unknown)."""
    if not code:
        return None
    supplier = await load_supplier(session, code, include_inactive=True)
    if supplier is None:
        raise AppError(
            code="supplier.not_found",
            status_code=404,
            message="Unknown supplier.",
            details={"supplier_name": code},
        )
    return supplier


def apply_supplier_defaults(data: dict[str, Any], supplier: Supplier | None) -> None:
    """Fill origin and pricing mode from the supplier when the payload is silent."""
    if supplier is None:
        return
    if "supplier_place_id" not in data and supplier.origin_place_id is not None:
        data["supplier_place_id"] = supplier.origin_place_id
    if "pricing_mode" not in data:
        data["pricing_mode"] = (
            PricingMode.DOMESTIC if supplier.is_domestic else PricingMode.IMPORT
        )


def cost_bought_abroad(currency: str | None) -> bool:
    """Whether a cost is quoted in a foreign currency.

    Such a cost is a supplier's price abroad: it has not yet borne the import
    freight, insurance and customs, so the no-supplier default keeps the
    import formula (owner's remark, 12/2026: with only the supplier price
    configured, the price must include every cost, customs included).
    """
    if not currency:
        return False
    return currency.upper() != settings.REFERENCE_CURRENCY.upper()


def apply_no_supplier_default(data: dict[str, Any]) -> None:
    """A new product with no supplier is priced domestic when the payload is silent.

    No supplier means the shop's own goods, already on its customs territory:
    cost + margin + tax, no import freight nor customs (owner's decision,
    12/2026). Left alone:

    - an explicit ``pricing_mode`` (the admin has the last word);
    - a service article, always ``fixed`` (``resolve_pricing_mode``);
    - a product given an origin place by hand (``supplier_place_id``): the
      place decides, as for a supplier's product — a place on the shop's
      customs territory prices it domestic, a foreign one keeps the import
      formula. Defaulting to domestic there would silently drop the freight
      and customs of goods the admin said come from abroad;
    - a cost in a foreign currency (:func:`cost_bought_abroad`).
    """
    if data.get("supplier_name") or "pricing_mode" in data:
        return
    if data.get("is_service") or data.get("supplier_place_id") is not None:
        return
    if cost_bought_abroad(data.get("cost_currency")):
        return
    data["pricing_mode"] = PricingMode.DOMESTIC


async def apply_supplier_removed_default(
    session: AsyncSession, product: Product, changed: dict[str, Any]
) -> None:
    """Removing the supplier of a manual import product prices it domestic.

    Same rule as :func:`apply_no_supplier_default`, on update: only when the
    payload sets no ``pricing_mode``, only from ``import`` (a ``fixed`` or
    ``domestic`` choice stays), never for a service. The origin place the old
    supplier filled in does not count as one set by hand (it is the
    supplier's warehouse); a place set by hand — in this payload, or kept and
    different from the old supplier's — still decides. A cost in a foreign
    currency keeps the import formula (:func:`cost_bought_abroad`).
    """
    if "pricing_mode" in changed or changed.get("supplier_name"):
        return
    if cost_bought_abroad(changed.get("cost_currency", product.cost_currency)):
        return
    if product.is_supplier_managed or changed.get("is_service", product.is_service):
        return
    if product.pricing_mode != PricingMode.IMPORT:
        return
    place_id = changed.get("supplier_place_id", product.supplier_place_id)
    if place_id is not None:
        if "supplier_place_id" in changed:
            return
        old = (
            await load_supplier(session, product.supplier_name, include_inactive=True)
            if product.supplier_name
            else None
        )
        if old is None or old.origin_place_id != place_id:
            return
    changed["pricing_mode"] = PricingMode.DOMESTIC


def product_translations(
    data: dict[str, Any], *, previous: dict[str, Any] | None, source: dict[str, Any]
) -> dict[str, Any]:
    """Validated, stamped translations of the texts (R9 / T3)."""
    try:
        return clean_translations(
            data.get("translations"),
            previous=previous,
            source_values=source,
            fields=PRODUCT_FIELDS,
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="product.translations.invalid",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations"},
        ) from exc


def clean_features(items: list[Any] | None) -> list[str] | None:
    """The highlights as stored: trimmed, non-empty, deduplicated, at most
    12 lines of 300 characters (``None`` stays ``None``)."""
    if items is None:
        return None
    out: list[str] = []
    for raw in items:
        text = " ".join(str(raw or "").split())[:300]
        if text and text not in out:
            out.append(text)
    return out[:12]


async def refresh_parent_of(session: AsyncSession, product: Product) -> None:
    """A variant changed (price, activity): the parent's « à partir de » follows."""
    parent_id = getattr(product, "parent_product_id", None)
    if parent_id is None:
        return
    parent = await session.get(Product, parent_id)
    if parent is None:
        return
    await refresh_parent_from_variants(session, parent)
    await session.commit()
    # The commit expired the variant: reload it for the response.
    await session.refresh(product)


async def pass_service_to_variants(session: AsyncSession, parent: Product) -> None:
    """A parent switched to (or from) a service: its variants, the rows
    actually sold, follow — they are copied the flag only when created, and a
    variant left physical would be weighed, reserved, put on a departure and
    on the supplier purchase order."""
    flag = bool(parent.is_service)
    variants = [
        v
        for v in await list_variants(session, parent.id, include_inactive=True)
        if bool(v.is_service) != flag
    ]
    if not variants:
        return
    for variant in variants:
        variant.is_service = flag
        session.add(variant)
    # The flush normalises each variant (fixed price, always orderable, no
    # weight): price them on what they now are.
    await session.flush()
    context = await PricingContext.load(session)
    await crud_product.refresh_cached_prices(
        session, variants, context=context, reason="variant_service"
    )
    await refresh_parent_from_variants(session, parent)
    await session.commit()
    await session.refresh(parent)


#: What a variant takes from its parent and keeps following: a parent edit of
#: one of these reaches every variant still carrying the parent's old value
#: (a variant given its own value keeps it). ``is_service`` has its own,
#: unconditional path (:func:`pass_service_to_variants`).
VARIANT_FOLLOWED_FIELDS: tuple[str, ...] = (
    "description",
    "long_description",
    "pricing_mode",
    "cost_currency",
    "margin_rate_pct",
    "customs_rate_pct",
    "supplier_name",
    "supplier_place_id",
    "manufacturer",
    "weight",
    "dimensions_length",
    "dimensions_width",
    "dimensions_height",
    "tax_rate_id",
    "category_id",
)
#: What « realign » puts back on every variant, whatever it carries: what
#: the variant form does not show (cost currency, tax rate, category — the
#: characteristics follow it). Not the pricing mode: the form sets it per
#: variant, a difference there can be a choice.
VARIANT_REALIGNED_FIELDS: tuple[str, ...] = (
    "cost_currency",
    "tax_rate_id",
    "category_id",
)


async def _reprice_variants(
    session: AsyncSession, parent: Product, variants: list[Product], reason: str
) -> None:
    await session.flush()
    context = await PricingContext.load(session)
    await crud_product.refresh_cached_prices(
        session, variants, context=context, reason=reason
    )
    if _supplements_apply(parent):
        # A supplement over the article's price counts again under a fixed
        # article: parent + supplement.
        await apply_price_extras(session, parent)
    await refresh_parent_from_variants(session, parent)
    await session.commit()
    await session.refresh(parent)


def _supplements_apply(parent: Product) -> bool:
    """A supplement is « article + supplement » only over a fixed article
    with a price: an article just brought from a computed price without one
    typed keeps 0 as reference (the variants would be sold at their bare
    supplement), so its variants keep their computed price instead."""
    restore_reference_price(parent, for_write=False)
    return parent.pricing_mode == PricingMode.FIXED and bool(
        parent.base_price and parent.base_price > 0
    )


def _keep_computed_price(
    variant: Product, previous_mode: PricingMode, parent: Product
) -> None:
    """A variant brought from a computed price to a fixed one keeps the price
    it was sold at: its last computed price becomes its fixed price.

    Its stored ``base_price`` is not a price anyone chose: ignored while the
    price is computed (the field is read-only then), it is 0 or the
    article's price copied when the variant was created — the two cannot be
    told apart, so a price typed under a computed mode before the field was
    locked (11/2026) gives way to the price customers saw. A variant with a
    supplement under a fixed article with a price is left to the supplement
    (article + supplement, :func:`apply_price_extras`)."""
    if previous_mode == PricingMode.FIXED or variant.pricing_mode != PricingMode.FIXED:
        return
    if variant.price_extra is not None and _supplements_apply(parent):
        return
    restore_reference_price(variant, for_write=False)
    if variant.sale_price_cached and variant.sale_price_cached > 0:
        variant.base_price = variant.sale_price_cached


async def pass_changes_to_variants(
    session: AsyncSession, parent: Product, previous: dict[str, Any]
) -> int:
    """The parent's followed fields changed (``previous``: their old values):
    each variant still carrying the old value takes the new one, and is
    priced again. Returns how many variants moved.

    Until 12/2026 a variant copied these fields once, when created: switching
    the parent to a fixed price, or filing it in another category, left its
    variants on the old pricing mode and the old category's characteristics.
    """
    if not previous:
        return 0
    touched: list[Product] = []
    for variant in await list_variants(session, parent.id, include_inactive=True):
        moved = False
        mode_before = variant.pricing_mode
        for field, old in previous.items():
            if getattr(variant, field) == old:
                setattr(variant, field, getattr(parent, field))
                moved = True
        if moved:
            _keep_computed_price(variant, mode_before, parent)
            session.add(variant)
            touched.append(variant)
    if touched:
        await _reprice_variants(session, parent, touched, "variant_follows_parent")
    return len(touched)


async def realign_variants(session: AsyncSession, parent: Product) -> int:
    """Put every variant back on the parent's cost currency, tax rate and
    category (:data:`VARIANT_REALIGNED_FIELDS`). Returns how
    many variants moved."""
    touched: list[Product] = []
    for variant in await list_variants(session, parent.id, include_inactive=True):
        moved = False
        mode_before = variant.pricing_mode
        for field in VARIANT_REALIGNED_FIELDS:
            if getattr(variant, field) != getattr(parent, field):
                setattr(variant, field, getattr(parent, field))
                moved = True
        if moved:
            _keep_computed_price(variant, mode_before, parent)
            session.add(variant)
            touched.append(variant)
    if touched:
        await _reprice_variants(session, parent, touched, "variant_realigned")
    return len(touched)


async def apply_product_update(
    session: AsyncSession,
    product: Product,
    payload: ProductUpdate,
    actor: User | None,
) -> Product:
    """Write an admin edit of ``product`` and lock the edited fields.

    Every content field present in the payload is added to
    ``overridden_fields`` (the supplier sync and Icecat leave it alone from
    then on). Commits; returns the refreshed product.
    """
    changed = payload.model_dump(exclude_unset=True)
    if changed.get("category_id") not in (None, product.category_id):
        await ensure_not_mirror(session, changed["category_id"])
    if "gallery_urls" in changed:
        try:
            changed["gallery_urls"] = clean_gallery_urls(changed["gallery_urls"])
        except ValueError as exc:
            raise AppError(
                code="product.gallery.invalid",
                status_code=400,
                message="Invalid gallery.",
                details={"field": "gallery_urls"},
            ) from exc
    if "long_description" in changed:
        # Stored as typed until 12/2026 (DOMPurify only at display time).
        changed["long_description"] = clean_html(changed["long_description"])
    if "features" in changed:
        changed["features"] = clean_features(changed["features"])
    for field in ("seo_title", "seo_description"):
        if field in changed and isinstance(changed[field], str):
            changed[field] = changed[field].strip() or None
    if "translations" in changed:
        source = {f: changed.get(f, getattr(product, f, None)) for f in PRODUCT_FIELDS}
        changed["translations"] = product_translations(
            changed, previous=product.translations, source=source
        )
    if "supplier_name" in changed and changed["supplier_name"] != product.supplier_name:
        supplier = await resolve_supplier(session, changed["supplier_name"])
        # Re-linking a manual product to another supplier moves its origin
        # and customs regime along, unless the same payload sets them.
        if not product.is_supplier_managed:
            apply_supplier_defaults(changed, supplier)
            if supplier is None:
                await apply_supplier_removed_default(session, product, changed)
    if (
        changed.get("variant_options") is not None
        and product.parent_product_id is not None
    ):
        options = await checked_variant_options(
            session,
            product.parent_product_id,
            changed["variant_options"],
            own_id=product.id,
        )
        if options == (product.variant_options or {}):
            changed.pop("variant_options")
        else:
            changed["variant_options"] = options
            parent = await session.get(Product, product.parent_product_id)
            # A name composed from the options follows them; the back office
            # sends the name back unchanged with the form, which is no edit.
            if (
                parent is not None
                and changed.get("name", product.name) == product.name
                and is_composed_name(
                    product.name, parent.name, product.variant_options or {}
                )
            ):
                changed["name"] = variant_display_name(parent.name, options)[:100]
    merged = merge_locks(product.overridden_fields, changed)

    if product.parent_product_id is not None and (
        "price_extra" in changed or "base_price" in changed
    ):
        # A variant with a supplement (R9 / T6) has a derived price.
        extra = changed.get("price_extra", product.price_extra)
        if extra is not None:
            parent = await session.get(Product, product.parent_product_id)
            if parent is not None:
                changed["base_price"] = supplemented_price(parent, extra)

    # What its variants follow, as it stood before this edit.
    followed_before: dict[str, Any] = (
        {
            field: getattr(product, field)
            for field in VARIANT_FOLLOWED_FIELDS
            if field in changed and changed[field] != getattr(product, field)
        }
        # Not ``has_variants``: it counts active variants only, and retired
        # ones follow too (they come back on sale as they are).
        if product.parent_product_id is None
        else {}
    )

    update_data: dict[str, Any] = {**changed, "overridden_fields": merged}
    updated = await crud_product.update(
        session=session,
        id=product.id,
        data=update_data,
        user=actor,
        record=product,
    )
    # Retired variants too (``has_variants`` counts active ones only): they
    # come back on sale as they are.
    has_variant_rows = updated.parent_product_id is None and bool(
        await list_variants(session, updated.id, include_inactive=True)
    )
    if has_variant_rows and "base_price" in changed:
        # The parent's price moved: the supplements follow (R9 / T6).
        await apply_price_extras(session, updated)
        # Its « à partir de » is the roll-up of the variants at their new
        # prices: the roll-up run by the update saw the old ones.
        await refresh_parent_from_variants(session, updated)
        await session.commit()
        await session.refresh(updated)
    if "is_service" in changed and has_variant_rows:
        await pass_service_to_variants(session, updated)
    if followed_before:
        await pass_changes_to_variants(session, updated, followed_before)
    await refresh_parent_of(session, updated)
    return updated


__all__ = [
    "apply_no_supplier_default",
    "apply_product_update",
    "apply_supplier_defaults",
    "apply_supplier_removed_default",
    "clean_features",
    "cost_bought_abroad",
    "pass_changes_to_variants",
    "pass_service_to_variants",
    "product_translations",
    "read_product",
    "realign_variants",
    "refresh_parent_of",
    "resolve_supplier",
]
