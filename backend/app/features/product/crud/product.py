# mypy: disable-error-code="arg-type,assignment,operator"

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import String, Text, and_, case, cast, func, literal, null, or_
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import (
    flag_modified,
    instance_state,
    set_committed_value,
)
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.crud import CrudBase
from app.features.inventory.services.availability import (
    available_quantity_expression,
    local_stock_expression,
    supplier_stock_expression,
)
from app.features.product.models.brand import Brand, BrandAlias
from app.features.product.models.price_history import (
    REASON_PRODUCT_WRITE,
    price_change_entry,
)
from app.features.product.models.product import (
    Product,
    ProductCreate,
    ProductUpdate,
)
from app.features.product.models.product_spec import ProductSpec
from app.features.product.services.brand_names import (
    brand_key,
    brand_key_sql,
    listed_brand_conditions,
    listed_brand_for_name,
)
from app.features.product.services.category_tree import (
    product_in_navigation_condition,
)
from app.features.product.services.identity import (
    gtin_variants,
    normalize_text_key,
    product_identity_key,
)
from app.features.product.services.pricing import (
    CurrencyRateMissing,
    PricingContext,
)
from app.features.product.services.publication import (
    content_ready_condition,
    publication_conditions,
)
from app.features.product.services.sale_mode import (
    hidden_price_condition,
    quote_condition,
)
from app.features.product.services.variants import (
    active_variants_of_enclosing_product,
)

logger = logging.getLogger(__name__)


def margin_values(context: PricingContext, product: Product) -> dict[str, Any]:
    """Cost price and margin to store next to ``sale_price_cached``."""
    try:
        figures = context.margin(product, product.sale_price_cached)
    except Exception as exc:  # noqa: BLE001 - never blocks a price write
        logger.warning("Margin not computed for product %s: %s", product.id, exc)
        figures = None
    return {
        "unit_cost_cached": figures.unit_cost if figures else None,
        "margin_cached": figures.margin_amount if figures else None,
        "margin_pct_cached": figures.margin_pct if figures else None,
    }


def stamp_margin(context: PricingContext, product: Product) -> None:
    for name, value in margin_values(context, product).items():
        setattr(product, name, value)


_TSQUERY_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
#: Letters (for ``\w``) that ``unaccent`` turns into an apostrophe: the
#: Tahitian ʻeta (« Papeʻete », « Faʻaʻā ») and its look-alikes. The indexed
#: text is split there by the ``simple`` parser (« pape », « ete ») — the
#: query is split the same way, so the words match and no quote is produced
#: inside a tsquery lexeme.
_APOSTROPHE_LETTERS = str.maketrans(dict.fromkeys("ʹʻʼʽˈ", " "))

#: Word similarity (pg_trgm) a name needs to be offered when the words of the
#: query match nothing: « samsng » ↔ « Samsung » is 0.57, « clavir » 0.71.
FUZZY_SIMILARITY = 0.45


def search_words(query_text: str) -> list[str]:
    """The words of ``query_text``, each searched as a prefix.

    Split on anything that is not a letter or a digit, so a reference such
    as ``i5-8500`` searches ``i5`` and ``8500`` — both lexemes the ``simple``
    parser also emits for the indexed text. Empty when the query holds no
    letter or digit (the caller then applies no text filter).
    """
    words = query_text.translate(_APOSTROPHE_LETTERS)
    return [t.lower() for t in _TSQUERY_TOKEN_RE.findall(words)]


def prefix_tsquery_sql(words: list[str]) -> Any:
    """``to_tsquery`` matching every word as a prefix, built in SQL:
    ``["hp", "elited"]`` → ``'hp':* & 'elited':*``, each word unaccented
    **before** it is quoted. ``unaccent`` maps a few letters to punctuation
    (ŉ → ``'n``, ː → ``:``, ⑴ → ``(1)``): produced inside a quoted lexeme,
    with the quote doubled, they are plain characters for the tsquery
    parser — produced on the whole quoted text they were a syntax error, a
    500 for the visitor. The index side is unaccented the same way."""
    quoted = [
        func.concat("'", func.replace(func.shop_unaccent(word), "'", "''"), "':*")
        for word in words
    ]
    return func.to_tsquery("simple", func.concat_ws(" & ", *quoted))


#: Key, in a product's ``InstanceState.info``, of the display price it carries:
#: ``(reference base_price, displayed price)``.
_DISPLAY_PRICE_KEY = "display_price"


def show_display_price(product: Product, price: Decimal) -> None:
    """Show ``price`` as the product's ``base_price`` without changing the row.

    Set as already-committed state (nothing to flush), and remembered with the
    reference price it hides, so a write that later starts from this instance
    restores the reference first (:func:`restore_reference_price`).
    """
    state = instance_state(product)
    marker = state.info.get(_DISPLAY_PRICE_KEY)
    if marker is not None and state.dict.get("base_price") == marker[1]:
        state.info[_DISPLAY_PRICE_KEY] = (marker[0], price)  # Same reference.
    elif "base_price" in state.dict:
        state.info[_DISPLAY_PRICE_KEY] = (state.dict["base_price"], price)
    # (Not loaded: no reference known to restore; rows are always read whole.)
    set_committed_value(product, "base_price", price)


def restore_reference_price(product: Product, *, for_write: bool = True) -> None:
    """Put back the reference ``base_price`` a display price hides.

    - Untouched since it was shown: the reference becomes the in-memory and
      committed value again, so pricing starts from it and an edit to any
      value — the displayed one included — is seen as a change.
    - Assigned since (``for_write``): the assigned value is kept and flagged
      modified, so it is written even when it equals the displayed price
      (SQLAlchemy compares it with the committed value, the display price,
      and would otherwise leave it out of the ``UPDATE``).
    - Expired or reloaded since: the database value is current, nothing to do.
    """
    state = instance_state(product)
    marker = state.info.pop(_DISPLAY_PRICE_KEY, None)
    if marker is None:
        return
    reference, shown = marker
    if "base_price" in state.committed_state:
        if for_write:
            flag_modified(product, "base_price")
        return
    if "base_price" in state.dict and state.dict["base_price"] == shown:
        set_committed_value(product, "base_price", reference)


class ProductCrud(CrudBase[Product, ProductCreate, ProductUpdate]):
    """Represents product crud."""

    async def _apply_runtime_sale_prices(
        self,
        session: AsyncSession,
        products: list[Product],
    ) -> None:
        """Apply runtime pricing on top of persisted products.

        One :class:`PricingContext` per call: the referentials are loaded once
        and every price is computed in memory, whatever the number of rows.

        The display price is set as already-committed state
        (``set_committed_value``), never as a change: assigning
        ``product.base_price`` marked the row dirty, and the next autoflush
        wrote ``UPDATE products`` for every row shown — row locks a storefront
        read then held until its request ended, queuing other visitors, the
        pricing refresh, the supplier sync and the checkout behind it (and a
        later commit in the same session would have stored the sale price as
        the reference price).
        """
        if not products:
            return

        try:
            context = await PricingContext.for_session(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to apply runtime pricing: %s", exc)
            return
        for product in products:
            # Priced again (same instance read twice in the session): from
            # the reference, never from the price already shown.
            restore_reference_price(product, for_write=False)
            try:
                show_display_price(product, context.price(product))
            except CurrencyRateMissing as exc:
                # One article whose currency has no rate used to fail the
                # whole request (500): it is shown unpriced, and is neither
                # opened nor sold (publication_blockers).
                logger.warning("Product %s left unpriced: %s", product.id, exc)
                show_display_price(product, Decimal("0"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to apply runtime pricing: %s", exc)
                return

    # -- materialized storefront price ----------------------------------------

    async def _stamp_cached_price(
        self, session: AsyncSession, record: Product | None
    ) -> None:
        """Materialize the storefront list price on a product being written.

        Runs before the caller's commit, so the cached price lands in the same
        transaction as the change that made it stale. A missing currency rate
        leaves it ``None`` (the product is not publishable anyway); any other
        failure is logged and never blocks the write.
        """
        if record is None:
            return
        # Read through ``read`` (runtime pricing): price from the reference.
        restore_reference_price(record)
        if getattr(record, "has_variants", False) and not getattr(
            record, "variants_optional", False
        ):
            # The parent is never sold: its price and margin are the cheapest
            # variant's (« à partir de »), never computed from its own row.
            # (With optional variants the parent is the base configuration,
            # priced like any product.)
            from app.features.product.services.variants import (
                refresh_parent_from_variants,
            )

            await refresh_parent_from_variants(session, record)
            return
        previous = record.sale_price_cached
        try:
            context = await PricingContext.for_session(session)
            record.sale_price_cached = context.price(record)
        except CurrencyRateMissing as exc:
            logger.warning(
                "Cached price left unset for product %s: %s",
                getattr(record, "id", None),
                exc,
            )
            record.sale_price_cached = None
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Cached price not refreshed for product %s: %s",
                getattr(record, "id", None),
                exc,
            )
            return
        record.sale_price_cached_at = datetime.now(UTC)
        stamp_margin(context, record)
        entry = price_change_entry(
            record.id, previous, record.sale_price_cached, reason=REASON_PRODUCT_WRITE
        )
        if entry is not None:
            session.add(entry)

    async def after_create(
        self,
        session: AsyncSession,
        *,
        record: Product | None = None,
        data: Any,
        user: Any | None,
    ) -> None:
        """Materialize the list price of a freshly created product."""
        await self._stamp_cached_price(session, record)

    async def after_update(
        self,
        session: AsyncSession,
        *,
        data: Any,
        record: Product | None = None,
        id: uuid.UUID | None = None,
        user: Any | None,
    ) -> None:
        """Re-materialize the list price after any product update."""
        await self._stamp_cached_price(session, record)

    async def refresh_cached_prices(
        self,
        session: AsyncSession,
        products: list[Product],
        *,
        context: PricingContext,
        reason: str = "refresh",
    ) -> int:
        """Recompute ``sale_price_cached`` for ``products`` (no commit).

        Returns how many rows were priced; rows whose currency has no rate
        are set to ``None``. Every change is journaled under ``reason``.
        """
        now = datetime.now(UTC)
        priced = 0
        for product in products:
            restore_reference_price(product)
            previous = product.sale_price_cached
            try:
                product.sale_price_cached = context.price(product)
                priced += 1
            except CurrencyRateMissing:
                product.sale_price_cached = None
            product.sale_price_cached_at = now
            stamp_margin(context, product)
            session.add(product)
            entry = price_change_entry(
                product.id, previous, product.sale_price_cached, reason=reason
            )
            if entry is not None:
                session.add(entry)
        return priced

    async def update_draft(
        self,
        session: AsyncSession,
        *,
        id: uuid.UUID,
        data: ProductUpdate | dict[str, Any],
        user: Any | None = None,
        record: Product | None = None,
    ) -> Product:
        """Update from the reference price, never from a displayed one.

        Admin edits load the product through :meth:`read`, which shows the
        runtime sale price as ``base_price``: the reference comes back before
        the payload is applied, so a new reference equal to the displayed
        price is still written and the cached price is computed from the
        stored reference.
        """
        target = record if record is not None else await session.get(Product, id)
        if target is not None:
            restore_reference_price(target)
        return await super().update_draft(
            session, id=id, data=data, user=user, record=target
        )

    async def read(
        self,
        session: AsyncSession,
        *,
        id: uuid.UUID,
        user: Any | None = None,
        read_event: bool = False,
    ) -> Product | Any:
        """Read one product and apply runtime pricing."""
        record = await super().read(
            session,
            id=id,
            user=user,
            read_event=read_event,
        )
        if isinstance(record, Product):
            await self._apply_runtime_sale_prices(session, [record])
        return record

    async def read_multi(
        self,
        session: AsyncSession,
        *,
        statement: Any | None = None,
        skip: int = 0,
        limit: int = 0,
        ids: list[uuid.UUID] | None = None,
        include_archived: bool = False,
        filter: Any = None,
        order_by: Any | None = None,
        user: Any | None = None,
        read_event: bool = False,
    ) -> dict[str, Any]:
        """Read multiple products and apply runtime pricing."""
        result = await super().read_multi(
            session,
            statement=statement,
            skip=skip,
            limit=limit,
            ids=ids,
            include_archived=include_archived,
            filter=filter,
            order_by=order_by,
            user=user,
            read_event=read_event,
        )
        data = result.get("data", [])
        if isinstance(data, list) and data:
            await self._apply_runtime_sale_prices(session, data)
        return result

    async def get_by_supplier_sku(
        self,
        session: AsyncSession,
        supplier_sku: str,
        supplier_name: str | None = None,
        supplier_managed_only: bool = True,
    ) -> Product | None:
        """Get a product by supplier identity.

        By default, only supplier-managed products are returned to avoid
        accidentally mutating manual products during supplier sync jobs.

        Note: ``is_active`` is intentionally NOT filtered here. Sync jobs must
        be able to re-find products that were previously deactivated (e.g.
        below sync thresholds) so they can re-activate them when pricing or
        availability comes back into bounds.
        """
        conditions = [
            Product.supplier_sku == supplier_sku,
        ]

        if supplier_managed_only:
            conditions.append(col(Product.is_supplier_managed).is_(True))

        if supplier_name:
            conditions.append(Product.supplier_name == supplier_name)

        statement = select(Product).where(*conditions)
        result = await session.exec(statement)
        return result.first()

    async def list_by_supplier_sku(
        self,
        session: AsyncSession,
        *,
        supplier_name: str,
        supplier_sku: str,
    ) -> list[Product]:
        """Every product of ``supplier_name`` carrying ``supplier_sku``, manual or not.

        Used by the sync resolution: a product typed by hand and linked to the
        supplier is a legitimate match for that supplier's import.
        """
        statement = select(Product).where(
            Product.supplier_name == supplier_name,
            Product.supplier_sku == supplier_sku,
        )
        result = await session.exec(statement)
        return list(result.all())

    async def find_by_identity(
        self,
        session: AsyncSession,
        *,
        supplier_name: str,
        ean: str | None = None,
        upc: str | None = None,
        manufacturer: str | None = None,
        vendor_part_number: str | None = None,
    ) -> tuple[list[Product], str | None]:
        """Candidates of ``supplier_name`` matching the item's identity keys.

        Two levels, the first that yields anything wins: the barcode (EAN /
        UPC, every equivalent writing, against both columns), then the
        manufacturer + manufacturer part number pair (case and surrounding
        spaces ignored). Returns ``(candidates, key)`` with ``key`` in
        ``"gtin"`` / ``"manufacturer_part"`` / ``None``. Inactive products
        are included: a delisted article that comes back must be recognised.
        """
        variants = gtin_variants(ean) | gtin_variants(upc)
        if variants:
            statement = select(Product).where(
                Product.supplier_name == supplier_name,
                or_(
                    func.trim(col(Product.ean)).in_(variants),
                    func.trim(col(Product.upc)).in_(variants),
                ),
            )
            rows = list((await session.exec(statement)).all())
            if rows:
                return rows, "gtin"

        maker = normalize_text_key(manufacturer)
        part = normalize_text_key(vendor_part_number)
        if maker and part:
            statement = select(Product).where(
                Product.supplier_name == supplier_name,
                func.lower(func.trim(col(Product.manufacturer))) == maker,
                func.lower(func.trim(col(Product.vendor_part_number))) == part,
            )
            rows = list((await session.exec(statement)).all())
            if rows:
                return rows, "manufacturer_part"

        return [], None

    @staticmethod
    def storefront_conditions() -> list[Any]:
        """SQL: what the storefront may show (active, with content, publishable)."""
        return [
            col(Product.is_active).is_(True),
            col(Product.is_admin_active).is_(True),
            # Variants are reached through their parent, never listed alone.
            col(Product.parent_product_id).is_(None),
            content_ready_condition(),
            *publication_conditions(),
        ]

    async def find_offers(
        self, session: AsyncSession, product: Product
    ) -> list[Product]:
        """Other storefront products that are the same physical item.

        Siblings across *all* suppliers (one product per source is the model:
        the customer compares them here), matched on the indexed
        ``identity_key`` (canonical barcode, else manufacturer + part number).
        Returns the siblings only, without runtime pricing.
        """
        key = getattr(product, "identity_key", None) or product_identity_key(product)
        if not key:
            return []
        statement = (
            select(Product)
            .where(
                col(Product.id) != product.id,
                col(Product.identity_key) == key,
                *self.storefront_conditions(),
            )
            .order_by(col(Product.created_at).asc())
        )
        return list((await session.exec(statement)).all())

    async def get_supplier_products(
        self,
        session: AsyncSession,
        supplier_name: str,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Product]:
        """Get all products from a specific supplier, optionally filtered by category"""
        conditions = [
            Product.supplier_name == supplier_name,
            col(Product.is_supplier_managed).is_(True),
            col(Product.is_active).is_(True),
        ]

        if category:
            conditions.append(Product.supplier_category == category)

        statement = (
            select(Product)
            .where(*conditions)
            .order_by(col(Product.created_at).desc())
            .limit(limit)
            .offset(offset)
        )

        result = await session.exec(statement)
        return list(result.all())

    async def get_products_needing_sync(
        self,
        session: AsyncSession,
        supplier_name: str | None = None,
        hours_threshold: int = 24,
    ) -> list[Product]:
        """Get supplier products that need synchronization (old or never synced)"""
        threshold_time = datetime.now(UTC) - timedelta(hours=hours_threshold)

        conditions = [
            col(Product.is_supplier_managed).is_(True),
            col(Product.is_active).is_(True),
            (col(Product.last_supplier_sync).is_(None))
            | (Product.last_supplier_sync < threshold_time),
        ]

        if supplier_name:
            conditions.append(Product.supplier_name == supplier_name)

        statement = select(Product).where(*conditions)

        result = await session.exec(statement)
        return list(result.all())

    async def update_supplier_sync_time(
        self,
        session: AsyncSession,
        product_id: str,
        sync_time: datetime | None = None,
    ) -> Product | None:
        """Update the last sync time for a supplier product"""
        if sync_time is None:
            sync_time = datetime.now(UTC)

        product = await session.get(self.model, product_id)
        if not product:
            return None

        product.last_supplier_sync = sync_time
        session.add(product)
        await session.commit()
        await session.refresh(product)

        return product

    async def get_by_vendor_part_number(
        self,
        session: AsyncSession,
        vendor_part_number: str,
        manufacturer: str | None = None,
    ) -> Product | None:
        """Get a product by vendor part number and optionally manufacturer"""
        conditions = [
            Product.vendor_part_number == vendor_part_number,
            col(Product.is_active).is_(True),
        ]

        if manufacturer:
            conditions.append(Product.manufacturer == manufacturer)

        statement = select(Product).where(*conditions)
        result = await session.exec(statement)
        return result.first()

    async def get_featured(
        self,
        session: AsyncSession,
        *,
        limit: int = 10,
    ) -> list[Product]:
        """Get featured products ordered by explicit position first."""
        now = datetime.now(UTC)
        statement = (
            select(Product)
            .where(
                col(Product.is_active).is_(True),
                col(Product.is_admin_active).is_(True),
                col(Product.parent_product_id).is_(None),
                content_ready_condition(),
                col(Product.is_featured).is_(True),
                (
                    col(Product.featured_until).is_(None)
                    | (Product.featured_until >= now)
                ),
                *publication_conditions(),
            )
            .order_by(
                col(Product.featured_position).is_(None),
                col(Product.featured_position).asc(),
                col(Product.created_at).desc(),
            )
            .limit(limit)
        )
        result = await session.exec(statement)
        products = list(result.all())
        await self._apply_runtime_sale_prices(session, products)
        return products

    async def set_featured(
        self,
        session: AsyncSession,
        *,
        product_id: uuid.UUID,
        featured_position: int | None = None,
        featured_until: datetime | None = None,
        user: Any | None = None,
    ) -> Product:
        """Mark a product as featured."""
        product = await self.read(session, id=product_id, user=user)
        return await self.update(
            session,
            id=product_id,
            record=product,
            data={
                "is_featured": True,
                "featured_position": featured_position,
                "featured_until": featured_until,
            },
            user=user,
        )

    async def clear_featured(
        self,
        session: AsyncSession,
        *,
        product_id: uuid.UUID,
        user: Any | None = None,
    ) -> Product:
        """Remove featured flag from a product."""
        product = await self.read(session, id=product_id, user=user)
        return await self.update(
            session,
            id=product_id,
            record=product,
            data={
                "is_featured": False,
                "featured_position": None,
                "featured_until": None,
            },
            user=user,
        )

    @staticmethod
    def _spec_owner_condition() -> Any:
        """SQL: a ``product_specs`` row of the enclosing product — or of one of
        its active variants, whose changed characteristic (« i7 » on an i5
        machine) must find the listed parent."""
        _child, variant_ids = active_variants_of_enclosing_product()
        return or_(
            col(ProductSpec.product_id) == col(Product.id),
            col(ProductSpec.product_id).in_(variant_ids),
        )

    @classmethod
    def _spec_condition(cls, key: str, expected: Any) -> Any | None:
        """SQL for one ``specs`` filter, against the ``product_specs`` projection.

        ``<key>_min`` → ``value_numeric >= n``; ``<key>`` with a list or a
        scalar → ``value_text IN (...)`` (values are stored lowercased), or
        ``value_numeric ==`` when the value parses as a number. The rows of
        the product's active variants count as its own.
        """
        key_text = str(key).strip().lower()
        if not key_text:
            return None

        if key_text.endswith("_min"):
            try:
                minimum = Decimal(str(expected))
            except Exception:  # noqa: BLE001
                return None
            spec_key = key_text[: -len("_min")]
            return (
                select(ProductSpec.id)
                .where(
                    cls._spec_owner_condition(),
                    col(ProductSpec.spec_key) == spec_key,
                    col(ProductSpec.value_numeric) >= minimum,
                )
                .exists()
            )

        values = (
            list(expected) if isinstance(expected, list | tuple | set) else [expected]
        )
        texts = [str(v).strip().lower() for v in values if str(v).strip()]
        if not texts:
            return None
        numbers: list[Decimal] = []
        for text in texts:
            try:
                numbers.append(Decimal(text))
            except Exception:  # noqa: BLE001
                continue
        value_match = col(ProductSpec.value_text).in_(texts)
        if numbers:
            value_match = or_(value_match, col(ProductSpec.value_numeric).in_(numbers))
        return (
            select(ProductSpec.id)
            .where(
                cls._spec_owner_condition(),
                col(ProductSpec.spec_key) == key_text,
                value_match,
            )
            .exists()
        )

    @staticmethod
    def _search_text(table: Any) -> Any:
        """The text the full-text search reads on a ``products`` row (or an
        alias of it). Matches ``ix_products_search_fts`` exactly: `||`
        (IMMUTABLE) instead of concat_ws (STABLE) so the same expression can
        be used in the index definition. The English translation is indexed
        too (R9 / T3) — the only other shipped language."""
        english = table.c.translations.op("->")(literal("en"))
        return (
            func.coalesce(table.c.name, "")
            .op("||")(" ")
            .op("||")(func.coalesce(table.c.description, ""))
            .op("||")(" ")
            .op("||")(func.coalesce(table.c.manufacturer, ""))
            .op("||")(" ")
            .op("||")(func.coalesce(table.c.vendor_part_number, ""))
            .op("||")(" ")
            .op("||")(func.coalesce(english.op("->>")(literal("name")), ""))
            .op("||")(" ")
            .op("||")(func.coalesce(english.op("->>")(literal("description")), ""))
        )

    @classmethod
    def _search_document(cls, table: Any) -> Any:
        """The indexed tsvector: matches ``ix_products_search_fts`` exactly."""
        return func.to_tsvector("simple", func.shop_unaccent(cls._search_text(table)))

    @staticmethod
    def _search_order(sort: str, rank: Any) -> list[Any]:
        """ORDER BY of a search page; the newest first breaks ties."""
        price = col(Product.sale_price_cached)
        newest = col(Product.created_at).desc().nulls_last()
        if sort in ("price_asc", "price_desc"):
            # Sold on quote: last, whatever their price (a hidden price must
            # not be read from where the article lands in the list).
            shown = case((hidden_price_condition(), null()), else_=price)
            by_price = shown.asc() if sort == "price_asc" else shown.desc()
            return [quote_condition().asc(), by_price.nulls_last(), newest]
        if sort == "newest":
            return [newest]
        return [rank.desc().nulls_last(), newest]

    async def search_products(
        self,
        session: AsyncSession,
        *,
        q: str | None = None,
        category_id: uuid.UUID | None = None,
        manufacturer: str | None = None,
        brand_id: uuid.UUID | None = None,
        price_min: Decimal | None = None,
        price_max: Decimal | None = None,
        specs: dict[str, Any] | None = None,
        in_stock: bool | None = None,
        stock: str | None = None,
        condition: str | None = None,
        limit: int = 24,
        offset: int = 0,
        group_offers: bool = True,
        sort: str = "relevance",
        with_facets: bool = True,
    ) -> dict[str, Any]:
        """Search products entirely in SQL: filters, grouping, page and facets.

        Prices come from ``sale_price_cached`` (materialized by the pricing
        service), so the price filter, the choice of the cheapest offer per
        ``identity_key`` and the facets are computed by the database; the
        cost of a search follows the page size, not the catalog size. Rows
        not yet priced (``NULL``) that land in the page are priced in memory;
        the search never writes (the pricing task persists the price).

        With ``group_offers`` (the storefront default), a same physical item
        sold by several suppliers appears once, by its cheapest offer (in
        stock first at equal price); ``offers_counts`` tells how many offers
        each returned entry stands for.

        Accents never matter (« ecran » finds « Écran »). When the words match
        nothing, a second pass looks for names that *resemble* the query
        (typos: « samsng ») and the result says ``approximate``.

        ``sort``: ``relevance`` (default), ``price_asc``, ``price_desc`` or
        ``newest``.
        """
        conditions: list[Any] = list(self.storefront_conditions())
        text_conditions: list[Any] = []

        words = search_words(q or "")
        rank_expr: Any = null()
        if words:
            # GIN FTS path — expression matches ix_products_search_fts exactly.
            search_doc = self._search_document(Product.__table__)  # type: ignore[attr-defined]
            # Every word is matched as a prefix (« 242 » finds 242S9, « EliteD »
            # EliteDesk): plainto_tsquery only matched whole lexemes, which read
            # like an exact-match search on references and model names.
            ts_q = prefix_tsquery_sql(words)
            # A variant that changes a characteristic of its parent (« i7 »
            # on an i5 machine) finds the parent, the listed entry: its name,
            # its texts and its option values are searched too (a correlated
            # lookup on the few variants of each row, not on the index).
            child, variant_ids = active_variants_of_enclosing_product()
            variant_text = (
                self._search_text(child)
                .op("||")(" ")
                .op("||")(func.coalesce(cast(child.c.variant_options, Text), ""))
            )
            variant_doc = func.to_tsvector("simple", func.shop_unaccent(variant_text))
            text_conditions.append(
                or_(
                    search_doc.op("@@")(ts_q),
                    variant_ids.where(variant_doc.op("@@")(ts_q)).exists(),
                )
            )
            rank_expr = func.ts_rank(search_doc, ts_q)

        if category_id is not None:
            # « Réseau » lists WiFi and its access points too, and the main
            # category of each of its mirrors (« Composants » shows
            # « Stockage › SSD interne » through its mirror).
            conditions.append(product_in_navigation_condition(category_id))
        manufacturer_brand: Brand | None = None
        if manufacturer:
            # A spelling of a shown sheet (its name as the facet shows it, an
            # alias, the same key: « HP Inc. », « Hewlett-Packard ») filters on
            # the brand, like the « See the brand page » link (lot BR).
            # Another name is free text (« HP » no longer finds « HPE »; %
            # and _ are text): sheets to validate or hidden show their
            # products under the supplier's text, in the facet too.
            name = manufacturer.strip()
            manufacturer_brand = await listed_brand_for_name(session, name)
            if manufacturer_brand is not None:
                conditions.append(self._brand_filter_condition(manufacturer_brand))
            else:
                pattern = (
                    name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                conditions.append(
                    col(Product.manufacturer).ilike(f"%{pattern}%", escape="\\")
                )
        if brand_id is not None:
            conditions.append(col(Product.brand_id) == brand_id)
        # Sellable stock = warehouse + supplier, as the checkout counts it.
        if in_stock is True:
            conditions.append(available_quantity_expression() > 0)
        elif in_stock is False:
            conditions.append(available_quantity_expression() <= 0)
        # Where the stock is: our warehouse, or the supplier.
        if stock == "local":
            conditions.append(local_stock_expression() > 0)
        elif stock == "supplier":
            conditions.append(supplier_stock_expression() > 0)
        if condition:
            conditions.append(col(Product.condition) == condition)
        if price_min is not None or price_max is not None:
            # A hidden price never answers a price filter (bisecting the
            # bounds would read it back).
            conditions.append(~hidden_price_condition())
        if price_min is not None:
            conditions.append(col(Product.sale_price_cached) >= price_min)
        if price_max is not None:
            conditions.append(col(Product.sale_price_cached) <= price_max)
        for key, expected in (specs or {}).items():
            condition = self._spec_condition(key, expected)
            if condition is not None:
                conditions.append(condition)

        result = await self._search_page(
            session,
            conditions=conditions + text_conditions,
            rank_expr=rank_expr,
            limit=limit,
            offset=offset,
            group_offers=group_offers,
            sort=sort,
            with_facets=with_facets,
        )
        result["approximate"] = False
        # The sheet the manufacturer filter followed (the brand page link).
        result["manufacturer_brand"] = manufacturer_brand
        if words and result["count"] == 0:
            # Nothing has these words: names that look like the query (typos).
            wanted = func.shop_unaccent(func.lower((q or "").strip()))
            named = func.shop_unaccent(
                func.lower(
                    func.coalesce(col(Product.name), "")
                    .op("||")(" ")
                    .op("||")(func.coalesce(col(Product.manufacturer), ""))
                )
            )
            similarity = func.word_similarity(wanted, named)
            approximate = await self._search_page(
                session,
                conditions=conditions + [similarity >= FUZZY_SIMILARITY],
                rank_expr=similarity,
                limit=limit,
                offset=offset,
                group_offers=group_offers,
                sort=sort,
                with_facets=with_facets,
            )
            if approximate["count"]:
                approximate["approximate"] = True
                approximate["manufacturer_brand"] = manufacturer_brand
                return approximate
        return result

    @staticmethod
    def _shown_name_keys() -> Any:
        """SQL subquery: each key of a shown sheet's name, with the sheet that
        takes the supplier spellings of that key (the first by name, as
        ``listed_brand_for_name`` picks it)."""
        name_key = brand_key_sql(col(Brand.name))
        return (
            select(
                name_key.label("key"),
                col(Brand.id).label("brand_id"),
                col(Brand.name).label("brand_name"),
            )
            .where(*listed_brand_conditions(), name_key != "")
            .distinct(name_key)
            .order_by(name_key, col(Brand.name), col(Brand.id))
            .subquery("shown_name_keys")
        )

    @classmethod
    def _brand_filter_condition(cls, brand: Brand) -> Any:
        """SQL: the products a manufacturer filter resolved to the shown
        sheet ``brand`` lists: exactly what the facet counts under its name
        (``_search_facets``; review of PR 204: the facet said 5, the list 3).

        Its products (``brand_id``, kept by supplier imports and merges), and
        those not (yet) under a shown sheet whose supplier spelling has the
        key the link to a sheet will follow (it runs in the background): one
        of the sheet's alias keys, or its name's key when no alias holds it
        and no shown sheet before it by name has it. « HP Inc » supplied so
        and not linked yet counts under « HP », in the facet and the filter;
        « Toshiba », Dynabook's alias, goes to Dynabook. A spelling whose
        alias belongs to a sheet not shown stays under its own text, which
        the facet still counts under this sheet when it is its name.
        """
        maker_key = brand_key_sql(col(Product.manufacturer))
        name_key = brand_key(brand.name)
        shown_brands = select(col(Brand.id)).where(*listed_brand_conditions())
        own_alias_keys = select(col(BrandAlias.key)).where(
            col(BrandAlias.brand_id) == brand.id
        )
        name_alias_owner = (
            select(col(BrandAlias.brand_id))
            .where(col(BrandAlias.key) == name_key)
            .scalar_subquery()
        )
        name_keys = cls._shown_name_keys()
        name_key_holder = (
            select(name_keys.c.brand_id)
            .where(name_keys.c.key == name_key)
            .scalar_subquery()
        )
        unlinked_by_name = and_(
            maker_key == name_key,
            or_(
                # No alias holds the name's key: the first sheet by name.
                and_(
                    ~select(BrandAlias.id)
                    .where(col(BrandAlias.key) == name_key)
                    .exists(),
                    name_key_holder == brand.id,
                ),
                # An alias of a sheet not shown holds it: the product shows
                # under its own text, merged with the sheet's name.
                and_(
                    name_alias_owner.not_in(shown_brands),
                    func.lower(func.trim(col(Product.manufacturer)))
                    == brand.name.strip().lower(),
                ),
            ),
        )
        return or_(
            col(Product.brand_id) == brand.id,
            and_(
                or_(
                    col(Product.brand_id).is_(None),
                    col(Product.brand_id).not_in(shown_brands),
                ),
                or_(maker_key.in_(own_alias_keys), unlinked_by_name)
                if name_key
                else maker_key.in_(own_alias_keys),
            ),
        )

    async def _search_page(
        self,
        session: AsyncSession,
        *,
        conditions: list[Any],
        rank_expr: Any,
        limit: int,
        offset: int,
        group_offers: bool,
        sort: str,
        with_facets: bool,
    ) -> dict[str, Any]:
        """One page of ``search_products``: grouping, order, pricing, facets."""
        group_key = func.coalesce(
            col(Product.identity_key), cast(col(Product.id), String)
        )
        offers_expr: Any = (
            func.count().over(partition_by=group_key) if group_offers else literal(1)
        )
        candidates: Any = select(
            col(Product.id).label("id"),
            rank_expr.label("rank"),
            offers_expr.label("offers_count"),
        ).where(*conditions)
        if group_offers:
            candidates = candidates.distinct(group_key).order_by(
                group_key,
                # An offer whose price is hidden stands for the item only
                # when no other offer shows one (its rank would tell it).
                hidden_price_condition().asc(),
                col(Product.sale_price_cached).asc().nulls_last(),
                (available_quantity_expression() > 0).desc(),
            )
        representatives = candidates.cte("representatives")

        total_count = int(
            (
                await session.exec(select(func.count()).select_from(representatives))
            ).one()
        )

        page_statement = (
            select(Product, representatives.c.offers_count)
            .join(representatives, representatives.c.id == col(Product.id))
            .order_by(*self._search_order(sort, representatives.c.rank))
            .offset(offset)
            .limit(limit)
        )
        page_rows = list((await session.exec(page_statement)).all())
        products: list[Product] = [row[0] for row in page_rows]
        offers_counts = {
            str(row[0].id): int(row[1]) for row in page_rows if int(row[1]) > 1
        }

        # Rows not priced yet: priced in memory for this page only. Their
        # cached price is the pricing task's to write (refresh_sale_prices):
        # a read never writes, nor opens a second connection to do so.
        unpriced = [p for p in products if p.sale_price_cached is None]
        if unpriced:
            await self._price_in_memory(session, unpriced)
        for product in products:
            # Display value, as committed state: never a change to flush.
            show_display_price(product, product.sale_price_cached or Decimal("0.00"))

        facets = (
            await self._search_facets(session, representatives) if with_facets else {}
        )

        return {
            "data": products,
            "count": total_count,
            "facets": facets,
            "offers_counts": offers_counts,
        }

    async def _price_in_memory(
        self, session: AsyncSession, products: list[Product]
    ) -> None:
        """Fallback for rows whose ``sale_price_cached`` is still ``NULL``.

        Prices them with the session's context, in memory only: the values
        are set as already-committed state, so nothing is flushed and the
        caller's transaction stays read-only. Persisting the cached price is
        the pricing task's job (``refresh_sale_prices``); writing it from the
        search used a second pooled connection and took row locks on every
        view of a page holding such rows. One log line per page, not per row.
        """
        try:
            context = await PricingContext.for_session(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fallback pricing unavailable: %s", exc)
            return
        now = datetime.now(UTC)
        for product in products:
            try:
                price: Decimal | None = context.price(product)
            except CurrencyRateMissing:
                price = None
            set_committed_value(product, "sale_price_cached", price)
            set_committed_value(product, "sale_price_cached_at", now)
            for name, value in margin_values(context, product).items():
                set_committed_value(product, name, value)
        logger.info(
            "Search page priced %d product(s) without a cached price "
            "(left to the pricing task): %s",
            len(products),
            ", ".join(str(p.id) for p in products[:5]),
        )

    @staticmethod
    async def _search_facets(
        session: AsyncSession, representatives: Any
    ) -> dict[str, Any]:
        """Facets of the (grouped) result set, three aggregate queries."""
        # A validated brand gathers its spellings (« HP Inc. », « hp ») under
        # its name (lot BR); a brand still to validate shows as supplied.
        # A product not (yet) under a shown sheet counts under the sheet its
        # spelling's key leads to (an alias key, else a shown sheet's name
        # key), as the link will put it and the filter finds it there
        # (``_brand_filter_condition``).
        validated_name = case(
            (and_(*listed_brand_conditions()), col(Brand.name)),
            else_=null(),
        )
        # The key (normalize + regexps, ~7 ms per 1,000 rows) is computed only
        # for products not already under a shown sheet: those take its name.
        maker_text_key = case(
            (validated_name.is_(None), brand_key_sql(col(Product.manufacturer))),
            else_=null(),
        )
        alias_owner = aliased(Brand)
        name_keys = ProductCrud._shown_name_keys()
        text_sheet_name = case(
            (
                col(BrandAlias.id).is_not(None),
                case(
                    (
                        and_(
                            col(alias_owner.is_validated).is_(True),
                            col(alias_owner.is_active).is_(True),
                        ),
                        col(alias_owner.name),
                    ),
                    else_=null(),
                ),
            ),
            else_=name_keys.c.brand_name,
        )
        clean_maker = func.coalesce(
            validated_name,
            text_sheet_name,
            func.nullif(func.trim(col(Product.manufacturer)), ""),
        )
        maker_key = func.lower(func.coalesce(clean_maker, "unknown"))
        maker_rows = (
            await session.exec(
                select(func.min(clean_maker), func.count())
                .select_from(Product)
                .join(representatives, representatives.c.id == col(Product.id))
                .outerjoin(Brand, col(Brand.id) == col(Product.brand_id))
                .outerjoin(BrandAlias, col(BrandAlias.key) == maker_text_key)
                .outerjoin(alias_owner, col(alias_owner.id) == col(BrandAlias.brand_id))
                .outerjoin(
                    name_keys,
                    and_(
                        col(BrandAlias.id).is_(None),
                        name_keys.c.key == maker_text_key,
                    ),
                )
                .group_by(maker_key)
            )
        ).all()
        manufacturers = {
            (row[0] if row[0] else "unknown"): int(row[1]) for row in maker_rows
        }

        category_rows = (
            await session.exec(
                select(col(Product.category_id), func.count())
                .select_from(Product)
                .join(representatives, representatives.c.id == col(Product.id))
                .group_by(col(Product.category_id))
            )
        ).all()
        categories = {
            (str(row[0]) if row[0] is not None else "none"): int(row[1])
            for row in category_rows
        }

        price = func.coalesce(col(Product.sale_price_cached), Decimal("0"))
        bucket = case(
            (price < Decimal("50000"), "0-49999"),
            (price < Decimal("100000"), "50000-99999"),
            else_="100000+",
        )
        bucket_rows = (
            await session.exec(
                select(bucket, func.count())
                .select_from(Product)
                .join(representatives, representatives.c.id == col(Product.id))
                # A hidden price is in no price range.
                .where(~hidden_price_condition())
                .group_by(bucket)
            )
        ).all()
        price_ranges = {"0-49999": 0, "50000-99999": 0, "100000+": 0}
        for row in bucket_rows:
            price_ranges[str(row[0])] = int(row[1])

        stock_row = (
            await session.exec(
                select(
                    func.count().filter(local_stock_expression() > 0),
                    func.count().filter(supplier_stock_expression() > 0),
                    func.count().filter(col(Product.condition) == "refurbished"),
                    func.count(),
                )
                .select_from(Product)
                .join(representatives, representatives.c.id == col(Product.id))
            )
        ).first()
        local_count, supplier_count, refurbished_count, total = (
            (int(v or 0) for v in stock_row) if stock_row else (0, 0, 0, 0)
        )

        return {
            "manufacturers": manufacturers,
            "categories": categories,
            "price_ranges": price_ranges,
            "stock": {"local": local_count, "supplier": supplier_count},
            "conditions": {
                "new": total - refurbished_count,
                "refurbished": refurbished_count,
            },
        }


crud_product = ProductCrud(
    model=Product,
    schema_create=ProductCreate,
    schema_update=ProductUpdate,
    order_by=col(Product.created_at),
    default_filter=and_(
        col(Product.is_active).is_(True),
        col(Product.is_admin_active).is_(True),
    ),
)
