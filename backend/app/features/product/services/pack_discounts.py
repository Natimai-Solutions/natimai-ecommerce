"""The discount of a configuration bought whole (lot D2 of the brand and
quote chantier).

A cart holds one line per product (``cart_items`` is unique on the cart and
the product), so a line cannot be « tagged » as part of a configuration. The
discount is read from the cart's content instead: a published configuration
with a discount whose every required component is in the cart, in its
quantity, is « complete » — as many times as the quantities allow — and its
discount comes off those components. Removing a required component (or
lowering its quantity) drops it. A visitor's cart, a merged cart and a
reordered cart are treated alike.

Rules:

* only the required components are discounted (options stay at their price);
* the discount is a share of the price the customer pays for the line (group
  price or catalogue promotion included);
* a unit counts for one configuration only: when two configurations share a
  component, the one worth the most is counted first;
* the checkout puts it on the lines' ``discount_amount``, the channel of the
  promo codes, which invoices and credit notes already follow; on a line a
  promo code also covers, the larger of the two applies (no stacking).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.pack import Pack, PackItem
from app.utils.money import quantize_amount

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


@dataclass
class AppliedPack:
    """A configuration the cart holds whole, ``times`` times."""

    pack_id: uuid.UUID
    name: str
    slug: str
    times: int
    discount_pct: Decimal
    amount: Decimal


@dataclass
class PackDiscounts:
    #: Discount per cart line (keyed by cart item id).
    lines: dict[uuid.UUID, Decimal] = field(default_factory=dict)
    packs: list[AppliedPack] = field(default_factory=list)

    @property
    def amount(self) -> Decimal:
        return sum(self.lines.values(), ZERO)


async def cart_pack_discounts(
    session: AsyncSession, items: Sequence[Any], currency: str
) -> PackDiscounts:
    """The configurations ``items`` (cart lines: ``id``, ``product_id``,
    ``quantity``, ``unit_price``) hold whole, and what they take off."""
    result = PackDiscounts()
    lines = {item.product_id: item for item in items if item.quantity > 0}
    if not lines:
        return result
    candidates = (
        await session.exec(
            select(PackItem, Pack)
            .join(Pack, col(Pack.id) == col(PackItem.pack_id))
            .where(
                col(Pack.is_published).is_(True),
                col(Pack.discount_pct) > 0,
                col(PackItem.is_optional).is_(False),
            )
        )
    ).all()
    required: dict[uuid.UUID, list[PackItem]] = {}
    packs: dict[uuid.UUID, Pack] = {}
    for item, pack in candidates:
        required.setdefault(pack.id, []).append(item)
        packs[pack.id] = pack
    # Only the configurations whose every required product is in the cart.
    complete = {
        pack_id: parts
        for pack_id, parts in required.items()
        if all(part.product_id in lines for part in parts)
    }
    if not complete:
        return result

    def worth(pack_id: uuid.UUID) -> Decimal:
        pct = Decimal(str(packs[pack_id].discount_pct))
        return sum(
            (
                Decimal(str(lines[p.product_id].unit_price)) * p.quantity * pct
                for p in complete[pack_id]
            ),
            ZERO,
        )

    left: dict[uuid.UUID, int] = {
        pid: int(item.quantity) for pid, item in lines.items()
    }
    for pack_id in sorted(complete, key=lambda pid: (-worth(pid), str(pid))):
        parts = complete[pack_id]
        times = min(left[p.product_id] // p.quantity for p in parts)
        if times <= 0:
            continue
        pack = packs[pack_id]
        pct = Decimal(str(pack.discount_pct))
        total = ZERO
        for part in parts:
            units = part.quantity * times
            left[part.product_id] -= units
            line = lines[part.product_id]
            amount = quantize_amount(
                Decimal(str(line.unit_price)) * units * pct / HUNDRED, currency
            )
            result.lines[line.id] = result.lines.get(line.id, ZERO) + amount
            total += amount
        result.packs.append(
            AppliedPack(
                pack_id=pack.id,
                name=pack.name,
                slug=pack.slug,
                times=times,
                discount_pct=pct,
                amount=total,
            )
        )
    return result


def combine_line_discounts(
    code_lines: Mapping[uuid.UUID, Decimal] | None,
    pack_lines: Mapping[uuid.UUID, Decimal] | None,
) -> dict[uuid.UUID, Decimal]:
    """Per line, the larger of the promo code's and the configuration's
    discount: the two never stack."""
    out: dict[uuid.UUID, Decimal] = dict(code_lines or {})
    for line_id, amount in (pack_lines or {}).items():
        out[line_id] = max(out.get(line_id, ZERO), amount)
    return out


__all__ = [
    "AppliedPack",
    "PackDiscounts",
    "cart_pack_discounts",
    "combine_line_discounts",
]
