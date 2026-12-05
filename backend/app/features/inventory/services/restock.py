"""Restock (« réassort ») rules of the warehouse stock.

Each product held in the local warehouse may carry a **threshold** and a
**target** for its *local* stock — the place-less ``Inventory`` row the
checkout reserves from (:func:`local_quantity_expression`), never the
supplier's stock:

* the threshold is ``Product.restock_threshold``, else the shop's default
  (runtime setting ``restock_default_threshold``, 0 = no default rule); a
  product's own ``0`` switches the rule off for it;
* the product needs restocking when its local stock is **at or below** a
  threshold above zero;
* the target is ``Product.restock_target``, else **twice the threshold**;
  a target not above the threshold is ignored the same way (it would never
  bring the stock back over it — the form only checks it against the
  product's own threshold, not the shop's default);
  the quantity to order is ``target − local stock − on order``, never below 0.

Where the rule applies. Variants are products (their own rows, their own
stock): the rule is per row, so each variant has its own threshold. A parent
never sold as such (variants not optional) holds no stock and is left out;
so are services, gift cards, drafts and inactive products. A product's own
threshold always applies; the shop's default only applies to products sold
from stock (``availability_mode = stock``) that the warehouse actually
holds: a place-less ``Inventory`` row, or no supplier at all — a product
only ever bought from a supplier is not restocked locally.

« On order » is 0 for now: the supplier orders (``supplier_orders``) are
placed for customer orders, not to restock the warehouse, and nothing
records a restock purchase not yet received. The field is kept so that the
day restock purchases are recorded, the suggestion subtracts them.

The daily digest (:func:`send_restock_digest`) e-mails the preparers and the
superusers the products **newly** below their threshold: each product is
listed once per crossing (``Product.restock_alerted_at``), and listed again
only after its local stock went back above the threshold: re-armed at once
by an inventory adjustment (:func:`rearm_if_restocked`) or by stock released
from an order (:func:`rearm_restocked`), else by the next daily run.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, func, or_, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.datetimes import utcnow
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.services.availability import local_quantity_expression
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.status import DEPARTURE_FOLLOWER_STATUSES
from app.features.product.models.product import AvailabilityMode, Product
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

#: Sales shown beside each product: the last 90 days.
SALES_WINDOW_DAYS = 90
#: The target, when the product has none: this many times the threshold.
DEFAULT_TARGET_FACTOR = 2
#: Orders that really sold their goods: paid (in full or by deposit), on
#: their way, handed over, or partly refunded / waiting for stock. Not the
#: unpaid, failed or under-review ones, nor the cancelled or refunded ones
#: (their stock was given back).
SOLD_ORDER_STATUSES: frozenset[str] = DEPARTURE_FOLLOWER_STATUSES | {
    "ReadyForPickup",
    "Delivered",
    "PartiallyRefunded",
    "Backordered",
}
#: Lines listed in the digest e-mail; the rest is in the back office.
DIGEST_MAX_LINES = 50

ZERO = Decimal("0")


@dataclass
class RestockLine:
    """A product whose local stock is at or below its threshold."""

    product_id: uuid.UUID
    product_name: str
    supplier_name: str | None
    local_quantity: Decimal
    threshold: int
    threshold_is_default: bool
    target: int
    target_is_default: bool
    on_order: Decimal
    to_order: Decimal
    sold_90d: int
    alerted_at: datetime.datetime | None


def suggested_quantity(target: int, local: Decimal, on_order: Decimal) -> Decimal:
    """What to order to bring the local stock back to ``target``."""
    return max(Decimal(target) - local - on_order, ZERO)


def target_is_own(threshold: int, target: int | None) -> bool:
    """Whether the product's own target applies: set, and above the threshold."""
    return target is not None and target > threshold


def effective_target(threshold: int, target: int | None) -> int:
    """The product's target when above the threshold, else
    :data:`DEFAULT_TARGET_FACTOR` × threshold."""
    if target is not None and target_is_own(threshold, target):
        return target
    return threshold * DEFAULT_TARGET_FACTOR


async def default_threshold(session: AsyncSession | None = None) -> int:
    return max(int(await runtime_settings.get("restock_default_threshold", session)), 0)


def _threshold_expression(default: int) -> Any:
    return func.coalesce(col(Product.restock_threshold), default)


def _rule_conditions(default: int) -> list[Any]:
    """Products the restock rule watches (module docstring)."""
    holds_local_row = exists().where(
        col(Inventory.product_id) == col(Product.id),
        col(Inventory.place_id).is_(None),
        col(Inventory.is_active).is_(True),
    )
    no_supplier = and_(
        col(Product.is_supplier_managed).is_(False),
        func.coalesce(col(Product.supplier_name), "") == "",
    )
    by_default = and_(
        col(Product.restock_threshold).is_(None),
        col(Product.availability_mode) == AvailabilityMode.STOCK,
        or_(holds_local_row, no_supplier),
    )
    conditions: list[Any] = [
        col(Product.is_active).is_(True),
        col(Product.is_draft).is_(False),
        col(Product.is_service).is_(False),
        col(Product.gift_card_amount).is_(None),
        # A parent never sold as such holds no stock: its variants do.
        or_(
            col(Product.has_variants).is_(False),
            col(Product.variants_optional).is_(True),
        ),
        or_(col(Product.restock_threshold).is_not(None), by_default),
        _threshold_expression(default) > 0,
    ]
    return conditions


def _due_statement(default: int, *, search: str | None = None) -> Any:
    """``(Product, local stock, threshold)`` of the products to restock."""
    local = local_quantity_expression()
    threshold = _threshold_expression(default)
    statement = select(Product, local.label("local"), threshold.label("threshold"))
    statement = statement.where(*_rule_conditions(default), local <= threshold)
    if search:
        needle = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                col(Product.name).ilike(needle),
                col(Product.supplier_name).ilike(needle),
            )
        )
    return statement


async def sales_by_product(
    session: AsyncSession,
    product_ids: list[uuid.UUID],
    *,
    now: datetime.datetime | None = None,
    days: int = SALES_WINDOW_DAYS,
) -> dict[uuid.UUID, int]:
    """Units sold per product over the last ``days`` (:data:`SOLD_ORDER_STATUSES`)."""
    if not product_ids:
        return {}
    since = (now or utcnow()) - datetime.timedelta(days=days)
    rows = await session.exec(
        select(col(OrderLine.product_id), func.sum(col(OrderLine.quantity)))
        .join(Order, col(Order.id) == col(OrderLine.order_id))
        .join(OrderStatus, col(OrderStatus.id) == col(Order.order_status_id))
        .where(
            col(OrderLine.product_id).in_(product_ids),
            col(Order.is_active).is_(True),
            col(Order.created_at) >= since,
            col(OrderStatus.name).in_(SOLD_ORDER_STATUSES),
        )
        .group_by(col(OrderLine.product_id))
    )
    return {product_id: int(sold or 0) for product_id, sold in rows.all()}


async def _lines(
    session: AsyncSession,
    rows: list[Any],
    now: datetime.datetime | None,
) -> list[RestockLine]:
    sold = await sales_by_product(session, [row[0].id for row in rows], now=now)
    lines: list[RestockLine] = []
    for product, local_raw, threshold_raw in rows:
        local = Decimal(str(local_raw or 0))
        threshold = int(threshold_raw)
        target = effective_target(threshold, product.restock_target)
        on_order = ZERO
        lines.append(
            RestockLine(
                product_id=product.id,
                product_name=product.name,
                supplier_name=product.supplier_name,
                local_quantity=local,
                threshold=threshold,
                threshold_is_default=product.restock_threshold is None,
                target=target,
                target_is_default=not target_is_own(threshold, product.restock_target),
                on_order=on_order,
                to_order=suggested_quantity(target, local, on_order),
                sold_90d=sold.get(product.id, 0),
                alerted_at=product.restock_alerted_at,
            )
        )
    return lines


async def list_restock(
    session: AsyncSession,
    *,
    search: str | None = None,
    skip: int = 0,
    limit: int | None = None,
    now: datetime.datetime | None = None,
) -> tuple[list[RestockLine], int]:
    """The products to restock (a page of them) and how many there are."""
    default = await default_threshold(session)
    statement = _due_statement(default, search=search)
    total = (
        await session.exec(select(func.count()).select_from(statement.subquery()))
    ).one()
    statement = statement.order_by(col(Product.name).asc(), col(Product.id)).offset(
        skip
    )
    if limit is not None:
        statement = statement.limit(limit)
    rows = list((await session.exec(statement)).all())
    return await _lines(session, rows, now), int(total)


async def count_restock(session: AsyncSession) -> int:
    default = await default_threshold(session)
    statement = _due_statement(default)
    return int(
        (
            await session.exec(select(func.count()).select_from(statement.subquery()))
        ).one()
    )


async def rearm_if_restocked(
    session: AsyncSession, product: Product, local_quantity: Decimal
) -> None:
    """The local stock went back above the threshold: the next crossing is
    e-mailed again. Does not commit."""
    if product.restock_alerted_at is None:
        return
    threshold = (
        product.restock_threshold
        if product.restock_threshold is not None
        else await default_threshold(session)
    )
    if threshold <= 0 or local_quantity > threshold:
        product.restock_alerted_at = None
        session.add(product)


async def rearm_restocked(session: AsyncSession, product_ids: list[uuid.UUID]) -> int:
    """:func:`rearm_if_restocked` for the products whose local stock was just
    put back (an order's reservation released). Flushes, does not commit;
    returns how many were re-armed."""
    if not product_ids:
        return 0
    await session.flush()
    default = await default_threshold(session)
    local = local_quantity_expression()
    rearm = (
        update(Product)
        .where(
            col(Product.id).in_(set(product_ids)),
            col(Product.restock_alerted_at).is_not(None),
            or_(
                _threshold_expression(default) <= 0,
                local > _threshold_expression(default),
            ),
        )
        .values(restock_alerted_at=None)
        .execution_options(synchronize_session="fetch")
    )
    return int((await session.exec(rearm)).rowcount or 0)


async def digest_recipients(session: AsyncSession) -> list[str]:
    """Active preparers and superusers (staff_role ``preparer``)."""
    rows = await session.exec(
        select(User).where(
            col(User.is_active).is_(True),
            or_(
                col(User.is_superuser).is_(True),
                col(User.staff_role) == "preparer",
            ),
        )
    )
    return sorted({str(u.email).strip().lower() for u in rows.all() if u.email})


def _fmt(quantity: Decimal) -> str:
    return format(quantity.normalize(), "f") if quantity else "0"


async def send_restock_digest(
    session: AsyncSession, *, now: datetime.datetime | None = None
) -> dict[str, int]:
    """One e-mail to the preparers and superusers listing the products newly
    below their threshold; nothing when there is none. Commits.

    Products back above their threshold (or whose rule was switched off) are
    re-armed first, so their next crossing is e-mailed.
    """
    from app.core.operator_messages import alert, operator_locale
    from app.features.messaging.notify import admin_link
    from app.features.notification.email_renderer import render_email
    from app.features.notification.mailer import queue_email

    now = now or utcnow()
    lines, total = await list_restock(session, now=now)
    due_ids = [line.product_id for line in lines]
    rearm = (
        update(Product)
        .where(col(Product.restock_alerted_at).is_not(None))
        .values(restock_alerted_at=None)
    )
    if due_ids:
        rearm = rearm.where(col(Product.id).not_in(due_ids))
    rearmed = (await session.exec(rearm)).rowcount or 0

    new = [line for line in lines if line.alerted_at is None]
    result = {"due": total, "new": len(new), "sent": 0, "rearmed": int(rearmed)}
    if not new:
        await session.commit()
        return result
    recipients = await digest_recipients(session)
    if not recipients:
        logger.warning("Restock digest: %d new product(s), nobody to tell", len(new))
        await session.commit()
        return result

    url = admin_link("/inventory?restock=1")
    email = render_email(
        "restock_digest",
        lang=operator_locale(),
        lines=[
            {
                "name": line.product_name,
                "local": _fmt(line.local_quantity),
                "threshold": line.threshold,
                "target": line.target,
                "to_order": _fmt(line.to_order),
                "sold_90d": line.sold_90d,
            }
            for line in new[:DIGEST_MAX_LINES]
        ],
        more=max(len(new) - DIGEST_MAX_LINES, 0),
        new_count=len(new),
        total=total,
        admin_url=url,
    )
    for recipient in recipients:
        await queue_email(
            session,
            recipient=recipient,
            subject=email.subject,
            text=email.text,
            html=email.html,
            event_type="inventory.restock_digest",
        )
    await session.exec(
        update(Product)
        .where(col(Product.id).in_([line.product_id for line in new]))
        .values(restock_alerted_at=now)
    )
    await session.commit()
    result["sent"] = len(recipients)
    await alert(
        "inventory.restock_digest",
        source="restock",
        count=len(new),
        total=total,
        url=url or "—",
    )
    return result


__all__ = [
    "DEFAULT_TARGET_FACTOR",
    "SALES_WINDOW_DAYS",
    "SOLD_ORDER_STATUSES",
    "RestockLine",
    "count_restock",
    "default_threshold",
    "digest_recipients",
    "effective_target",
    "list_restock",
    "rearm_if_restocked",
    "rearm_restocked",
    "sales_by_product",
    "send_restock_digest",
    "suggested_quantity",
    "target_is_own",
]
