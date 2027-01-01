"""The supplier order of a departure is made of paid orders: the table, its
CSV and the reception count the same units."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_orders import _sku_summary_rows, sku_summary_csv
from app.features.departure.models import GroupedDeparture
from app.features.departure.reception import reconcile
from app.tests import factories as f

pytestmark = pytest.mark.asyncio


async def test_unpaid_and_dead_orders_are_not_bought(db_session: AsyncSession) -> None:
    s = db_session
    admin, buyer = await f.make_admin(s), await f.make_user(s)
    laptop = await f.make_product(
        s, "Laptop", supplier_name="alpha", supplier_sku="LT-1"
    )
    dock = await f.make_product(s, "Dock", supplier_name="alpha", supplier_sku="DK-1")
    departure = await f.make_departure(s, "D", status="closed")
    for status, product, quantity in (
        ("Paid", laptop, 5),
        ("PartiallyRefunded", laptop, 1),
        ("Pending", laptop, 7),
        ("Cancelled", laptop, 20),
        ("Refunded", laptop, 40),
        ("Pending", dock, 2),
    ):
        await f.make_order(
            s,
            buyer,
            status=status,
            lines=[(product, quantity)],
            grouped_departure_id=departure.id,
        )
    actor, departure_id = f.actor(admin), departure.id
    await s.commit()

    filters: dict[str, Any] = {
        "departure_id": departure_id,
        "unassigned": False,
        "status": None,
        "date_from": None,
        "date_to": None,
    }
    rows = {
        r.supplier_sku: (r.quantity, r.unpaid_quantity)
        for r in await _sku_summary_rows(s, **filters)
    }
    assert rows == {"LT-1": (6, 7), "DK-1": (0, 2)}

    csv = await sku_summary_csv(s, actor, **filters)
    text = bytes(csv.body).decode("utf-8-sig")
    assert "LT-1" in text and "DK-1" not in text

    departure = await s.get(GroupedDeparture, departure_id)  # type: ignore[assignment]
    assert (await reconcile(s, departure)).expected_units == 6
