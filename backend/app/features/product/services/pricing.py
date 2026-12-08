from __future__ import annotations

import inspect
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, ClassVar

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import PriceUnavailableError
from app.features.place.models import Place
from app.features.product.models.category import Category
from app.features.product.models.currency_rate import CurrencyRate
from app.features.product.models.price_group import PriceGroup
from app.features.product.models.product import PricingMode, Product
from app.features.product.models.tax_rate import TaxRate
from app.features.product.services.category_tree import (
    build_tree,
    category_chain,
    first_default,
    inherited_defaults,
)
from app.features.product.services.margin import MarginFigures, compute_margin
from app.features.product.services.pricing_parameters import (
    apply_fx_safety_margin,
    finalize_computed_price,
    load_pricing_parameters,
)
from app.features.product.services.tax_settings import load_tax_codes, normalize_code
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.services.import_routes import (
    ImportRoute,
    default_import_route,
    import_freight_rate,
)
from app.features.shipping.services.origin import (
    OriginContext,
    OriginRegime,
    load_origin_context,
    resolve_origin_regime,
    resolve_product_origin_regime,
)
from app.features.shipping.services.pricing import (
    _route_metadata_to_dict,
    resolve_billable_weight,
)
from app.utils.money import reference_price

logger = logging.getLogger(__name__)

_MONEY_QUANT = Decimal("0.01")
_DEFAULT_MARGIN_RATE_PCT = Decimal("30.00")


def default_tax_code() -> str:
    """Environment starting point of the default rate (see tax_settings)."""
    return normalize_code(settings.DEFAULT_TAX_CODE)


async def resolve_default_tax_code(session: AsyncSession) -> str:
    """Rate applied when neither the product nor its category says otherwise:
    the admin's choice (``tax_default_code``), else the environment."""
    try:
        return (await load_tax_codes(session)).default_code
    except Exception as exc:  # noqa: BLE001 - mocked sessions in unit tests
        logger.warning(
            "Tax settings unreadable, falling back to %s: %s", default_tax_code(), exc
        )
        return default_tax_code()


def default_territory_code() -> str:
    """Tax territory of the shop's own rates (``TERRITORY_PROFILE``)."""
    return settings.TAX_TERRITORY_CODE


@dataclass(frozen=True)
class ShippingModePrice:
    """Price breakdown for one import service level (used by calculate_price_by_mode)."""

    route_id: str
    service_level: str | None
    customer_label: str | None
    freight: Decimal
    sale_price: Decimal
    eta_days: int | None
    carbon_footprint_kg_co2e: float | None


class CurrencyRateMissing(PriceUnavailableError):
    """Raised when no active CurrencyRate exists for a given currency."""

    def __init__(self, currency_code: str) -> None:
        self.currency_code = currency_code
        super().__init__(
            f"No active CurrencyRate found for '{currency_code}'. "
            "Create one via PUT /admin/currency-rates/{code} before syncing products in this currency."
        )


def _as_decimal(value: object | None, *, default: Decimal = Decimal("0.00")) -> Decimal:
    """Safely coerce an arbitrary value to Decimal."""
    if value is None:
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def _quantize_money(value: Decimal) -> Decimal:
    """Normalize monetary values to two decimals."""
    if value < 0:
        value = Decimal("0.00")
    return value.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)


def _is_tax_rate_active_for_date(tax_rate: TaxRate, *, at_date: date) -> bool:
    """Check validity window for a tax rate."""
    if tax_rate.valid_from > at_date:
        return False
    if tax_rate.valid_until is not None and tax_rate.valid_until < at_date:
        return False
    return True


def _is_tax_rate_candidate_active(
    tax_rate: object,
    *,
    at_date: date,
) -> bool:
    """Validate tax-rate-like objects defensively for tests and mocks."""
    if tax_rate is None:
        return False

    is_active = getattr(tax_rate, "is_active", False)
    if not isinstance(is_active, bool) or not is_active:
        return False

    valid_from = getattr(tax_rate, "valid_from", None)
    if not isinstance(valid_from, date):
        return False

    valid_until = getattr(tax_rate, "valid_until", None)
    if valid_until is not None and not isinstance(valid_until, date):
        return False

    if valid_from > at_date:
        return False
    if valid_until is not None and valid_until < at_date:
        return False

    return True


async def convert_to_reference_currency(
    session: AsyncSession,
    amount: Decimal,
    from_currency: str,
    *,
    at_date: date | None = None,
) -> tuple[Decimal, Decimal]:
    """Convert an amount from `from_currency` to the reference currency.

    Returns (amount_in_reference, rate_used).
    When from_currency is already the reference currency, returns (amount, Decimal("1")).
    Raises CurrencyRateMissing if no active rate is found.
    """
    if from_currency == settings.REFERENCE_CURRENCY:
        return amount, Decimal("1")

    reference_date: date = at_date if at_date is not None else date.today()
    statement = (
        select(CurrencyRate)
        .where(
            CurrencyRate.currency_code == from_currency,
            col(CurrencyRate.is_active).is_(True),
            CurrencyRate.valid_from <= reference_date,
            (
                col(CurrencyRate.valid_until).is_(None)
                | (col(CurrencyRate.valid_until) >= reference_date)
            ),
        )
        .order_by(col(CurrencyRate.valid_from).desc())
        .limit(1)
    )
    result = await session.exec(statement)
    rate = result.first()
    if rate is None:
        raise CurrencyRateMissing(from_currency)

    return _quantize_money(amount * rate.rate_to_reference), rate.rate_to_reference


async def resolve_default_price_group(session: AsyncSession) -> PriceGroup | None:
    """Resolve the active default price group."""
    statement = (
        select(PriceGroup)
        .where(
            col(PriceGroup.default).is_(True),
            col(PriceGroup.is_active).is_(True),
        )
        .limit(1)
    )
    result = await session.exec(statement)
    default_group = result.first()
    if default_group is not None:
        return default_group

    fallback_statement = (
        select(PriceGroup)
        .where(col(PriceGroup.is_active).is_(True))
        .order_by(col(PriceGroup.created_at).asc())
        .limit(1)
    )
    fallback_result = await session.exec(fallback_statement)
    return fallback_result.first()


async def resolve_tax_rate(
    session: AsyncSession,
    product: Product,
    *,
    territory: str | None = None,
    at_date: date | None = None,
) -> TaxRate | None:
    """Resolve applicable tax rate for a product.

    Resolution order:
    1) Product.tax_rate_id
    2) Category.default_tax_rate_id
    3) The shop's default rate code (admin choice, else ``DEFAULT_TAX_CODE``)
    """
    reference_date: date = at_date if at_date is not None else date.today()
    product_tax_rate_id = getattr(product, "tax_rate_id", None)
    product_category_id = getattr(product, "category_id", None)

    if product_tax_rate_id is not None:
        try:
            product_rate = await session.get(TaxRate, product_tax_rate_id)
        except Exception:
            product_rate = None

        if _is_tax_rate_candidate_active(product_rate, at_date=reference_date):
            return product_rate

    if product_category_id is not None:
        # The category's own default, else its nearest ancestor's.
        chain = await category_chain(session, product_category_id)
        category_rate_id = first_default(chain, "default_tax_rate_id")
        if category_rate_id is not None:
            try:
                category_rate = await session.get(TaxRate, category_rate_id)
            except Exception:
                category_rate = None

            if _is_tax_rate_candidate_active(category_rate, at_date=reference_date):
                return category_rate

    fallback_code = await resolve_default_tax_code(session)
    fallback_statement = (
        select(TaxRate)
        .where(
            TaxRate.code == fallback_code,
            TaxRate.territory_code == (territory or default_territory_code()),
            col(TaxRate.is_active).is_(True),
            TaxRate.valid_from <= reference_date,
            (
                col(TaxRate.valid_until).is_(None)
                | (col(TaxRate.valid_until) >= reference_date)
            ),
        )
        .order_by(col(TaxRate.valid_from).desc())
        .limit(1)
    )
    try:
        fallback_result = await session.exec(fallback_statement)
        first_method = getattr(fallback_result, "first", None)
        if first_method is None or not callable(first_method):
            return None

        raw = first_method()
        if inspect.isawaitable(raw):
            raw = await raw
        fallback_rate: TaxRate | None = raw
    except Exception:
        return None

    if _is_tax_rate_candidate_active(fallback_rate, at_date=reference_date):
        return fallback_rate
    return None


async def resolve_customs_rate_pct(
    session: AsyncSession,
    product: Product,
) -> Decimal | None:
    """Resolve the applicable customs rate for a product.

    Resolution order, mirroring resolve_tax_rate:
    1) Product.customs_rate_pct
    2) Category.default_customs_rate_pct — the category's own, else the
       nearest ancestor's (« Réseau > WiFi > Point d'accès »)

    Returns None when neither is set. Callers must treat None as "unknown",
    never as zero: the supplier sync never fills this rate, so a silent zero
    would under-price every synced product by the whole customs bracket.
    Publication is gated on this resolving (see services/publication.py).
    """
    product_rate = getattr(product, "customs_rate_pct", None)
    if product_rate is not None:
        return _as_decimal(product_rate)

    category_id = getattr(product, "category_id", None)
    if category_id is None:
        return None

    chain = await category_chain(session, category_id)
    category_rate = first_default(chain, "default_customs_rate_pct")
    if category_rate is None:
        return None
    return _as_decimal(category_rate)


def resolve_pricing_mode(product: Product) -> PricingMode:
    """Read the product's pricing mode, defaulting to the historical CAF mode.

    Read defensively (tests and admin previews hand in lightweight objects):
    an unknown or missing value is the import mode, never a cheaper one.
    A service article is always ``fixed``: it crosses no border and carries
    no freight.
    """
    if getattr(product, "is_service", False):
        return PricingMode.FIXED
    raw = getattr(product, "pricing_mode", None)
    if isinstance(raw, PricingMode):
        return raw
    try:
        return PricingMode(str(raw))
    except (TypeError, ValueError):
        return PricingMode.IMPORT


async def resolve_margin_rate_pct(
    session: AsyncSession,
    product: Product,
    *,
    group: PriceGroup | None,
) -> Decimal:
    """Resolve the margin applied to a product.

    Resolution order, mirroring the customs and tax rates:
    1) Product.margin_rate_pct (per-article override)
    2) Category.default_margin_rate_pct (the category is where a margin is
       normally decided), own value else the nearest ancestor's
    3) PriceGroup.margin_rate_pct (the customer's price group), else 30 %.
    """
    product_rate = getattr(product, "margin_rate_pct", None)
    if product_rate is not None:
        return _as_decimal(product_rate)

    category_id = getattr(product, "category_id", None)
    if category_id is not None:
        chain = await category_chain(session, category_id)
        category_rate = first_default(chain, "default_margin_rate_pct")
        if category_rate is not None:
            return _as_decimal(category_rate)

    return _as_decimal(
        group.margin_rate_pct if group is not None else None,
        default=_DEFAULT_MARGIN_RATE_PCT,
    )


def _compute_volume_m3(product: Product) -> Decimal | None:
    """Return product volume in m³ from dimensions in cm, or None if any dim is missing."""
    length = getattr(product, "dimensions_length", None)
    width = getattr(product, "dimensions_width", None)
    height = getattr(product, "dimensions_height", None)
    if any(v is None for v in (length, width, height)):
        return None
    try:
        return (
            Decimal(str(length))
            * Decimal(str(width))
            * Decimal(str(height))
            / Decimal("1000000")
        )
    except Exception:
        return None


async def resolve_effective_customs_rate_pct(
    session: AsyncSession,
    product: Product,
    *,
    origin_regime: OriginRegime | None = None,
) -> Decimal | None:
    """Customs rate actually applied to this product: 0 for a domestic origin.

    A supplier in the main warehouse's country (or a customs-free one) clears
    no border, whatever rate the product or its category carries for the
    import case. Otherwise the configured rate (None = unresolved) applies.
    """
    if not await product_applies_customs(session, product, origin_regime=origin_regime):
        return Decimal("0")
    return await resolve_customs_rate_pct(session, product)


async def product_applies_customs(
    session: AsyncSession,
    product: Product,
    *,
    origin_regime: OriginRegime | None = None,
    context: OriginContext | None = None,
) -> bool:
    """The one decision « does this product cross the customs border? ».

    Shared by the price, the publication gate, the order-line snapshot and
    the customs declaration fee, so they never disagree. ``fixed`` and
    ``domestic`` products never do (explicit product-level overrides); an
    ``import`` product follows the regime of its supplier place (UNKNOWN
    keeps the historical behaviour: customs apply).
    """
    if resolve_pricing_mode(product) is not PricingMode.IMPORT:
        return False
    regime = origin_regime
    if regime is None:
        regime = await resolve_product_origin_regime(session, product, context=context)
    return regime.applies_customs


async def calculate_sale_price(
    session: AsyncSession,
    product: Product,
    *,
    group: PriceGroup | None = None,
    territory: str | None = None,
    import_route: ShippingRoute | ImportRoute | None = None,
    origin_regime: OriginRegime | None = None,
) -> Decimal:
    """Calculate the product sale price according to its ``pricing_mode``.

    ``fixed`` — ``base_price`` is the tax-inclusive price the admin typed;
    it is returned as is.

    ``domestic`` — the goods never cross the customs border (own warehouse,
    or a supplier of the same customs territory):
        sale_price = cost_in_reference × (1 + margin_rate_pct / 100)
                                       × (1 + tax_rate_pct / 100)

    ``import`` (default) — CAF customs base:
        insurance = (cost_in_reference + freight_variable) × insurance_rate
        caf       = cost_in_reference + freight_variable + insurance
        landed    = caf × (1 + customs_rate_pct / 100)
        sale_price = landed × (1 + margin_rate_pct / 100) × (1 + tax_rate_pct / 100)

    ``import_route``: the import leg (e.g. France → Papeete). Its variable
    freight (price_per_kg × billable_weight) enters the CAF base. When None,
    the **default import route** is used (shipping/services/import_routes.py):
    « no route » used to mean « no freight », and the catalogue, the cart and
    the order priced that way — the import freight was billed nowhere. Zero
    only when no import route exists at all. Ignored outside the import mode.

    The margin resolves product → category → price group
    (:func:`resolve_margin_rate_pct`).

    ``origin_regime``: where the product comes from (see shipping/services/
    origin.py). A DOMESTIC origin — supplier in the main warehouse's country —
    crosses no border: no import freight, no insurance, no customs; the price
    is cost × margin × tax. Resolved from the product's supplier place when
    not given; UNKNOWN keeps the import formula (visible over-pricing beats
    silent under-pricing).

    Raises CurrencyRateMissing for unknown cost currencies.
    """
    mode = resolve_pricing_mode(product)
    if mode is PricingMode.FIXED:
        # A price typed by the admin, in whole francs in XPF too.
        return reference_price(_as_decimal(getattr(product, "base_price", None)))

    # The origin place is the customs truth for the default (import) mode: a
    # supplier in the main warehouse's country prices as a domestic product.
    # ``domestic`` / ``fixed`` on the product are explicit overrides.
    regime = origin_regime
    if mode is PricingMode.IMPORT and regime is None:
        regime = await resolve_product_origin_regime(session, product)
    if regime is OriginRegime.DOMESTIC:
        mode = PricingMode.DOMESTIC

    effective_group = group
    if effective_group is None:
        effective_group = await resolve_default_price_group(session)

    margin_rate_pct = await resolve_margin_rate_pct(
        session, product, group=effective_group
    )
    # The payment commission grosses the final (tax-inclusive) price up so the
    # shop nets the price the formula computed (see pricing_parameters.py).
    parameters = await load_pricing_parameters(session)
    commission_pct = parameters.payment_commission_pct
    raw_cost = _as_decimal(
        getattr(product, "cost_amount", None),
        default=_as_decimal(getattr(product, "base_price", None)),
    )
    cost_currency = (
        getattr(product, "cost_currency", None) or settings.REFERENCE_CURRENCY
    )

    cost_in_reference, _fx_rate = await convert_to_reference_currency(
        session, raw_cost, cost_currency
    )
    # A cost quoted in a foreign currency carries an exchange risk until the
    # supplier is paid: the safety margin cushions it (pricing_parameters.py).
    cost_in_reference = apply_fx_safety_margin(
        cost_in_reference,
        parameters.fx_safety_margin_pct,
        converted=cost_currency != settings.REFERENCE_CURRENCY,
    )

    tax_rate = await resolve_tax_rate(session, product, territory=territory)
    tax_rate_pct = _as_decimal(tax_rate.rate_pct if tax_rate is not None else None)

    if mode is PricingMode.DOMESTIC:
        sale_price = (
            cost_in_reference
            * (Decimal("1.00") + (margin_rate_pct / Decimal("100")))
            * (Decimal("1.00") + (tax_rate_pct / Decimal("100")))
        )
        return finalize_computed_price(
            _quantize_money(sale_price),
            commission_pct=commission_pct,
            rounding_step=parameters.rounding_step,
            rounding_mode=parameters.rounding_mode,
        )

    # None (neither product nor category rate) prices as 0 here, but such a
    # product is not publishable and cannot reach the cart — see
    # services/publication.py. Keeping this total avoids breaking admin
    # previews of products still being set up.
    customs_rate_pct = _as_decimal(
        await resolve_effective_customs_rate_pct(session, product, origin_regime=regime)
    )

    # Variable freight from import route (price_per_kg × billable_weight).
    # The fixed base_price/handling fee is NOT included here: it belongs to
    # the shipment level (per-order), not the unit price.
    freight_variable = Decimal("0")
    if import_route is None:
        import_route = await default_import_route(session)
    if import_route is not None:
        weight_kg = _as_decimal(getattr(product, "weight", None))
        volume_m3 = _compute_volume_m3(product)
        route_meta = _route_metadata_to_dict(import_route)
        billable_weight_kg = resolve_billable_weight(
            weight_kg,
            volume_m3,
            metadata=route_meta,
            mode=getattr(import_route, "mode", None),
        )
        freight_variable = import_freight_rate(import_route) * billable_weight_kg

    # Insurance is priced on what is actually insured: the goods *and* the
    # freight paid to bring them here (ad valorem premiums are quoted on the
    # CIF/CAF value, not on the invoice value alone). Charging it on the cost
    # only under-recovers on exactly the items where the freight weighs most —
    # the heavy and the far-shipped. There is no circularity: the variable
    # freight is known before the customs base is assembled.
    insurance_rate = parameters.insurance_rate_pct / Decimal("100")
    insurance = (cost_in_reference + freight_variable) * insurance_rate

    caf = cost_in_reference + freight_variable + insurance

    sale_price = (
        caf
        * (Decimal("1.00") + (customs_rate_pct / Decimal("100")))
        * (Decimal("1.00") + (margin_rate_pct / Decimal("100")))
        * (Decimal("1.00") + (tax_rate_pct / Decimal("100")))
    )

    return finalize_computed_price(
        _quantize_money(sale_price),
        commission_pct=commission_pct,
        rounding_step=parameters.rounding_step,
        rounding_mode=parameters.rounding_mode,
    )


async def calculate_price_by_mode(
    session: AsyncSession,
    product: Product,
    import_routes: Sequence[ShippingRoute | ImportRoute],
    *,
    group: PriceGroup | None = None,
    territory: str | None = None,
) -> list[ShippingModePrice]:
    """Return a price breakdown for every import route.

    Each entry maps to one route (identified by ``service_level`` when set,
    otherwise by ``route_id``). The caller uses this list to build the
    ``shipping_modes`` payload returned in the product API response.
    The frontend can switch service levels locally without a refetch.

    Only products in the ``import`` pricing mode have an import leg: for the
    domestic and fixed modes the list is empty and the storefront shows the
    single ``base_price``.
    """
    results: list[ShippingModePrice] = []
    if resolve_pricing_mode(product) is not PricingMode.IMPORT:
        return results
    for route in import_routes:
        weight_kg = _as_decimal(getattr(product, "weight", None))
        volume_m3 = _compute_volume_m3(product)
        route_meta = _route_metadata_to_dict(route)
        billable_weight_kg = resolve_billable_weight(
            weight_kg,
            volume_m3,
            metadata=route_meta,
            mode=getattr(route, "mode", None),
        )
        freight = _quantize_money(import_freight_rate(route) * billable_weight_kg)
        sale_price = await calculate_sale_price(
            session,
            product,
            group=group,
            territory=territory,
            import_route=route,
        )
        results.append(
            ShippingModePrice(
                route_id=str(route.id),
                service_level=getattr(route, "service_level", None),
                customer_label=getattr(route, "customer_label", None),
                freight=freight,
                sale_price=sale_price,
                eta_days=getattr(route, "eta_days", None),
                carbon_footprint_kg_co2e=getattr(
                    route, "carbon_footprint_kg_co2e", None
                ),
            )
        )
    return results


# ---------------------------------------------------------------------------
# Bulk pricing: one load of the referentials, prices computed in memory
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _PlaceOrigin:
    """The two attributes :func:`resolve_origin_regime` reads on a place."""

    country: str | None
    customs_regime: str | None


@dataclass(frozen=True)
class _CategoryPricing:
    default_customs_rate_pct: Decimal | None
    default_margin_rate_pct: Decimal | None
    default_tax_rate_id: uuid.UUID | None


@dataclass(frozen=True)
class _TaxRateSnapshot:
    """What the context reads of a :class:`TaxRate`, detached from the ORM."""

    id: uuid.UUID
    code: str
    territory_code: str
    rate_pct: Decimal
    valid_from: date
    valid_until: date | None
    is_active: bool


@dataclass
class PricingContext:
    """Referentials of :func:`calculate_sale_price` loaded once, prices in memory.

    ``calculate_sale_price`` resolves category, tax and currency with three to
    five queries per product; listing a few thousand products this way costs
    tens of thousands of queries. This context loads the price group, tax
    rates, currency rates and categories in four queries and reproduces the
    exact same resolution and formula without touching the database.

    Build one per request or per sync run (:meth:`for_session` caches it on
    the session for a minute). ``calculate_sale_price`` remains the reference
    for single products; parity is covered by an integration test.
    """

    group_margin_rate_pct: Decimal | None
    tax_rates_by_id: dict[uuid.UUID, Any]
    default_tax_rate_pct: Decimal
    fx_rates: dict[str, Decimal]
    categories: dict[uuid.UUID, _CategoryPricing]
    insurance_rate_pct: Decimal
    reference_currency: str
    at_date: date
    #: Origin places (``country``, ``customs_regime``) and what they are
    #: compared against — the customs truth for import-mode products.
    places: dict[uuid.UUID, _PlaceOrigin] = field(default_factory=dict)
    main_warehouse: _PlaceOrigin | None = None
    free_countries: frozenset[str] = frozenset()
    #: Payment commission grossed into the price (pricing_parameters.py).
    payment_commission_pct: Decimal = Decimal("0")
    #: Cushion on costs converted from a foreign currency (same module).
    fx_safety_margin_pct: Decimal = Decimal("0")
    #: Rounding of computed prices (0 = off) and its direction (same module).
    rounding_step: Decimal = Decimal("0")
    rounding_mode: str = "up"
    #: The route a price is computed on when none is given (never « no
    #: freight »: see shipping/services/import_routes.py).
    default_import_route: ImportRoute | None = None
    loaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    #: How long :meth:`for_session` keeps reusing an instance.
    CACHE_TTL_SECONDS: ClassVar[int] = 60
    _SESSION_KEY: ClassVar[str] = "pricing_context"

    @classmethod
    async def load(
        cls,
        session: AsyncSession,
        *,
        group: PriceGroup | None = None,
        territory: str | None = None,
        at_date: date | None = None,
    ) -> PricingContext:
        """Load every referential the price formula reads."""
        reference_date: date = at_date if at_date is not None else date.today()

        effective_group = group
        if effective_group is None:
            effective_group = await resolve_default_price_group(session)
        group_margin = (
            _as_decimal(effective_group.margin_rate_pct)
            if effective_group is not None
            and getattr(effective_group, "margin_rate_pct", None) is not None
            else None
        )

        # Plain values, not ORM rows: the context outlives the caller's
        # commits (cached on the session), and an expired row would reload
        # lazily — impossible outside the async greenlet.
        tax_rows = [
            _TaxRateSnapshot(
                id=row.id,
                code=row.code,
                territory_code=row.territory_code,
                rate_pct=row.rate_pct,
                valid_from=row.valid_from,
                valid_until=row.valid_until,
                is_active=row.is_active,
            )
            for row in (await session.exec(select(TaxRate))).all()
        ]
        tax_by_id = {row.id: row for row in tax_rows}
        fallback_code = await resolve_default_tax_code(session)
        default_candidates = sorted(
            (
                row
                for row in tax_rows
                if row.code == fallback_code
                and row.territory_code == (territory or default_territory_code())
                and _is_tax_rate_candidate_active(row, at_date=reference_date)
            ),
            key=lambda row: row.valid_from,
            reverse=True,
        )
        default_tax_pct = (
            _as_decimal(default_candidates[0].rate_pct)
            if default_candidates
            else Decimal("0")
        )

        fx_rows = list(
            (
                await session.exec(
                    select(CurrencyRate).where(
                        col(CurrencyRate.is_active).is_(True),
                        CurrencyRate.valid_from <= reference_date,
                        (
                            col(CurrencyRate.valid_until).is_(None)
                            | (col(CurrencyRate.valid_until) >= reference_date)
                        ),
                    )
                )
            ).all()
        )
        fx: dict[str, Decimal] = {}
        fx_from: dict[str, date] = {}
        for row in fx_rows:
            previous = fx_from.get(row.currency_code)
            if previous is None or row.valid_from > previous:
                fx[row.currency_code] = _as_decimal(row.rate_to_reference)
                fx_from[row.currency_code] = row.valid_from

        # Each category's defaults in force: its own, else inherited from
        # its parent chain (« Réseau > WiFi > Point d'accès »).
        category_rows = list((await session.exec(select(Category))).all())
        tree = build_tree(category_rows)
        categories: dict[uuid.UUID, _CategoryPricing] = {}
        for category_row in category_rows:
            effective = inherited_defaults(tree, category_row.id)
            categories[category_row.id] = _CategoryPricing(
                default_customs_rate_pct=(
                    _as_decimal(effective.customs_rate_pct)
                    if effective.customs_rate_pct is not None
                    else None
                ),
                default_margin_rate_pct=(
                    _as_decimal(effective.margin_rate_pct)
                    if effective.margin_rate_pct is not None
                    else None
                ),
                default_tax_rate_id=effective.tax_rate_id,
            )

        parameters = await load_pricing_parameters(session)
        origin = await load_origin_context(session)
        place_rows = list(
            (
                await session.exec(
                    select(col(Place.id), col(Place.country), col(Place.customs_regime))
                )
            ).all()
        )
        places = {
            row[0]: _PlaceOrigin(country=row[1], customs_regime=row[2])
            for row in place_rows
        }
        main_warehouse = (
            _PlaceOrigin(
                country=origin.main_warehouse.country,
                customs_regime=origin.main_warehouse.customs_regime,
            )
            if origin.main_warehouse is not None
            else None
        )

        return cls(
            group_margin_rate_pct=group_margin,
            tax_rates_by_id=tax_by_id,
            default_tax_rate_pct=default_tax_pct,
            fx_rates=fx,
            categories=categories,
            insurance_rate_pct=parameters.insurance_rate_pct,
            reference_currency=settings.REFERENCE_CURRENCY,
            at_date=reference_date,
            places=places,
            main_warehouse=main_warehouse,
            free_countries=origin.free_countries,
            payment_commission_pct=parameters.payment_commission_pct,
            fx_safety_margin_pct=parameters.fx_safety_margin_pct,
            rounding_step=parameters.rounding_step,
            rounding_mode=parameters.rounding_mode,
            default_import_route=await default_import_route(session),
        )

    @classmethod
    async def for_session(cls, session: AsyncSession) -> PricingContext:
        """Context cached on the session (``Session.info``) for a short while.

        A sync run updating thousands of products shares one load; an admin
        change to a rate is picked up within :attr:`CACHE_TTL_SECONDS`, and
        the refresh task rebuilds its own context anyway.
        """
        info = getattr(session, "info", None)
        if isinstance(info, dict):
            cached = info.get(cls._SESSION_KEY)
            if isinstance(cached, PricingContext) and (
                datetime.now(UTC) - cached.loaded_at
            ) < timedelta(seconds=cls.CACHE_TTL_SECONDS):
                return cached
        context = await cls.load(session)
        if isinstance(info, dict):
            info[cls._SESSION_KEY] = context
        return context

    # -- resolution -------------------------------------------------------

    def _category(self, product: Product) -> _CategoryPricing | None:
        category_id = getattr(product, "category_id", None)
        if category_id is None:
            return None
        return self.categories.get(category_id)

    def margin_rate_pct(self, product: Product) -> Decimal:
        """Product → category → price group → 30 %."""
        own = getattr(product, "margin_rate_pct", None)
        if own is not None:
            return _as_decimal(own)
        category = self._category(product)
        if category is not None and category.default_margin_rate_pct is not None:
            return category.default_margin_rate_pct
        if self.group_margin_rate_pct is not None:
            return self.group_margin_rate_pct
        return _DEFAULT_MARGIN_RATE_PCT

    def customs_rate_pct(self, product: Product) -> Decimal | None:
        """Product → category; ``None`` when neither is set (unpublishable)."""
        own = getattr(product, "customs_rate_pct", None)
        if own is not None:
            return _as_decimal(own)
        category = self._category(product)
        if category is None:
            return None
        return category.default_customs_rate_pct

    def tax_rate_pct(self, product: Product) -> Decimal:
        """Product tax rate → category default → territory default."""
        own_id = getattr(product, "tax_rate_id", None)
        if own_id is not None:
            rate = self.tax_rates_by_id.get(own_id)
            if _is_tax_rate_candidate_active(rate, at_date=self.at_date):
                return _as_decimal(rate.rate_pct)  # type: ignore[union-attr]
        category = self._category(product)
        if category is not None and category.default_tax_rate_id is not None:
            rate = self.tax_rates_by_id.get(category.default_tax_rate_id)
            if _is_tax_rate_candidate_active(rate, at_date=self.at_date):
                return _as_decimal(rate.rate_pct)  # type: ignore[union-attr]
        return self.default_tax_rate_pct

    def origin_regime(self, product: Product) -> OriginRegime:
        """Regime of the product's supplier place, like
        :func:`resolve_product_origin_regime` but in memory."""
        origin_id = getattr(product, "supplier_place_id", None)
        if origin_id is None:
            return OriginRegime.UNKNOWN
        origin = self.places.get(origin_id)
        if origin is None:
            return OriginRegime.UNKNOWN
        return resolve_origin_regime(
            origin,  # type: ignore[arg-type]
            self.main_warehouse,  # type: ignore[arg-type]
            free_countries=self.free_countries,
        )

    def effective_mode(self, product: Product) -> PricingMode:
        """``pricing_mode`` with the origin applied: an import-mode product
        from a domestic place prices as ``domestic`` (see
        :func:`calculate_sale_price`)."""
        mode = resolve_pricing_mode(product)
        if (
            mode is PricingMode.IMPORT
            and self.origin_regime(product) is OriginRegime.DOMESTIC
        ):
            return PricingMode.DOMESTIC
        return mode

    def applies_customs(self, product: Product) -> bool:
        """In-memory twin of :func:`product_applies_customs`."""
        if resolve_pricing_mode(product) is not PricingMode.IMPORT:
            return False
        return self.origin_regime(product).applies_customs

    def to_reference(self, amount: Decimal, currency: str) -> Decimal:
        """Convert to the reference currency; raises CurrencyRateMissing."""
        if currency == self.reference_currency:
            return amount
        rate = self.fx_rates.get(currency)
        if rate is None:
            raise CurrencyRateMissing(currency)
        return _quantize_money(amount * rate)

    def unit_cost(
        self,
        product: Product,
        *,
        import_route: ShippingRoute | ImportRoute | None = None,
    ) -> Decimal | None:
        """Cost price excl. tax in the reference currency (see margin.py).

        The purchase cost converted — without the FX safety cushion, a pricing
        reserve rather than a cost — plus insurance and customs for an
        import-mode product. None when no cost is entered or its currency has
        no rate.
        """
        raw = getattr(product, "cost_amount", None)
        if raw is None or _as_decimal(raw) <= 0:
            return None
        currency = getattr(product, "cost_currency", None) or self.reference_currency
        try:
            cost = self.to_reference(_as_decimal(raw), currency)
        except CurrencyRateMissing:
            return None
        if self.effective_mode(product) is not PricingMode.IMPORT:
            return _quantize_money(cost)
        freight = Decimal("0")
        if import_route is None:
            import_route = self.default_import_route
        if import_route is not None:
            billable = resolve_billable_weight(
                _as_decimal(getattr(product, "weight", None)),
                _compute_volume_m3(product),
                metadata=_route_metadata_to_dict(import_route),
                mode=getattr(import_route, "mode", None),
            )
            freight = import_freight_rate(import_route) * billable
        insurance = (cost + freight) * (self.insurance_rate_pct / Decimal("100"))
        customs = _as_decimal(self.customs_rate_pct(product))
        return _quantize_money(
            (cost + freight + insurance) * (Decimal("1.00") + customs / Decimal("100"))
        )

    def margin(
        self,
        product: Product,
        price_incl_tax: Decimal | None,
        *,
        import_route: ShippingRoute | ImportRoute | None = None,
    ) -> MarginFigures | None:
        """Margin of one unit sold at ``price_incl_tax`` (None: cost unknown)."""
        return compute_margin(
            price_incl_tax=price_incl_tax,
            tax_rate_pct=self.tax_rate_pct(product),
            unit_cost=self.unit_cost(product, import_route=import_route),
            commission_pct=self.payment_commission_pct,
        )

    def price(
        self,
        product: Product,
        *,
        import_route: ShippingRoute | ImportRoute | None = None,
        rounded: bool = True,
    ) -> Decimal:
        """Same formula as :func:`calculate_sale_price`, no database access.

        ``rounded=False`` skips the owner's rounding of computed prices (the
        admin preview shows the raw figure next to the rounded one)."""
        mode = self.effective_mode(product)
        if mode is PricingMode.FIXED:
            # A price typed by the admin, in whole francs in XPF too.
            return reference_price(_as_decimal(getattr(product, "base_price", None)))

        margin = self.margin_rate_pct(product)
        raw_cost = _as_decimal(
            getattr(product, "cost_amount", None),
            default=_as_decimal(getattr(product, "base_price", None)),
        )
        currency = getattr(product, "cost_currency", None) or self.reference_currency
        cost = apply_fx_safety_margin(
            self.to_reference(raw_cost, currency),
            self.fx_safety_margin_pct,
            converted=currency != self.reference_currency,
        )
        tax = self.tax_rate_pct(product)

        if mode is PricingMode.DOMESTIC:
            return self._finalize(
                _quantize_money(
                    cost
                    * (Decimal("1.00") + margin / Decimal("100"))
                    * (Decimal("1.00") + tax / Decimal("100"))
                ),
                rounded=rounded,
            )

        customs = _as_decimal(self.customs_rate_pct(product))
        freight = Decimal("0")
        if import_route is None:
            import_route = self.default_import_route
        if import_route is not None:
            weight_kg = _as_decimal(getattr(product, "weight", None))
            volume_m3 = _compute_volume_m3(product)
            billable = resolve_billable_weight(
                weight_kg,
                volume_m3,
                metadata=_route_metadata_to_dict(import_route),
                mode=getattr(import_route, "mode", None),
            )
            freight = import_freight_rate(import_route) * billable
        insurance = (cost + freight) * (self.insurance_rate_pct / Decimal("100"))
        caf = cost + freight + insurance
        return self._finalize(
            _quantize_money(
                caf
                * (Decimal("1.00") + customs / Decimal("100"))
                * (Decimal("1.00") + margin / Decimal("100"))
                * (Decimal("1.00") + tax / Decimal("100"))
            ),
            rounded=rounded,
        )

    def _finalize(self, price: Decimal, *, rounded: bool) -> Decimal:
        """Commission then rounding, as :func:`calculate_sale_price` does."""
        return finalize_computed_price(
            price,
            commission_pct=self.payment_commission_pct,
            rounding_step=self.rounding_step,
            rounding_mode=self.rounding_mode,
            rounded=rounded,
        )
