"""Products sold on quote only (lot C of the brand and quote chantier).

``products.sale_mode = quote``: the storefront shows « Demander un devis »
instead of « Ajouter au panier », and the article reaches a cart only through
an accepted quote. A variant follows its parent: a parent on quote puts all
its variants on quote.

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

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.product import Product, QuotePriceHint, SaleMode

#: ``(sale_mode, quote_price_hint)`` of a product as the storefront applies it.
Rule = tuple[str, str]

DIRECT_RULE: Rule = (SaleMode.DIRECT.value, QuotePriceHint.FROM.value)


def _own_rule(product: Any) -> Rule:
    mode = getattr(product, "sale_mode", None) or SaleMode.DIRECT
    hint = getattr(product, "quote_price_hint", None) or QuotePriceHint.FROM
    return (str(getattr(mode, "value", mode)), str(getattr(hint, "value", hint)))


def is_quote(rule: Rule) -> bool:
    return rule[0] == SaleMode.QUOTE.value


def hides_price(rule: Rule) -> bool:
    return is_quote(rule) and rule[1] == QuotePriceHint.NONE.value


async def effective_rules(
    session: AsyncSession, products: Sequence[Any]
) -> dict[uuid.UUID, Rule]:
    """``product id → rule``: its own when it is on quote, else its parent's
    (one query for the parents)."""
    rules = {p.id: _own_rule(p) for p in products}
    parent_ids = {
        p.parent_product_id
        for p in products
        if getattr(p, "parent_product_id", None) and not is_quote(rules[p.id])
    }
    if parent_ids:
        rows = await session.exec(
            select(Product.id, Product.sale_mode, Product.quote_price_hint).where(
                col(Product.id).in_(parent_ids)
            )
        )
        parents = {row[0]: _own_rule(_Row(row[1], row[2])) for row in rows.all()}
        for product in products:
            parent_id = getattr(product, "parent_product_id", None)
            parent = parents.get(parent_id) if parent_id is not None else None
            if parent is not None and is_quote(parent):
                rules[product.id] = parent
    return rules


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


__all__ = [
    "DIRECT_RULE",
    "Rule",
    "apply_to_publics",
    "effective_rules",
    "hides_price",
    "is_quote",
    "is_quote_only",
    "mask_public",
]
