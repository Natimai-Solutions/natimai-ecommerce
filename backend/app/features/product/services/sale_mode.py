"""Products sold on quote only (lot C of the brand and quote chantier).

``products.sale_mode = quote``: the storefront shows « Demander un devis »
instead of « Ajouter au panier », and the article reaches a cart only through
an accepted quote. A variant follows its parent: a parent on quote puts all
its variants on quote, and a parent whose price is hidden hides theirs too.
The other way round, a parent (never sold itself) whose active variants are
all on quote is on quote as well, and hides its price when all of them do.

``quote_price_hint`` says what the storefront shows of the price: ``from``
(« À partir de … F », the usual price, without commitment) or ``none`` (« Sur
devis »): then no price leaves the public API — a price hidden on the page
must not be readable in the browser either.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.product import Product, QuotePriceHint, SaleMode

#: ``(sale_mode, quote_price_hint)`` of a product as the storefront applies it.
Rule = tuple[str, str]

DIRECT_RULE: Rule = (SaleMode.DIRECT.value, QuotePriceHint.FROM.value)


def own_rule(product: Any) -> Rule:
    """The product's own ``(sale_mode, quote_price_hint)``, parent ignored."""
    mode = getattr(product, "sale_mode", None) or SaleMode.DIRECT
    hint = getattr(product, "quote_price_hint", None) or QuotePriceHint.FROM
    return (str(getattr(mode, "value", mode)), str(getattr(hint, "value", hint)))


def is_quote(rule: Rule) -> bool:
    return rule[0] == SaleMode.QUOTE.value


def hides_price(rule: Rule) -> bool:
    return is_quote(rule) and rule[1] == QuotePriceHint.NONE.value


def _rule_over(own: Rule, parent: Rule | None) -> Rule:
    """A variant's rule under its parent's: the parent's when the parent is
    on quote and the variant is not, or when the parent hides its price (its
    ``none`` wins over the variant's own « from »)."""
    if parent is None or not is_quote(parent):
        return own
    if not is_quote(own) or hides_price(parent):
        return parent
    return own


def _rolled_up(variant_rules: list[Rule]) -> Rule | None:
    """A parent's rule from its active variants: on quote when all of them
    are, the price hidden when all of them hide it; None otherwise."""
    if not variant_rules or not all(is_quote(rule) for rule in variant_rules):
        return None
    if all(hides_price(rule) for rule in variant_rules):
        return (SaleMode.QUOTE.value, QuotePriceHint.NONE.value)
    return (SaleMode.QUOTE.value, QuotePriceHint.FROM.value)


async def effective_rules(
    session: AsyncSession, products: Sequence[Any]
) -> dict[uuid.UUID, Rule]:
    """``product id → rule``: a variant takes its parent's rule as
    ``_rule_over`` says; a parent with variants (not optional) whose price is
    not hidden takes the rule of its active variants (``_rolled_up``) when
    they are all on quote and it is not, or when they all hide their price.
    Two queries at most, whatever the number of products — plus, for a
    product on quote « from », the check of its price: when it cannot be
    computed truthfully (``publication.price_blockers``: no weight, no customs
    rate…) it is shown as « Sur devis », its price hidden (decision of
    01/12/2026: such a product stays published)."""
    rules = {p.id: own_rule(p) for p in products}
    parent_ids = {
        p.parent_product_id for p in products if getattr(p, "parent_product_id", None)
    }
    if parent_ids:
        rows = await session.exec(
            select(Product.id, Product.sale_mode, Product.quote_price_hint).where(
                col(Product.id).in_(parent_ids)
            )
        )
        parents = {row[0]: own_rule(_Row(row[1], row[2])) for row in rows.all()}
        for product in products:
            parent_id = getattr(product, "parent_product_id", None)
            if parent_id is not None:
                rules[product.id] = _rule_over(
                    rules[product.id], parents.get(parent_id)
                )
    rolled_ids = {
        p.id
        for p in products
        if getattr(p, "has_variants", False)
        and not getattr(p, "variants_optional", False)
        and not getattr(p, "parent_product_id", None)
        and not hides_price(rules[p.id])
    }
    if rolled_ids:
        variant_rows = await session.exec(
            select(
                col(Product.parent_product_id),
                col(Product.sale_mode),
                col(Product.quote_price_hint),
            ).where(
                col(Product.parent_product_id).in_(rolled_ids),
                col(Product.is_active).is_(True),
                col(Product.is_admin_active).is_(True),
            )
        )
        by_parent: dict[uuid.UUID, list[Rule]] = {}
        for row in variant_rows.all():
            if row[0] is not None:
                own = own_rule(_Row(row[1], row[2]))
                by_parent.setdefault(row[0], []).append(_rule_over(own, rules[row[0]]))
        for parent_id in rolled_ids:
            rolled = _rolled_up(by_parent.get(parent_id, []))
            # A parent on quote « from » still hides its price when none of
            # its variants shows one (its « from » would be a hidden price).
            if rolled is not None and (
                not is_quote(rules[parent_id]) or hides_price(rolled)
            ):
                rules[parent_id] = rolled
    await _hide_unpriceable(session, products, rules)
    return rules


async def _hide_unpriceable(
    session: AsyncSession, products: Sequence[Any], rules: dict[uuid.UUID, Rule]
) -> None:
    """A product on quote « from » whose price cannot be computed hides it."""
    from app.features.product.services.publication import price_blockers

    hidden: Rule = (SaleMode.QUOTE.value, QuotePriceHint.NONE.value)
    for product in products:
        rule = rules.get(product.id)
        if rule is None or not is_quote(rule) or hides_price(rule):
            continue
        # A serialized product (storefront) carries no pricing inputs: read
        # the row (from the session's identity map when already loaded).
        row = (
            product
            if isinstance(product, Product)
            else await session.get(Product, product.id)
        )
        if row is not None and await price_blockers(session, row):
            rules[product.id] = hidden


def _quote_conditions(*, hidden: bool) -> Any:
    """SQL twin of ``effective_rules`` on ``Product`` (correlated, for the
    search): on quote (``hidden=False``) or with its price hidden
    (``hidden=True``)."""
    parent = aliased(Product, name="sale_mode_parent")
    child = aliased(Product, name="sale_mode_child")

    def matches(table: Any) -> Any:
        on_quote = col(table.sale_mode) == SaleMode.QUOTE.value
        if not hidden:
            return on_quote
        return and_(on_quote, col(table.quote_price_hint) == QuotePriceHint.NONE.value)

    active_child = and_(
        col(child.parent_product_id) == col(Product.id),
        col(child.is_active).is_(True),
        col(child.is_admin_active).is_(True),
    )
    rolled_up = and_(
        col(Product.has_variants).is_(True),
        col(Product.variants_optional).is_(False),
        col(Product.parent_product_id).is_(None),
        exists().where(active_child),
        ~exists().where(active_child, ~matches(child)),
    )
    from_parent = exists().where(
        col(parent.id) == col(Product.parent_product_id), matches(parent)
    )
    return or_(matches(Product), from_parent, rolled_up)


def quote_condition() -> Any:
    """SQL: the product is sold on quote (its own rule, its parent's, or its
    variants')."""
    return _quote_conditions(hidden=False)


def hidden_price_condition() -> Any:
    """SQL: the product's price is hidden from the storefront; it must not
    weigh on anything public — price filters, price facets, price sort. A
    product on quote whose price cannot be computed hides it too."""
    from app.features.product.services.publication import price_ready_condition

    return or_(
        _quote_conditions(hidden=True),
        and_(_quote_conditions(hidden=False), ~price_ready_condition()),
    )


class _Row:
    def __init__(self, sale_mode: Any, quote_price_hint: Any) -> None:
        self.sale_mode = sale_mode
        self.quote_price_hint = quote_price_hint


async def is_quote_only(session: AsyncSession, product: Any) -> bool:
    """The product (or its parent) is sold on quote only."""
    return is_quote((await effective_rules(session, [product]))[product.id])


def mask_public(public: Any, rule: Rule) -> None:
    """Apply the rule to a serialized product (never an ORM row): the
    effective mode is carried, and a hidden price is removed."""
    public.sale_mode = SaleMode(rule[0])
    public.quote_price_hint = QuotePriceHint(rule[1])
    if not hides_price(rule):
        return
    public.base_price = Decimal("0")
    for field in ("sale_price_cached", "regular_price", "price_extra"):
        if hasattr(public, field):
            setattr(public, field, None)
    for field in ("promotion_name", "promotion_ends_at"):
        if hasattr(public, field):
            setattr(public, field, None)


async def apply_to_publics(session: AsyncSession, publics: Iterable[Any]) -> None:
    """Carry the effective rule on storefront products, hiding the prices of
    the ``none`` ones."""
    items = list(publics)
    if not items:
        return
    rules = await effective_rules(session, items)
    for public in items:
        mask_public(public, rules.get(public.id, DIRECT_RULE))
    await _drop_revealing_supplements(session, items)


async def _drop_revealing_supplements(
    session: AsyncSession, publics: Sequence[Any]
) -> None:
    """A variant's supplement is its price minus its parent's reference
    price: shown next to its price, it gives that reference away — and with
    it the price of a sibling hidden with a supplement of 0. When one of a
    parent's active variants hides its price, none of them shows its
    supplement (one query)."""
    shown = [
        public
        for public in publics
        if getattr(public, "parent_product_id", None) is not None
        and getattr(public, "price_extra", None) is not None
    ]
    if not shown:
        return
    rows = await session.exec(
        select(col(Product.parent_product_id))
        .where(
            col(Product.parent_product_id).in_(
                {public.parent_product_id for public in shown}
            ),
            col(Product.is_active).is_(True),
            col(Product.is_admin_active).is_(True),
            hidden_price_condition(),
        )
        .distinct()
    )
    hiding = set(rows.all())
    for public in shown:
        if public.parent_product_id in hiding:
            public.price_extra = None


__all__ = [
    "DIRECT_RULE",
    "Rule",
    "apply_to_publics",
    "effective_rules",
    "hidden_price_condition",
    "hides_price",
    "is_quote",
    "is_quote_only",
    "mask_public",
    "own_rule",
    "quote_condition",
]
