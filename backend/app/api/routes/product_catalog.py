import datetime
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlmodel import Field, SQLModel, col, func, select

from app.api.deps import CurrentSuperUser, SessionDep, get_current_user_optional
from app.core.db import read_only
from app.core.errors import AppError
from app.core.i18n import request_locale
from app.features.base.crud import RecordNotFoundError
from app.features.integrations.models.supplier import Supplier
from app.features.inventory.services.availability import (
    STAFF,
    local_quantities,
    publish_with_availability,
    supplier_available_quantity,
)
from app.features.product.crud.product import crud_product
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductFeatureRequest,
    ProductOfferPublic,
    ProductOffersResponse,
    ProductPublic,
    ProductSearchBrandPage,
    ProductSearchFacets,
    ProductSearchRequest,
    ProductSearchResponse,
    ProductsPublic,
    ProductSuggestResponse,
)
from app.features.product.models.product_spec import (
    CategorySpecFacetsResponse,
    ProductKeySpecsResponse,
    ProductSpec,
    ProductVariantSpecsResponse,
    SpecFacet,
    SpecFacetValue,
)
from app.features.product.models.variant_option import VariantAxis
from app.features.product.services.brands import brand_page_of
from app.features.product.services.category_tree import (
    product_in_navigation_condition,
)
from app.features.product.services.compare import (
    MAX_COMPARE,
    ProductCompareResponse,
    compare_rows,
)
from app.features.product.services.group_pricing import (
    GroupPricing,
    pricing_for_user,
)
from app.features.product.services.identity import product_identity_key
from app.features.product.services.key_specs import (
    compute_key_specs,
    compute_variant_spec_overrides,
)
from app.features.product.services.lead_times import (
    supplier_lead_days,
    upstream_days,
)
from app.features.product.services.popularity import (
    DEFAULT_LIMIT,
    DEFAULT_WINDOW_DAYS,
    MAX_LIMIT,
    MAX_WINDOW_DAYS,
    popular_products,
    record_product_view,
)
from app.features.product.services.pricing import (
    CurrencyRateMissing,
    PricingContext,
    ShippingModePrice,
    calculate_price_by_mode,
    resolve_default_price_group,
    resolve_pricing_mode,
)
from app.features.product.services.product_url import product_slug
from app.features.product.services.publication import (
    content_ready_condition,
    has_storefront_content,
    price_blockers,
    publication_blockers,
)
from app.features.product.services.related import related_products
from app.features.product.services.sale_mode import effective_rules, hides_price
from app.features.product.services.spec_projection import (
    get_effective_spec_definitions,
)
from app.features.product.services.variant_options import (
    load_referential,
    ordered_axes,
    storefront_axes,
)
from app.features.product.services.variants import (
    list_variants,
    public_from_price,
    rolls_up_variants,
    variant_conditions,
)
from app.features.shipping.services.import_routes import (
    default_import_route,
    import_routes,
)
from app.features.user.crud.user_preference import get_preference_for_user
from app.features.user.models.user import User

router = APIRouter(prefix="/product", tags=["product"])


# ---------------------------------------------------------------------------
# Shipping-modes response models
# ---------------------------------------------------------------------------


class ShippingModePricePublic(SQLModel):
    """Per-service-level price breakdown returned by the shipping-modes endpoint."""

    route_id: str
    service_level: str | None
    customer_label: str | None
    freight: Decimal
    sale_price: Decimal
    eta_days: int | None
    carbon_footprint_kg_co2e: float | None
    #: The customer's usual price for the mode when a promotion lowers it.
    regular_price: Decimal | None = None


class ProductShippingModesResponse(SQLModel):
    """Shipping-modes payload for a product detail page."""

    product_id: uuid.UUID
    shipping_modes: list[ShippingModePricePublic]
    default_mode: str | None
    #: Days the supplier takes before the departure, already counted in each
    #: mode's ``eta_days`` (0 when the article is in local stock).
    supplier_lead_days: int = 0
    #: Local stock (our main warehouse) covers one unit: no mode's import
    #: transit applies — each mode's ``eta_days`` is then 0 and only the
    #: delivery mode chosen at the checkout counts (``lead_times``).
    from_local_stock: bool = False


async def _lead_and_local(session: SessionDep, product: Product) -> tuple[int, bool]:
    """The supplier's lead time when the article must be ordered from it, and
    whether local stock covers one unit (``lead_times``: such an article
    travels on no import route)."""
    lead = (await supplier_lead_days(session, [product]))[product.id]
    local = (await local_quantities(session, [product.id])).get(product.id, 0)
    return lead, local >= 1


def _mode_price(
    mode: ShippingModePrice,
    product: Product,
    group_pricing: GroupPricing,
    lead_days: int = 0,
    from_local_stock: bool = False,
) -> ShippingModePricePublic:
    """One mode's price for the customer: group price or promotion."""
    quote = group_pricing.quote(
        product.id,
        mode.sale_price,
        parent_id=product.parent_product_id,
        category_id=product.category_id,
    )
    return ShippingModePricePublic(
        route_id=mode.route_id,
        service_level=mode.service_level,
        customer_label=mode.customer_label,
        freight=mode.freight,
        sale_price=quote.price,
        eta_days=upstream_days(
            from_local_stock=from_local_stock,
            supplier_lead_days=lead_days,
            import_eta_days=mode.eta_days,
        ),
        carbon_footprint_kg_co2e=mode.carbon_footprint_kg_co2e,
        regular_price=quote.regular if quote.promotion is not None else None,
    )


async def _variants_carry_supplements(
    session: SessionDep, parent_id: uuid.UUID
) -> bool:
    """One of the parent's active variants is priced by a supplement."""
    found = await session.exec(
        select(col(Product.id))
        .where(
            *variant_conditions(parent_id),
            col(Product.price_extra).is_not(None),
        )
        .limit(1)
    )
    return found.first() is not None


@router.get("/{product_id}/shipping-modes", response_model=ProductShippingModesResponse)
async def get_product_shipping_modes(
    product_id: uuid.UUID,
    session: SessionDep,
    current_user: object = Depends(get_current_user_optional),
) -> ProductShippingModesResponse:
    """Return per-service-level pricing for a product.

    The response contains one entry per import route on offer (``import_routes``:
    active, with a service level, not a last leg, one per level), the default
    first, then by priority — the cart's order. The frontend uses this list to
    build the shipping-mode dropdown and switch sale prices locally without a
    refetch. The backend recalculates at checkout (authoritative).

    - Anonymous / no preference: use ``default_mode`` to pre-select.
    - Logged-in: client stores preference in ``localStorage`` or user profile.
    """
    try:
        product = await crud_product.read(session, id=product_id, user=current_user)
    except RecordNotFoundError:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )

    is_admin = getattr(current_user, "is_superuser", False)
    if not is_admin and not has_storefront_content(product):
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id), "reason": "not_enriched"},
        )

    if not is_admin:
        blockers = await publication_blockers(session, product)
        if blockers:
            raise AppError(
                code="product.not_found",
                status_code=404,
                message="Product not found.",
                details={
                    "product_id": str(product_id),
                    "reason": "not_publishable",
                    "blockers": blockers,
                },
            )

    # The routes the cart prices on, in its order (the default first): the
    # product page and the cart never disagree on a mode's route.
    routes_on_offer = await import_routes(session)

    # Sold on quote with no computable price (published all the same,
    # decision of 01/12/2026): no mode has a price to show — the quote sets
    # the price and the delivery.
    # A service article ships nothing: no import mode, its price is fixed.
    if (
        not routes_on_offer
        or product.is_service
        or (not is_admin and await price_blockers(session, product))
    ):
        return ProductShippingModesResponse(
            product_id=product_id,
            shipping_modes=[],
            default_mode=None,
        )

    group = await resolve_default_price_group(session)
    mode_prices = await calculate_price_by_mode(
        session, product, routes_on_offer, group=group
    )
    # The reference price of each mode, then the customer's group price.
    group_pricing = await pricing_for_user(session, current_user, [product.id])

    # Resolve default_mode: user preference > is_default_import route > first route
    available_levels = {m.service_level for m in mode_prices if m.service_level}
    user_pref_mode: str | None = None
    if isinstance(current_user, User):
        pref = await get_preference_for_user(session, user_id=current_user.id)
        if pref and pref.preferred_shipping_mode in available_levels:
            user_pref_mode = pref.preferred_shipping_mode

    if user_pref_mode:
        default_mode: str | None = user_pref_mode
    else:
        # The very route the catalogue and the cart price on when no mode
        # is chosen (shipping/services/import_routes.py).
        fallback = await default_import_route(session)
        default_mode = fallback.service_level if fallback is not None else None

    lead_days, from_local = await _lead_and_local(session, product)
    modes = [
        _mode_price(m, product, group_pricing, lead_days, from_local)
        for m in mode_prices
    ]
    if (
        not is_admin
        and rolls_up_variants(product)
        and await _variants_carry_supplements(session, product.id)
    ):
        # With supplements (R9 / T6), the parent's own row holds the
        # reference they add to — the very price of a variant hidden with a
        # supplement of 0: every mode shows the « à partir de » (the cheapest
        # variant whose price is shown) instead. Without supplements its row
        # is the cheapest variant's, priced per mode as before.
        from_price = public_from_price(product)
        for priced in modes:
            if from_price <= 0:
                priced.sale_price = Decimal("0")
                priced.regular_price = None
                continue
            quote = group_pricing.quote(
                product.id, from_price, category_id=product.category_id
            )
            priced.sale_price = quote.price
            priced.regular_price = (
                quote.regular if quote.promotion is not None else None
            )
    if not is_admin:
        rule = (await effective_rules(session, [product]))[product.id]
        if hides_price(rule):
            # Sold on quote, price not shown: none leaves the API (lot C).
            for priced in modes:
                priced.sale_price = Decimal("0")
                priced.regular_price = None
    return ProductShippingModesResponse(
        product_id=product_id,
        shipping_modes=modes,
        default_mode=default_mode,
        supplier_lead_days=lead_days,
        from_local_stock=from_local,
    )


async def _load_published_product(
    session: SessionDep, product_id: uuid.UUID, current_user: object
) -> Product:
    """The product as the storefront may show it: 404 when missing or unpublished.

    Admins see unpublished products too (preview from the back office).
    """
    try:
        product = await crud_product.read(session, id=product_id, user=current_user)
    except RecordNotFoundError:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )

    is_admin = getattr(current_user, "is_superuser", False)
    if not is_admin and (
        not has_storefront_content(product)
        or await publication_blockers(session, product)
    ):
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id), "reason": "not_publishable"},
        )
    return product


@router.get("/{product_id}/offers", response_model=ProductOffersResponse)
async def get_product_offers(
    product_id: uuid.UUID,
    session: SessionDep,
    current_user: object = Depends(get_current_user_optional),
) -> ProductOffersResponse:
    """Every storefront offer of the same physical item, current product included.

    One product is one source: the same item stocked by two suppliers is two
    products, and this is where the customer compares them. Siblings are
    found by barcode (EAN / UPC), else by manufacturer + part number.

    Prices are what the product page shows by default: for import-mode
    products, the default import route's freight is included; local and
    fixed-price products carry no import leg.
    """
    product = await _load_published_product(session, product_id, current_user)

    siblings = await crud_product.find_offers(session, product)
    everyone = [product, *siblings]

    default_route = await default_import_route(session)
    context = await PricingContext.for_session(session)

    codes = {p.supplier_name for p in everyone if p.supplier_name}
    suppliers: dict[str, Supplier] = {}
    if codes:
        rows = await session.exec(select(Supplier).where(col(Supplier.code).in_(codes)))
        suppliers = {row.code: row for row in rows.all()}

    # Sellable stock as the checkout counts it: warehouse + supplier.
    local = await local_quantities(session, (p.id for p in everyone))

    group_pricing = await pricing_for_user(
        session, current_user, (p.id for p in everyone)
    )
    offers: list[ProductOfferPublic] = []
    for candidate in everyone:
        mode = resolve_pricing_mode(candidate)
        route = default_route if mode is PricingMode.IMPORT else None
        try:
            sale_price = (
                # A parent shows the roll-up of its shown variants, never
                # its own row's price (the product page's « à partir de »).
                public_from_price(candidate)
                if rolls_up_variants(candidate)
                else context.price(candidate, import_route=route)
            )
        except CurrencyRateMissing:
            # No rate for the cost currency: shown as unpriced, sorted last.
            sale_price = Decimal("0")
        if sale_price > 0:
            sale_price = group_pricing.price(
                candidate.id,
                sale_price,
                parent_id=candidate.parent_product_id,
                category_id=candidate.category_id,
            )
        supplier = suppliers.get(candidate.supplier_name or "")
        quantity = Decimal(str(candidate.supplier_quantity or 0))
        local_quantity = local.get(candidate.id, Decimal("0.00"))
        available = local_quantity + supplier_available_quantity(candidate)
        offers.append(
            ProductOfferPublic(
                product_id=candidate.id,
                name=candidate.name,
                is_current=candidate.id == product.id,
                supplier_name=candidate.supplier_name,
                supplier_label=supplier.name if supplier is not None else None,
                is_domestic=(
                    supplier.is_domestic
                    if supplier is not None
                    else mode is not PricingMode.IMPORT
                ),
                pricing_mode=mode,
                sale_price=sale_price,
                supplier_quantity=quantity,
                local_quantity=local_quantity,
                available_quantity=available,
                in_stock=available > 0,
                image_url=candidate.image_url or candidate.supplier_image_url,
            )
        )

    # Cheapest priced offer first; a priced offer beats an unpriced one and,
    # at equal price, the one in stock.
    hidden = {
        product_id
        for product_id, rule in (await effective_rules(session, everyone)).items()
        if hides_price(rule)
    }
    for offer in offers:
        if offer.product_id in hidden:
            # Sold on quote, price not shown (lot C).
            offer.sale_price = Decimal("0")
    offers.sort(key=lambda o: (o.sale_price <= 0, o.sale_price, not o.in_stock, o.name))
    cheapest = next((o for o in offers if o.sale_price > 0), None)

    return ProductOffersResponse(
        product_id=product.id,
        identity_key=product_identity_key(product),
        offers=offers,
        cheapest_product_id=cheapest.product_id if cheapest is not None else None,
    )


#: « Recently viewed » on the homepage (lot A5): the browser's history.
MAX_BY_IDS = 12


@router.get("/by-ids", response_model=list[ProductPublic])
async def products_by_ids(
    session: SessionDep,
    ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=MAX_BY_IDS)],
    current_user: object = Depends(get_current_user_optional),
) -> list[ProductPublic]:
    """The products of a list kept in the visitor's browser (recently viewed),
    in that order. A product no longer on sale is left out: the list may be
    stale."""
    products: list[Product] = []
    for product_id in dict.fromkeys(ids):
        try:
            products.append(
                await _load_published_product(session, product_id, current_user)
            )
        except AppError as exc:
            if exc.status_code != 404:
                raise
    return await publish_with_availability(session, products, customer=current_user)


@router.get("/compare", response_model=ProductCompareResponse)
async def compare_products(
    session: SessionDep,
    ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=MAX_COMPARE)],
    current_user: object = Depends(get_current_user_optional),
) -> ProductCompareResponse:
    """Side-by-side comparison of up to four products (R8 / confort).

    Products that no longer exist or are unpublished are left out rather than
    failing the page: the shortlist lives in the visitor's browser and may be
    stale.
    """
    products: list[Product] = []
    seen: set[uuid.UUID] = set()
    for product_id in ids:
        if product_id in seen:
            continue
        seen.add(product_id)
        try:
            products.append(
                await _load_published_product(session, product_id, current_user)
            )
        except AppError as exc:
            if exc.status_code != 404:
                raise
    return ProductCompareResponse(
        products=await publish_with_availability(
            session, products, customer=current_user
        ),
        rows=await compare_rows(session, products),
    )


@router.get("/{product_id}/key-specs", response_model=ProductKeySpecsResponse)
async def get_product_key_specs(
    product_id: uuid.UUID,
    session: SessionDep,
    current_user: object = Depends(get_current_user_optional),
) -> ProductKeySpecsResponse:
    """Up to four key-spec tiles for the product page (processeur, mémoire…).

    Driven by ``highlight_rank`` on the spec definitions; only specs the
    product has a projected value for are returned.
    """
    product = await _load_published_product(session, product_id, current_user)
    return ProductKeySpecsResponse(
        product_id=product_id, specs=await compute_key_specs(session, product)
    )


@router.get(
    "/{product_id}/variants/{variant_id}/specs",
    response_model=ProductVariantSpecsResponse,
)
async def get_product_variant_specs(
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
    session: SessionDep,
    current_user: object = Depends(get_current_user_optional),
) -> ProductVariantSpecsResponse:
    """The characteristics of the product page once a variant is picked.

    ``key_specs``: the tiles, the parent's with the variant's own values in
    place. ``specs``: what the variant changes in the parent's table (the
    rows it replaces, and the characteristics only it has); the storefront
    merges them into the table it already shows.
    """
    parent = await _load_published_product(session, product_id, current_user)
    is_admin = getattr(current_user, "is_superuser", False)
    variant = next(
        (v for v in await list_variants(session, parent.id) if v.id == variant_id),
        None,
    )
    if variant is None or (not is_admin and not has_storefront_content(variant)):
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(variant_id)},
        )
    return ProductVariantSpecsResponse(
        product_id=parent.id,
        variant_id=variant.id,
        key_specs=await compute_key_specs(session, variant),
        specs=await compute_variant_spec_overrides(session, parent, variant),
    )


class RelatedProductsResponse(SQLModel):
    """« Complétez votre équipement » (R9 / T7): accessories and alternatives."""

    accessories: list[ProductPublic] = Field(default_factory=list)
    alternatives: list[ProductPublic] = Field(default_factory=list)


class RelatedToRequest(SQLModel):
    """The cart: suggestions for several products at once."""

    product_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    limit: int = Field(default=8, ge=1, le=24)


@router.get("/{product_id}/related", response_model=RelatedProductsResponse)
async def get_related_products(
    product_id: uuid.UUID,
    session: SessionDep,
    limit: int = Query(default=8, ge=1, le=24),
    current_user: object = Depends(get_current_user_optional),
) -> RelatedProductsResponse:
    """Accessories (manual links, then the suggested categories' best sellers)
    and alternatives of a product; only sellable products."""
    product = await _load_published_product(session, product_id, current_user)
    related = await related_products(session, [product.id], limit=limit)
    return RelatedProductsResponse(
        accessories=await publish_with_availability(
            session, related.accessories, customer=current_user
        ),
        alternatives=await publish_with_availability(
            session, related.alternatives, customer=current_user
        ),
    )


@router.post("/related-to", response_model=RelatedProductsResponse)
async def get_related_to_products(
    payload: RelatedToRequest,
    session: SessionDep,
    current_user: object = Depends(get_current_user_optional),
) -> RelatedProductsResponse:
    """Accessories for a set of products (the cart), the set itself excluded."""
    related = await related_products(session, payload.product_ids, limit=payload.limit)
    return RelatedProductsResponse(
        accessories=await publish_with_availability(
            session, related.accessories, customer=current_user
        ),
        alternatives=[],
    )


@router.post("/search", response_model=ProductSearchResponse)
async def search_products(
    session: SessionDep,
    payload: ProductSearchRequest,
    current_user: object = Depends(get_current_user_optional),
) -> ProductSearchResponse:
    """Search products with filters and return lightweight facets."""
    with read_only(session):
        search_result = await crud_product.search_products(
            session=session,
            q=payload.q,
            category_id=payload.category_id,
            manufacturer=payload.manufacturer,
            brand_id=payload.brand_id,
            price_min=payload.price_min,
            price_max=payload.price_max,
            specs=payload.specs,
            in_stock=payload.in_stock,
            stock=payload.stock.value if payload.stock else None,
            condition=payload.condition.value if payload.condition else None,
            limit=payload.limit,
            offset=payload.offset,
            group_offers=payload.group_offers,
            sort=payload.sort.value,
            with_facets=payload.with_facets,
        )

        offers_counts: dict[str, int] = search_result.get("offers_counts", {}) or {}
        products = await publish_with_availability(
            session, search_result.get("data", []), customer=current_user
        )
        for public in products:
            public.offers_count = offers_counts.get(str(public.id), 1)

        # « Voir la page HP » under the filter, for every spelling of the brand:
        # the sheet the filter followed (resolved once, by the search).
        brand = await brand_page_of(session, search_result.get("manufacturer_brand"))
        return ProductSearchResponse(
            data=products,
            count=search_result.get("count", 0),
            facets=ProductSearchFacets.model_validate(search_result.get("facets", {})),
            approximate=bool(search_result.get("approximate")),
            brand_page=(
                ProductSearchBrandPage(name=brand.name, slug=brand.slug or "")
                if brand is not None
                else None
            ),
        )


@router.get("/suggest", response_model=ProductSuggestResponse)
async def suggest_products(
    session: SessionDep,
    q: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=10)] = 6,
    current_user: object = Depends(get_current_user_optional),
) -> ProductSuggestResponse:
    """The few best matches for what the visitor is typing (search field):
    same matching as the search, accents and typos included, no facets."""
    with read_only(session):
        result = await crud_product.search_products(
            session=session, q=q, limit=limit, with_facets=False
        )
        return ProductSuggestResponse(
            data=await publish_with_availability(
                session, result.get("data", []), customer=current_user
            ),
            approximate=bool(result.get("approximate")),
        )


class ProductVariantsResponse(SQLModel):
    """The variants of a parent product and the option axes that tell them apart."""

    parent_id: uuid.UUID
    axes: list[str] = Field(default_factory=list)
    #: The selectors: the axes in the referential's order, labels in the
    #: visitor's language, colour swatches (the values stay the canonical
    #: text the variants carry in ``variant_options``).
    options: list[VariantAxis] = Field(default_factory=list)
    variants: list[ProductPublic] = Field(default_factory=list)


@router.get("/{product_id}/variants", response_model=ProductVariantsResponse)
async def get_product_variants(
    session: SessionDep,
    product_id: uuid.UUID,
    current_user: object = Depends(get_current_user_optional),
) -> ProductVariantsResponse:
    """Active variants of a product, with their price and sellable stock.

    Empty for a plain product. Variants are reached only through here (or by
    id): the listings show the parent.
    """
    product = await session.get(Product, product_id)
    is_admin = getattr(current_user, "is_superuser", False)
    if product is None or (not is_admin and not has_storefront_content(product)):
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )
    variants = await list_variants(session, product_id)
    if not is_admin:
        variants = [v for v in variants if has_storefront_content(v)]
    await crud_product._apply_runtime_sale_prices(session, variants)  # noqa: SLF001
    referential = await load_referential(session)
    return ProductVariantsResponse(
        parent_id=product_id,
        axes=ordered_axes(referential, variants),
        options=storefront_axes(referential, variants, request_locale()),
        variants=await publish_with_availability(
            session, variants, customer=STAFF if is_admin else current_user
        ),
    )


@router.get("/popular", response_model=ProductsPublic)
async def get_popular_products(
    session: SessionDep,
    days: int = Query(default=DEFAULT_WINDOW_DAYS, ge=1, le=MAX_WINDOW_DAYS),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: object = Depends(get_current_user_optional),
) -> ProductsPublic:
    """Most viewed products over the last ``days`` days (storefront-visible only)."""
    products = await popular_products(
        session,
        conditions=crud_product.storefront_conditions(),
        days=days,
        limit=limit,
    )
    await crud_product._apply_runtime_sale_prices(session, products)  # noqa: SLF001
    return ProductsPublic(
        data=await publish_with_availability(session, products, customer=current_user),
        count=len(products),
    )


@router.post("/{product_id}/view", status_code=204)
async def track_product_view(
    session: SessionDep,
    product_id: uuid.UUID,
) -> Response:
    """Count one view of a product page (anonymous, fire-and-forget).

    Only products the storefront shows are counted; anything else answers the
    same 204 so the endpoint reveals nothing about hidden rows.
    """
    product = await session.get(Product, product_id)
    if product is not None and product.is_active and product.is_admin_active:
        await record_product_view(session, product_id=product_id)
    return Response(status_code=204)


class SitemapEntry(SQLModel):
    """One storefront product for ``sitemap.xml`` (R8 / U6)."""

    id: uuid.UUID
    name: str
    #: The page's slug (``/produit/<id>/<slug>``), as ``ProductPublic.slug``:
    #: the storefront's sitemap uses it as is, so its addresses are the ones
    #: the product page names as canonical.
    slug: str = ""
    modify_at: datetime.datetime | None = None


class SitemapResponse(SQLModel):
    """The products the storefront may list in its sitemap."""

    items: list[SitemapEntry] = Field(default_factory=list)


@router.get("/sitemap", response_model=SitemapResponse)
async def sitemap_products(session: SessionDep) -> SitemapResponse:
    """Id, name, slug and last change of every product the storefront shows.

    Read by the storefront's SSR server to build ``/sitemap.xml`` (R8 / U6):
    the same visibility rules as the catalogue search, no price nor stock,
    capped at the 50 000 URLs a sitemap file may hold.
    """
    rows = (
        await session.exec(
            select(Product.id, Product.name, Product.modify_at)
            .where(*crud_product.storefront_conditions())
            .order_by(col(Product.modify_at).desc().nulls_last(), col(Product.id))
            .limit(50_000)
        )
    ).all()
    return SitemapResponse(
        items=[
            SitemapEntry(
                id=pid, name=name, slug=product_slug(name), modify_at=modify_at
            )
            for pid, name, modify_at in rows
        ]
    )


@router.get("/featured", response_model=ProductsPublic)
async def get_featured_products(
    session: SessionDep,
    limit: int = Query(default=10, ge=1, le=50),
    current_user: object = Depends(get_current_user_optional),
) -> ProductsPublic:
    """Get public featured products."""
    products = await crud_product.get_featured(session=session, limit=limit)
    return ProductsPublic(
        data=await publish_with_availability(session, products, customer=current_user),
        count=len(products),
    )


@router.post("/{product_id}/feature", response_model=ProductPublic)
async def feature_product(
    product_id: uuid.UUID,
    payload: ProductFeatureRequest,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> ProductPublic:
    """Mark product as featured (admin only)."""
    try:
        product = await crud_product.set_featured(
            session=session,
            product_id=product_id,
            featured_position=payload.featured_position,
            featured_until=payload.featured_until,
            user=_current_user,
        )
    except RecordNotFoundError:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )

    return ProductPublic.model_validate(product)


@router.delete("/{product_id}/feature", response_model=ProductPublic)
async def unfeature_product(
    product_id: uuid.UUID,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> ProductPublic:
    """Remove product from featured listing (admin only)."""
    try:
        product = await crud_product.clear_featured(
            session=session,
            product_id=product_id,
            user=_current_user,
        )
    except RecordNotFoundError:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )

    return ProductPublic.model_validate(product)


@router.get(
    "/categories/{category_id}/spec-facets", response_model=CategorySpecFacetsResponse
)
async def get_category_spec_facets(
    category_id: uuid.UUID,
    session: SessionDep,
) -> CategorySpecFacetsResponse:
    """Return available spec facets (with value counts) for a category.

    Used by the storefront to build dynamic filter panels.
    Only returns specs that have at least one value for active enriched products
    in this category.
    """
    # DB-first definitions (admin edits to labels/units + activation are honoured);
    # inactive specs are excluded by the DB query, falling back to YAML if unseeded.
    spec_defs = await get_effective_spec_definitions(session)

    # All spec keys applicable to any category (we filter by presence in the data)
    all_keys = [s["key"] for s in spec_defs]
    key_to_def = {s["key"]: s for s in spec_defs}

    # Fetch value distribution from product_specs for this category's enriched products
    from app.features.product.models.product import Product

    # enum facets: group by (spec_key, value_text)
    text_stmt = (
        select(
            col(ProductSpec.spec_key),
            col(ProductSpec.value_text),
            func.count(col(ProductSpec.product_id)).label("cnt"),
        )
        .join(Product, col(Product.id) == col(ProductSpec.product_id))
        .where(
            col(ProductSpec.spec_key).in_(all_keys),
            col(ProductSpec.value_text).is_not(None),
            product_in_navigation_condition(category_id),
            col(Product.is_active).is_(True),
            content_ready_condition(),
        )
        .group_by(col(ProductSpec.spec_key), col(ProductSpec.value_text))
        .order_by(
            col(ProductSpec.spec_key),
            func.count(col(ProductSpec.product_id)).desc(),
        )
    )

    # numeric facets: group by (spec_key, value_numeric)
    numeric_stmt = (
        select(
            col(ProductSpec.spec_key),
            col(ProductSpec.value_numeric),
            func.count(col(ProductSpec.product_id)).label("cnt"),
        )
        .join(Product, col(Product.id) == col(ProductSpec.product_id))
        .where(
            col(ProductSpec.spec_key).in_(all_keys),
            col(ProductSpec.value_numeric).is_not(None),
            product_in_navigation_condition(category_id),
            col(Product.is_active).is_(True),
            content_ready_condition(),
        )
        .group_by(col(ProductSpec.spec_key), col(ProductSpec.value_numeric))
        .order_by(col(ProductSpec.spec_key), col(ProductSpec.value_numeric))
    )

    text_result = await session.exec(text_stmt)
    numeric_result = await session.exec(numeric_stmt)

    # Aggregate into spec facets.
    # Row access uses positional indices — mypy cannot infer named-tuple attributes
    # from multi-column select() results with SQLModel's session.exec().
    facets_by_key: dict[str, SpecFacet] = {}

    for text_row in text_result.all():
        key: str = text_row[0]  # spec_key
        value_text: str | None = text_row[1]  # value_text
        cnt_text: int = text_row[2]  # cnt
        if key not in facets_by_key and key in key_to_def:
            d = key_to_def[key]
            facets_by_key[key] = SpecFacet(
                key=key,
                label_fr=d["label_fr"],
                type=d["type"],
                unit=d.get("unit"),
                values=[],
            )
        if key in facets_by_key:
            facets_by_key[key].values.append(
                SpecFacetValue(value_text=value_text, count=cnt_text)
            )

    for num_row in numeric_result.all():
        key = num_row[0]  # spec_key
        value_numeric_raw = num_row[1]  # value_numeric
        cnt_num: int = num_row[2]  # cnt
        if key not in facets_by_key and key in key_to_def:
            d = key_to_def[key]
            facets_by_key[key] = SpecFacet(
                key=key,
                label_fr=d["label_fr"],
                type=d["type"],
                unit=d.get("unit"),
                values=[],
            )
        if key in facets_by_key:
            facets_by_key[key].values.append(
                SpecFacetValue(
                    value_numeric=Decimal(str(value_numeric_raw)), count=cnt_num
                )
            )

    # Preserve YAML order
    ordered_facets = [facets_by_key[key] for key in all_keys if key in facets_by_key]

    return CategorySpecFacetsResponse(
        category_id=category_id,
        specs=ordered_facets,
    )
