"""How long an article takes to reach the customer, as the product page
shows it: the import route's ``eta_days`` plus, for an article that must
first be ordered from its supplier (local stock short of the quantity), the supplier's
``lead_time_days`` (audit D1). A configuration takes the longest of its
required components (lot D1 of the brand and quote chantier).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession


async def supplier_lead_days(
    session: AsyncSession,
    products: Sequence[Any],
    quantities: Mapping[uuid.UUID, Any] | None = None,
) -> dict[uuid.UUID, int]:
    """``product id → days`` the supplier takes before the departure: 0 for
    an article whose local stock covers the quantity wanted (it leaves with
    the departure) or without a supplier. ``quantities``: units wanted per
    product (1 when absent: the product page). Two queries, whatever the
    number of products."""
    from app.features.integrations.models.supplier import Supplier
    from app.features.inventory.services.availability import local_quantities

    out = {p.id: 0 for p in products}
    sourced = [p for p in products if getattr(p, "supplier_name", None)]
    if not sourced:
        return out
    local = await local_quantities(session, [p.id for p in sourced])
    wanted = quantities or {}
    ordered = [
        p for p in sourced if local.get(p.id, 0) < max(1, wanted.get(p.id, 1) or 1)
    ]
    codes = {p.supplier_name for p in ordered}
    if not codes:
        return out
    rows = await session.exec(
        select(Supplier.code, Supplier.lead_time_days).where(
            col(Supplier.code).in_(codes)
        )
    )
    days = {code: int(lead or 0) for code, lead in rows.all()}
    for product in ordered:
        out[product.id] = days.get(product.supplier_name, 0)
    return out


async def delivery_days(
    session: AsyncSession,
    products: Sequence[Any],
    quantities: Mapping[uuid.UUID, Any] | None = None,
) -> dict[uuid.UUID, int] | None:
    """``product id → days`` to the customer on the default import route
    (the mode a price is computed on when none is chosen); None when that
    route gives no delay. A service article travels on no route: it has no
    delay and is left out. ``quantities``: units wanted per product (a
    configuration's quantities; 1 when absent)."""
    from app.features.shipping.services.import_routes import default_import_route

    shipped = [p for p in products if not getattr(p, "is_service", False)]
    route = await default_import_route(session)
    if route is None or route.eta_days is None:
        return None
    leads = await supplier_lead_days(session, shipped, quantities)
    return {p.id: route.eta_days + leads.get(p.id, 0) for p in shipped}


__all__ = ["delivery_days", "supplier_lead_days"]
