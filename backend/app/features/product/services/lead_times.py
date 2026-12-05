"""How long an article takes to reach the customer: the one source of truth
for every delivery estimate the storefront shows (product page, configurations,
cart, checkout).

The rule follows the checkout's allocation (``_plan_checkout_fulfillment_segments``:
local stock first, the supplier for the rest) and the journey it tracks
(``_link_fulfillment_segments_to_tracking``: no upstream leg for goods already
in local stock):

* **local stock covers the quantity** (the ``Inventory`` row with no place:
  the goods are already in the main warehouse) — only the last leg, the
  delivery mode the customer picks at the checkout. No import transit, no
  supplier lead time;
* **otherwise** (no local stock, or a partial split: the supplier part
  decides) — the supplier's ``lead_time_days`` + the import route's
  ``eta_days`` + the last leg. An article whose effective pricing mode is
  ``domestic`` (a supplier of the same customs territory) travels on no
  import route: only its supplier's lead time is counted before the last
  leg.

Before the checkout the last leg is not chosen yet: the product page and the
configurations count the days **before** the last leg (the "upstream" days),
so an article in local stock shows 0 there — ready to leave our warehouse —
and a supplier article its lead time plus the import transit, as before
(audit D1). The checkout adds each delivery option's own ``eta_days`` and
takes the slowest line of the order.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession


def upstream_days(
    *, from_local_stock: bool, supplier_lead_days: int, import_eta_days: int | None
) -> int | None:
    """Days before the goods can leave the main warehouse on the last leg.

    0 when local stock covers the quantity; otherwise the supplier's lead
    time plus the import transit, None when the import route gives no delay
    (nothing honest to show)."""
    if from_local_stock:
        return 0
    if import_eta_days is None:
        return None
    return supplier_lead_days + import_eta_days


def with_last_leg(upstream: int | None, last_leg_eta_days: int | None) -> int | None:
    """Days to the customer once the last leg is known; None when either part
    gives no delay."""
    if upstream is None or last_leg_eta_days is None:
        return None
    return upstream + last_leg_eta_days


async def _domestic_ids(
    session: AsyncSession, products: Sequence[Any]
) -> set[uuid.UUID]:
    """Ids of the products whose effective pricing mode is ``domestic``:
    they never cross the customs border, so no import transit is counted for
    them (the same test as the cart's ``import_priced``)."""
    from app.features.product.models.product import PricingMode
    from app.features.product.services.pricing import PricingContext

    if not products:
        return set()
    context = await PricingContext.for_session(session)
    return {
        product.id
        for product in products
        if context.effective_mode(product) is PricingMode.DOMESTIC
    }


def _wanted(quantities: Mapping[uuid.UUID, Any] | None, product_id: uuid.UUID) -> int:
    return max(1, int((quantities or {}).get(product_id, 1) or 1))


async def _lead_by_supplier(session: AsyncSession, codes: set[str]) -> dict[str, int]:
    from app.features.integrations.models.supplier import Supplier

    if not codes:
        return {}
    rows = await session.exec(
        select(Supplier.code, Supplier.lead_time_days).where(
            col(Supplier.code).in_(codes)
        )
    )
    return {code: int(lead or 0) for code, lead in rows.all()}


async def supplier_lead_days(
    session: AsyncSession,
    products: Sequence[Any],
    quantities: Mapping[uuid.UUID, Any] | None = None,
) -> dict[uuid.UUID, int]:
    """``product id → days`` the supplier takes before the departure: 0 for
    an article whose local stock covers the quantity wanted (it does not wait
    for the supplier, nor travel on the import route) or without a supplier.
    ``quantities``: units wanted per product (1 when absent: the product
    page). Two queries, whatever the number of products."""
    from app.features.inventory.services.availability import local_quantities

    out = {p.id: 0 for p in products}
    sourced = [p for p in products if getattr(p, "supplier_name", None)]
    if not sourced:
        return out
    local = await local_quantities(session, [p.id for p in sourced])
    ordered = [p for p in sourced if local.get(p.id, 0) < _wanted(quantities, p.id)]
    days = await _lead_by_supplier(session, {p.supplier_name for p in ordered})
    for product in ordered:
        out[product.id] = days.get(product.supplier_name, 0)
    return out


async def delivery_days(
    session: AsyncSession,
    products: Sequence[Any],
    quantities: Mapping[uuid.UUID, Any] | None = None,
) -> dict[uuid.UUID, int] | None:
    """``product id → upstream days`` (see :func:`upstream_days`) on the
    default import route — the mode a price is computed on when none is
    chosen: 0 for an article local stock covers, the supplier's lead time
    plus the route's transit otherwise. None when no line has a delay to
    show (no default route with a delay and nothing in local stock). A
    service article travels on no route: it has no delay and is left out.
    ``quantities``: units wanted per product (a configuration's quantities;
    1 when absent)."""
    from app.features.inventory.services.availability import local_quantities
    from app.features.shipping.services.import_routes import default_import_route

    shipped = [p for p in products if not getattr(p, "is_service", False)]
    if not shipped:
        return None
    route = await default_import_route(session)
    import_eta = route.eta_days if route is not None else None
    local = await local_quantities(session, [p.id for p in shipped])
    leads = await supplier_lead_days(session, shipped, quantities)
    domestic = await _domestic_ids(session, shipped)
    out: dict[uuid.UUID, int] = {}
    for product in shipped:
        days = upstream_days(
            from_local_stock=local.get(product.id, 0)
            >= _wanted(quantities, product.id),
            supplier_lead_days=leads.get(product.id, 0),
            import_eta_days=0 if product.id in domestic else import_eta,
        )
        if days is None:
            # A supplier line with no import delay: no honest estimate for
            # the whole (the configuration takes the longest of its lines).
            return None
        out[product.id] = days
    return out


@dataclass(frozen=True)
class EstimateLine:
    """One line of a cart or order, as the estimate reads it."""

    product: Any
    quantity: Decimal | int
    #: The line's import mode; the default route when empty or unknown.
    service_level: str | None = None


async def order_upstream_days(
    session: AsyncSession, lines: Sequence[EstimateLine]
) -> int | None:
    """The slowest line's upstream days (see :func:`upstream_days`) for an
    order, allocated as the checkout reserves: local stock first, line after
    line (two lines of one product share its local stock), the supplier for
    the rest — a partial split waits for the supplier part. A line travels
    on its own import mode (the default route when it has none); a
    ``domestic`` article on none.

    None when nothing ships (services only, no line) or when a line that
    needs the import route has no delay to count."""
    from app.features.inventory.services.availability import local_quantities
    from app.features.shipping.services.import_routes import import_route_for_level

    shipped = [
        line
        for line in lines
        if not getattr(line.product, "is_service", False) and Decimal(line.quantity) > 0
    ]
    if not shipped:
        return None
    local = dict(await local_quantities(session, {line.product.id for line in shipped}))
    leads = await _lead_by_supplier(
        session,
        {
            str(line.product.supplier_name)
            for line in shipped
            if getattr(line.product, "supplier_name", None)
        },
    )
    domestic = await _domestic_ids(session, [line.product for line in shipped])
    slowest = 0
    for line in shipped:
        product_id = line.product.id
        wanted = Decimal(line.quantity)
        available = local.get(product_id, Decimal("0"))
        local[product_id] = max(Decimal("0"), available - wanted)
        from_local = available >= wanted
        import_eta: int | None = None
        if not from_local and product_id in domestic:
            import_eta = 0
        elif not from_local:
            route = await import_route_for_level(session, line.service_level)
            import_eta = route.eta_days if route is not None else None
        days = upstream_days(
            from_local_stock=from_local,
            supplier_lead_days=leads.get(
                getattr(line.product, "supplier_name", None) or "", 0
            ),
            import_eta_days=import_eta,
        )
        if days is None:
            return None
        slowest = max(slowest, days)
    return slowest


__all__ = [
    "EstimateLine",
    "delivery_days",
    "order_upstream_days",
    "supplier_lead_days",
    "upstream_days",
    "with_last_leg",
]
