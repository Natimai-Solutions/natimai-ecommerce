# mypy: disable-error-code="assignment,misc,override"

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import SerializerFunctionWrapHandler, computed_field, model_serializer
from sqlalchemy import JSON, Boolean, Column, Index, event
from sqlalchemy import Enum as SAEnum
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

from app.core.config import reference_currency
from app.core.content_i18n import PRODUCT_FIELDS, translation_status
from app.core.field_visibility import redact
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate
from app.features.base.page import Page
from app.features.product.models.category import Category


class SupplierType(StrEnum):
    """Supported product suppliers/vendors"""

    INGRAM_MICRO = "ingram_micro"
    TECH_DATA = "tech_data"
    SYNNEX = "synnex"
    ARROW = "arrow"
    AVNET = "avnet"
    LOCAL = "local"  # For locally managed products


class PricingMode(StrEnum):
    """How the storefront price of a product is obtained.

    * ``import`` — CAF formula: cost + variable import freight + insurance,
      then customs, margin and tax. Needs a customs rate and a weight.
    * ``domestic`` — the goods never cross the customs border (own warehouse
      or a supplier of the same customs territory): cost, margin, tax.
    * ``fixed`` — ``base_price`` is the tax-inclusive sale price typed by the
      admin; nothing is computed.
    """

    IMPORT = "import"
    DOMESTIC = "domestic"
    FIXED = "fixed"


class StockLocation(StrEnum):
    """Where the sellable stock of an article is (storefront filter)."""

    LOCAL = "local"
    SUPPLIER = "supplier"


class AvailabilityMode(StrEnum):
    """Whether a product can be ordered beyond the stock known at checkout.

    * ``stock`` — historical behaviour: local + supplier stock must cover the
      quantity and is reserved at checkout.
    * ``on_demand`` — pre-order (« sur commande ») : orderable as long as the
      supplier shows *some* stock at the last refresh, without reservation;
      bought from the supplier when the grouped departure closes.
    * ``continuous`` — always orderable (consolidated accessories), shipped
      with the next departure; no stock check at all.
    """

    STOCK = "stock"
    ON_DEMAND = "on_demand"
    CONTINUOUS = "continuous"
    # Refurbished lot: a fixed quantity (``supplier_quantity``) that must
    # cover the order and is reserved — same rule as ``stock``, but the
    # storefront says « X exemplaires restants sur ce lot » and the quantity is
    # the admin's, not the supplier sync's.
    LOT = "lot"


class SaleMode(StrEnum):
    """How a product is sold (lot C of the brand and quote chantier).

    * ``direct`` — added to the cart and ordered like any article;
    * ``quote`` — only on quote: the storefront shows « Demander un devis »
      instead of « Ajouter au panier »; the article reaches a cart only
      through an accepted quote, at the quoted price.
    """

    DIRECT = "direct"
    QUOTE = "quote"


class QuotePriceHint(StrEnum):
    """What the storefront shows of the price of a product sold on quote.

    * ``from`` — « À partir de … F »: the usual computed price, without
      commitment (the default: a price, even indicative, keeps the visitor);
    * ``none`` — « Sur devis »: no price leaves the API.
    """

    FROM = "from"
    NONE = "none"


class SearchSort(StrEnum):
    """Order of the storefront search results."""

    RELEVANCE = "relevance"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    NEWEST = "newest"


class ProductCondition(StrEnum):
    """New goods or a refurbished item (graded, with its own warranty)."""

    NEW = "new"
    REFURBISHED = "refurbished"


def is_service_product(product: Any) -> bool:
    """Whether ``product`` is a service article (``is_service``): nothing
    ships. Read defensively: lightweight objects in tests have no column."""
    return bool(getattr(product, "is_service", False))


# Modes that accept an order the known stock does not cover.
BACKORDER_MODES: frozenset[str] = frozenset(
    {AvailabilityMode.ON_DEMAND.value, AvailabilityMode.CONTINUOUS.value}
)


class ProductBase(Base):
    """Represents product base."""

    name: str = Field(
        description="Name of the product",
        max_length=100,
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Description of the product",
    )
    long_description: str | None = Field(
        default=None,
        description="Long description of the product",
    )
    seo_title: str | None = Field(
        default=None,
        max_length=70,
        description="Title of the product page for search engines (blank: the name)",
    )
    seo_description: str | None = Field(
        default=None,
        max_length=160,
        description=(
            "Meta description of the product page (blank: the short "
            "description, else the long one cut to a sentence)"
        ),
    )
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Translated name / description / long_description / SEO texts per language "
            '(R9 / T3): {"en": {"name": "…", "_source": "<digest>"}}'
        ),
    )
    base_price: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        decimal_places=2,
        description=(
            "Sale price. In pricing_mode 'fixed' it is the tax-inclusive price "
            "set by the admin; in the computed modes it is overwritten at read "
            "time by the pricing service (0 = not priced yet)."
        ),
    )
    pricing_mode: PricingMode = Field(
        default=PricingMode.IMPORT,
        # Stored as its value ('import'), not its name, in a plain VARCHAR —
        # the migration and the admin API speak the value.
        sa_column=Column(
            SAEnum(
                PricingMode,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=20,
            ),
            nullable=False,
            server_default=PricingMode.IMPORT.value,
            index=True,
        ),
        description=(
            "import (CAF + customs), domestic (cost + margin + tax, no customs "
            "nor import freight) or fixed (base_price is the TTC price)"
        ),
    )
    availability_mode: AvailabilityMode = Field(
        default=AvailabilityMode.STOCK,
        sa_column=Column(
            SAEnum(
                AvailabilityMode,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=20,
            ),
            nullable=False,
            server_default=AvailabilityMode.STOCK.value,
            index=True,
        ),
        description=(
            "stock (must be covered and is reserved), on_demand (pre-order while "
            "the supplier shows stock, no reservation) or continuous (always "
            "orderable)"
        ),
    )
    sale_mode: SaleMode = Field(
        default=SaleMode.DIRECT,
        sa_column=Column(
            SAEnum(
                SaleMode,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=16,
            ),
            nullable=False,
            server_default=SaleMode.DIRECT.value,
            index=True,
        ),
        description="direct (cart) or quote (only through a quote request)",
    )
    quote_price_hint: QuotePriceHint = Field(
        default=QuotePriceHint.FROM,
        sa_column=Column(
            SAEnum(
                QuotePriceHint,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=16,
            ),
            nullable=False,
            server_default=QuotePriceHint.FROM.value,
        ),
        description=(
            "Sold on quote: show the price as « from » (from) or not at all (none)"
        ),
    )
    condition: ProductCondition = Field(
        default=ProductCondition.NEW,
        sa_column=Column(
            SAEnum(
                ProductCondition,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=20,
            ),
            nullable=False,
            server_default=ProductCondition.NEW.value,
            index=True,
        ),
        description="new or refurbished — shown and filterable on the storefront",
    )
    condition_grade: str | None = Field(
        default=None, max_length=5, description="Refurbished grade (A, B, C…)"
    )
    battery_health_pct: int | None = Field(
        default=None, ge=0, le=100, description="Refurbished: battery health in %"
    )
    os_licence: str | None = Field(
        default=None, max_length=100, description="Refurbished: OS licence supplied"
    )
    warranty_months: int | None = Field(
        default=None, ge=0, description="Warranty duration in months"
    )
    margin_rate_pct: Decimal | None = Field(
        default=None,
        ge=0,
        decimal_places=2,
        description=(
            "Margin override for this product. None → Category."
            "default_margin_rate_pct → PriceGroup.margin_rate_pct."
        ),
    )
    cost_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        decimal_places=2,
        description="Product cost amount used to compute selling price",
    )
    cost_currency: str = Field(
        default_factory=reference_currency,
        max_length=10,
        description="Currency of the product cost amount",
    )
    customs_rate_pct: Decimal | None = Field(
        default=None,
        ge=0,
        decimal_places=2,
        description=(
            "Customs rate percentage applied before margin. "
            "None → inherit Category.default_customs_rate_pct; "
            "unresolved rate makes the product non-publishable."
        ),
    )
    parent_product_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="products.id",
        index=True,
        description=(
            "Parent of this variant. A variant is a full product row (own SKU, "
            "price, stock, image); the parent is the storefront entry."
        ),
    )
    variant_options: dict[str, str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description='Option values of this variant, e.g. {"Taille": "M", "Couleur": "Noir"}',
    )
    has_variants: bool = Field(
        default=False,
        description="Indicates if the product has variants",
    )
    variants_optional: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default=sa_text("true")),
        description=(
            "The variants are options over the base product: the parent stays "
            "sellable as is (its own price and stock), a variant replaces it "
            "when the customer picks one (default for new products). False: "
            "the parent is only the storefront entry, a variant must be chosen."
        ),
    )
    price_extra: Decimal | None = Field(
        default=None,
        decimal_places=2,
        max_digits=12,
        description=(
            "Variant only (R9 / T6): supplement over the parent's fixed price "
            "(« i7 : + 10 000 »). When set, base_price = parent.base_price + "
            "price_extra, recomputed whenever the parent price changes; the "
            "storefront shows « + 10 000 » in the selector. None: the variant "
            "has a price of its own."
        ),
    )
    gift_card_amount: Decimal | None = Field(
        default=None,
        decimal_places=2,
        max_digits=12,
        description=(
            "Set: buying one unit of this product issues a gift card of this "
            "amount (reference currency) to the buyer once the order is paid "
            "(R8 / confort). The product is sold like any other (price, tax, "
            "availability « on_demand » since nothing ships)."
        ),
    )

    is_service: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=sa_text("false")),
        description=(
            "A service (installation, configuration, on-site setup) sold like "
            "an article: nothing ships. No stock nor supplier purchase, no "
            "weight, no freight nor customs, never on a grouped departure; "
            "fixed price (pricing_mode 'fixed'), always orderable "
            "(availability 'continuous'). Invoiced like any line, with the "
            "product's tax rate."
        ),
    )
    returnable: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default=sa_text("true")),
        description=(
            "Whether a consumer may return the article under the right of "
            "withdrawal (off: unsealed software, made to measure…). Services "
            "and gift cards are never returnable, whatever this says; a "
            "defect or a delivery error is always returnable."
        ),
    )

    # Generic supplier/vendor integration fields
    supplier_sku: str | None = Field(
        default=None,
        max_length=50,
        index=True,
        description="Supplier/vendor SKU identifier",
    )
    vendor_part_number: str | None = Field(
        default=None,
        max_length=100,
        index=True,
        description="Manufacturer part number",
    )
    manufacturer: str | None = Field(
        default=None,
        max_length=100,
        description="Product manufacturer",
    )
    supplier_name: str | None = Field(
        default=None,
        max_length=100,
        index=True,
        description="Name of the supplier/vendor (Ingram Micro, Tech Data, etc.)",
    )
    supplier_category: str | None = Field(
        default=None,
        max_length=255,
        description="Supplier's product category",
    )
    supplier_subcategory: str | None = Field(
        default=None,
        max_length=255,
        description="Supplier's product subcategory",
    )
    weight: float | None = Field(
        default=None,
        ge=0,
        description="Product weight in kg",
    )
    dimensions_length: float | None = Field(
        default=None,
        ge=0,
        description="Product length in cm",
    )
    dimensions_width: float | None = Field(
        default=None,
        ge=0,
        description="Product width in cm",
    )
    dimensions_height: float | None = Field(
        default=None,
        ge=0,
        description="Product height in cm",
    )
    supplier_image_url: str | None = Field(
        default=None,
        max_length=500,
        description="Product image URL from supplier",
    )
    supplier_spec_url: str | None = Field(
        default=None,
        max_length=500,
        description="Product specification URL from supplier",
    )
    supplier_quantity: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        decimal_places=2,
        description="Available quantity from supplier",
    )
    supplier_price: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        decimal_places=2,
        description="Price from supplier",
    )
    supplier_price_currency: str | None = Field(
        default=None,
        max_length=10,
        description="Currency of the supplier price (e.g., USD, EUR)",
    )
    last_supplier_sync: datetime | None = Field(
        default=None,
        description="Last synchronization timestamp with supplier",
    )
    supplier_missing_since: datetime | None = Field(
        default=None,
        index=True,
        description=(
            "First time the supplier stopped returning this SKU in a price & "
            "availability response. Cleared as soon as it reappears; past the "
            "delisting grace period the product is deactivated."
        ),
    )
    is_supplier_managed: bool = Field(
        default=False,
        description="Indicates if this product is managed by a supplier",
    )
    is_draft: bool = Field(
        default=False,
        index=True,
        description=(
            "Brouillon : créé par une synchronisation ou un import chez un "
            "fournisseur réglé « nouveaux articles en brouillon », jamais "
            "montré en vitrine tant que l'admin ne l'a pas publié. Les syncs "
            "et l'enrichissement continuent de l'alimenter."
        ),
    )
    supplier_place_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="places.id",
        index=True,
        description="Origin place when supplier-sourced (drives the first leg)",
    )
    overridden_fields: list[str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "Field names manually set by an admin. The supplier sync must not "
            "overwrite these — they are the admin's authoritative values."
        ),
    )
    identity_key: str | None = Field(
        default=None,
        max_length=200,
        index=True,
        description=(
            "Same-physical-item key across suppliers: canonical barcode "
            "('gtin:…'), else manufacturer + part number ('mpn:…'). Maintained "
            "automatically on every write (see identity listeners); drives the "
            "storefront grouping and the « autres offres »."
        ),
    )
    sale_price_cached: Decimal | None = Field(
        default=None,
        ge=0,
        decimal_places=2,
        index=True,
        description=(
            "Storefront list price materialized by the pricing service (no import "
            "leg): what the search filters, sorts and returns. Refreshed on every "
            "product write, when a rate/margin changes and nightly; None = not "
            "computed yet (the search prices it on the fly)."
        ),
    )
    sale_price_cached_at: datetime | None = Field(
        default=None, description="When sale_price_cached was last computed"
    )
    unit_cost_cached: Decimal | None = Field(
        default=None,
        ge=0,
        decimal_places=2,
        description=(
            "Unit cost price materialized with sale_price_cached, excl. tax, in "
            "the reference currency: purchase cost converted, plus insurance and "
            "customs in import mode (no import leg). None = cost unknown."
        ),
    )
    margin_cached: Decimal | None = Field(
        default=None,
        decimal_places=2,
        description=(
            "Unit margin excl. tax: price excl. tax − payment commission − "
            "unit_cost_cached. None = cost unknown."
        ),
    )
    margin_pct_cached: Decimal | None = Field(
        default=None,
        decimal_places=2,
        description="margin_cached as a share of the price excl. tax (taux de marque)",
    )
    last_enrichment_sync: datetime | None = Field(
        default=None,
        description="Last synchronization timestamp for enrichment data",
    )
    published_without_enrichment: bool = Field(
        default=False,
        description=(
            "Admin decision to show the product on the storefront without "
            "waiting for Icecat enrichment (file imports, items Icecat does "
            "not know). Manual products never need it."
        ),
    )
    is_enriched: bool = Field(
        default=False,
        description="Indicates if the product has been enriched with external data",
    )
    enrichment_supplier_id: str | None = Field(
        default=None,
        description="Identifier of the enrichment data supplier",
    )
    upc: str | None = Field(
        default=None,
        max_length=50,
        index=True,
        description="Universal Product Code (UPC) of the product",
    )
    ean: str | None = Field(
        default=None,
        max_length=50,
        index=True,
        description="European Article Number (EAN) of the product",
    )
    image_url: str | None = Field(
        default=None,
        max_length=500,
        description="Main image URL of the product",
    )
    gallery_urls: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]"),
        description=(
            "Additional image URLs (gallery), shown after the main image and "
            "before the Icecat pictures; media-library URLs or external"
        ),
    )
    release_date: str | None = Field(
        default=None, description="Release date of the product"
    )
    end_of_life_date: str | None = Field(
        default=None, description="End of life date of the product"
    )
    tax_rate_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="tax_rates.id",
        index=True,
        description="Tax rate applied to this product",
    )
    is_featured: bool = Field(
        default=False,
        index=True,
        description="Whether the product is highlighted in featured listings",
    )
    featured_position: int | None = Field(
        default=None,
        ge=0,
        description="Optional ordering position for featured listings",
    )
    featured_until: datetime | None = Field(
        default=None,
        description="Optional expiration date for featured visibility",
    )
    technical_specifications: list[dict[str, Any]] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Technical specifications extracted from Icecat",
    )
    features: list[str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Feature bullet points extracted from Icecat",
    )
    icecat_images: list[dict[str, Any]] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Icecat gallery metadata for the product",
    )
    #: Restock rule of the warehouse stock (place-less ``Inventory`` row), see
    #: ``app/features/inventory/services/restock.py``. ``None`` = the shop's
    #: default (setting ``restock_default_threshold``); ``0`` = no rule.
    restock_threshold: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description="Restock when local stock falls to this quantity (None: shop default, 0: never)",
    )
    #: Quantity to bring the local stock back to; ``None`` = twice the
    #: threshold.
    restock_target: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description="Local stock to restock up to (None: twice the threshold)",
    )


class ProductCreate(ProductBase, BaseCreate):
    """Represents product create."""

    # Internal category link (resolved from supplier_subcategory at sync time).
    # Declared on the create/update schemas — NOT on ProductBase — so the field
    # is actually carried through to the table model instead of being dropped.
    category_id: uuid.UUID | None = None


class ProductUpdate(ProductBase, BaseUpdate):
    """Represents product update."""

    name: str | None = None
    description: str | None = None
    base_price: Decimal | None = None
    pricing_mode: PricingMode | None = None
    availability_mode: AvailabilityMode | None = None
    sale_mode: SaleMode | None = None
    quote_price_hint: QuotePriceHint | None = None
    condition: ProductCondition | None = None
    condition_grade: str | None = None
    battery_health_pct: int | None = None
    os_licence: str | None = None
    warranty_months: int | None = None
    margin_rate_pct: Decimal | None = None
    cost_amount: Decimal | None = None
    cost_currency: str | None = None
    customs_rate_pct: Decimal | None = None
    has_variants: bool | None = None
    variants_optional: bool | None = None
    parent_product_id: uuid.UUID | None = None
    variant_options: dict[str, str] | None = None
    price_extra: Decimal | None = None
    gift_card_amount: Decimal | None = None
    is_service: bool | None = None
    returnable: bool | None = None
    category_id: uuid.UUID | None = None
    supplier_quantity: Decimal | None = None
    supplier_price: Decimal | None = None
    supplier_price_currency: str | None = None

    # Generic supplier fields (optional for updates)
    supplier_sku: str | None = None
    vendor_part_number: str | None = None
    manufacturer: str | None = None
    supplier_name: str | None = None
    supplier_category: str | None = None
    supplier_subcategory: str | None = None
    weight: float | None = None
    dimensions_length: float | None = None
    dimensions_width: float | None = None
    dimensions_height: float | None = None
    supplier_image_url: str | None = None
    supplier_spec_url: str | None = None
    last_supplier_sync: datetime | None = None
    supplier_missing_since: datetime | None = None
    is_supplier_managed: bool | None = None
    published_without_enrichment: bool | None = None
    supplier_place_id: uuid.UUID | None = None
    overridden_fields: list[str] | None = None
    tax_rate_id: uuid.UUID | None = None
    is_featured: bool | None = None
    featured_position: int | None = None
    featured_until: datetime | None = None
    technical_specifications: list[dict[str, Any]] | None = None
    features: list[str] | None = None
    icecat_images: list[dict[str, Any]] | None = None
    gallery_urls: list[str] | None = None


class Product(ProductBase, table=True):
    """Represents product."""

    __tablename__ = "products"
    __table_args__ = (
        # The featured listing: highlighted, not expired, in position order.
        Index(
            "ix_products_featured_active_window",
            "is_featured",
            "featured_until",
            "featured_position",
        ),
    )
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier for the product",
    )
    category_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="categories.id",
        index=True,
        description="Category ID of the product",
    )
    #: The brand sheet the manufacturer's name resolves to (lot BR); filled
    #: from ``manufacturer`` by the brand service, never typed by a supplier.
    brand_id: uuid.UUID | None = Field(
        default=None, foreign_key="brands.id", index=True, ondelete="SET NULL"
    )
    #: When the restock digest last listed this product (once per crossing
    #: of its threshold); cleared once the local stock is above it again.
    restock_alerted_at: datetime | None = Field(default=None)
    category: Category | None = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Product.category_id]",
            "lazy": "selectin",
        },
    )


#: Back-office figures a storefront visitor must never receive (see
#: app/core/field_visibility.py): purchase cost, supplier price, the rates of
#: the price formula and the margin computed from them.
PRODUCT_INTERNAL_FIELDS: frozenset[str] = frozenset(
    {
        "cost_amount",
        "cost_currency",
        "supplier_price",
        "supplier_price_currency",
        "margin_rate_pct",
        "customs_rate_pct",
        "overridden_fields",
        "unit_cost_cached",
        "margin_cached",
        "margin_pct_cached",
        # Restock rule of the warehouse (back-office only).
        "restock_threshold",
        "restock_target",
        # The back-office edits them; the storefront gets the resolved texts.
        "translations",
        "translation_status",
        "storefront_blockers",
    }
)


class ProductPublic(ProductBase, BasePublic):
    """Represents product public.

    The internal fields (:data:`PRODUCT_INTERNAL_FIELDS`) are only serialized
    for a superuser's request.
    """

    # Deliberately unannotated: an annotated return type would replace the
    # model's properties in the OpenAPI schema (and the generated TS types).
    @model_serializer(mode="wrap")
    def _hide_internal_fields(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]  # noqa: ANN202
        return redact(handler(self), PRODUCT_INTERNAL_FIELDS)

    id: uuid.UUID
    category_id: uuid.UUID | None = None

    # Generic supplier fields (exposed in public API)
    supplier_sku: str | None = None
    vendor_part_number: str | None = None
    manufacturer: str | None = None
    #: Product page only: its brand page, when the sheet is validated and
    #: shown (lot BR) — the manufacturer's name links to it.
    brand_name: str | None = None
    brand_slug: str | None = None
    #: The page's slug (``/produit/<id>/<slug>``), from the name in the
    #: shop's source language: the same address in every language.
    slug: str | None = None
    supplier_name: str | None = None
    supplier_category: str | None = None
    supplier_subcategory: str | None = None
    weight: float | None = None
    dimensions_length: float | None = None
    dimensions_width: float | None = None
    dimensions_height: float | None = None
    supplier_image_url: str | None = None
    supplier_spec_url: str | None = None
    last_supplier_sync: datetime | None = None
    supplier_missing_since: datetime | None = None
    is_supplier_managed: bool = False
    #: Admin listing only: why the storefront does not show the product
    #: (``publication.storefront_blockers``), empty when it does; ``None`` =
    #: not computed by this endpoint.
    storefront_blockers: list[str] | None = None
    #: Search listings group the same physical item sold by several
    #: suppliers behind its cheapest offer: how many offers this entry stands
    #: for (1 = no sibling).
    offers_count: int = 1
    #: Warehouse stock (place-less ``Inventory`` row). ``None`` = not computed
    #: by this endpoint; storefront endpoints always fill it.
    local_quantity: Decimal | None = None
    #: What the checkout will accept: local + supplier stock (the latter only
    #: when the product has a supplier). ``None`` = not computed.
    available_quantity: Decimal | None = None
    #: Active variants of a parent product (0 for a plain product).
    variants_count: int = 0
    #: Sellable stock by location (variants included for a parent): held in
    #: our warehouse (« chez nous ») / at the supplier (longer delivery).
    #: ``None`` = not computed by this endpoint.
    stock_local: Decimal | None = None
    stock_supplier: Decimal | None = None
    #: A promotion lowers the customer's price: their usual price (struck
    #: through), the promotion's name and end. None without promotion.
    regular_price: Decimal | None = None
    promotion_name: str | None = None
    promotion_ends_at: datetime | None = None

    @computed_field
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing`` (R9 / T3)."""
        return translation_status(
            self.translations,
            {f: getattr(self, f, None) for f in PRODUCT_FIELDS},
            PRODUCT_FIELDS,
        )


class ProductsPublic(Page[ProductPublic]):
    """Represents products public."""


class ProductSearchRequest(SQLModel):
    """Represents product search request."""

    q: str | None = Field(default=None, max_length=200)
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(default=None, max_length=100)
    #: The brand page (lot BR): products linked to this brand sheet.
    brand_id: uuid.UUID | None = None
    price_min: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    price_max: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    specs: dict[str, Any] = Field(default_factory=dict)
    in_stock: bool | None = None
    stock: StockLocation | None = Field(
        default=None,
        description=(
            "local = in stock in our warehouse ; supplier = available at the "
            "supplier (longer delivery)"
        ),
    )
    condition: ProductCondition | None = Field(
        default=None, description="Only new or only refurbished items"
    )
    sort: SearchSort = Field(
        default=SearchSort.RELEVANCE,
        description="relevance, price_asc, price_desc or newest (newest first on ties)",
    )
    limit: int = Field(default=24, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
    group_offers: bool = Field(
        default=True,
        description=(
            "Show a same physical item sold by several suppliers once, by its "
            "cheapest offer (offers_count tells how many it stands for)"
        ),
    )
    with_facets: bool = Field(
        default=True,
        description=(
            "Compute the facets (manufacturers, categories, price ranges, "
            "stock, condition). A page that shows no filter (the brand page) "
            "sends false: four aggregate queries fewer, facets left empty"
        ),
    )


class ProductSearchFacets(SQLModel):
    """Represents product search facets."""

    manufacturers: dict[str, int] = Field(default_factory=dict)
    categories: dict[str, int] = Field(default_factory=dict)
    price_ranges: dict[str, int] = Field(default_factory=dict)
    #: Results in stock ``local`` (our warehouse) / ``supplier``.
    stock: dict[str, int] = Field(default_factory=dict)
    #: Results ``new`` / ``refurbished``.
    conditions: dict[str, int] = Field(default_factory=dict)


class ProductSearchBrandPage(SQLModel):
    """The brand page of the filtered manufacturer (« Voir la page HP »)."""

    name: str
    slug: str


class ProductSearchResponse(Page[ProductPublic]):
    """Represents product search response."""

    facets: ProductSearchFacets = Field(default_factory=ProductSearchFacets)
    #: No product has the words searched: these names only resemble them.
    approximate: bool = False
    #: With a manufacturer filter: the page of its brand, under whatever
    #: spelling or alias the filter names it; None when the shop lists none.
    brand_page: ProductSearchBrandPage | None = None


class ProductSuggestResponse(SQLModel):
    """A few products under the search field, as the visitor types."""

    data: list[ProductPublic] = Field(default_factory=list)
    approximate: bool = False


class ProductOfferPublic(SQLModel):
    """One supplier's offer for a physical item (product page « autres offres »)."""

    product_id: uuid.UUID
    name: str
    is_current: bool = False
    supplier_name: str | None = None
    supplier_label: str | None = None
    is_domestic: bool = False
    pricing_mode: PricingMode = PricingMode.IMPORT
    sale_price: Decimal
    supplier_quantity: Decimal
    local_quantity: Decimal = Decimal("0.00")
    available_quantity: Decimal = Decimal("0.00")
    in_stock: bool
    image_url: str | None = None


class ProductOffersResponse(SQLModel):
    """Every storefront offer of the same item, the current product included."""

    product_id: uuid.UUID
    identity_key: str | None = None
    offers: list[ProductOfferPublic] = Field(default_factory=list)
    cheapest_product_id: uuid.UUID | None = None


class ProductFeatureRequest(SQLModel):
    """Represents product feature request payload."""

    featured_position: int | None = Field(default=None, ge=0)
    featured_until: datetime | None = None


# ---------------------------------------------------------------------------
# identity_key maintenance: every write path (sync, import, admin, merge) goes
# through the ORM, so a mapper event keeps the column right without each CRUD
# having to know about it.
# ---------------------------------------------------------------------------


def _stamp_identity_key(_mapper: Any, _connection: Any, target: Product) -> None:
    from app.features.product.services.identity import product_identity_key

    target.identity_key = product_identity_key(target)


event.listen(Product, "before_insert", _stamp_identity_key)
event.listen(Product, "before_update", _stamp_identity_key)


def _normalize_service(_mapper: Any, _connection: Any, target: Product) -> None:
    """A service article ships nothing (owner decision of 01/12/2026): its
    price is the one the admin typed, it is always orderable, and it has no
    weight nor dimensions the freight could read — on every write path."""
    if not target.is_service:
        return
    target.pricing_mode = PricingMode.FIXED
    target.availability_mode = AvailabilityMode.CONTINUOUS
    target.gift_card_amount = None
    target.weight = None
    target.dimensions_length = None
    target.dimensions_width = None
    target.dimensions_height = None


event.listen(Product, "before_insert", _normalize_service)
event.listen(Product, "before_update", _normalize_service)
