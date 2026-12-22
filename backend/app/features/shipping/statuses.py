"""The shipping status catalogue: the statuses of a leg (``route_tracking``)
and of a lot (``consolidation``), by entity and code.

Codes are shared by every shipping code path: checkout creates trackings as
`pending`; admin ship/deliver force `shipped`/`delivered`; the multi-leg
progression uses `in_progress` (active leg) and `completed` (intermediate leg
done); cancelling an order sets its legs not yet shipped (and a lot left
empty) to `cancelled`. `completed`, `delivered` and `cancelled` are terminal;
nothing leaves `cancelled` (no transition from it).

The seed writes these rows at every deploy, and
:func:`app.features.base.status.get_or_create_status` creates a missing one
from the same entry, so the two never differ.
"""

from typing import Any

SHIPPING_STATUS_CATALOGUE: tuple[dict[str, Any], ...] = (
    # entity "route_tracking" — a single leg (tronçon) of an order's journey
    {
        "entity": "route_tracking",
        "code": "pending",
        "name": "En attente",
        "sequence_order": 10,
        "ui_color": "grey",
        "ui_icon": "schedule",
    },
    {
        "entity": "route_tracking",
        "code": "in_progress",
        "name": "En cours",
        "sequence_order": 20,
        "ui_color": "blue",
        "ui_icon": "local_shipping",
    },
    {
        "entity": "route_tracking",
        "code": "shipped",
        "name": "Expédiée",
        "sequence_order": 30,
        "ui_color": "indigo",
        "ui_icon": "flight_takeoff",
    },
    {
        "entity": "route_tracking",
        "code": "completed",
        "name": "Tronçon terminé",
        "sequence_order": 40,
        "is_terminal": True,
        "ui_color": "teal",
        "ui_icon": "check",
    },
    {
        "entity": "route_tracking",
        "code": "delivered",
        "name": "Livrée",
        "sequence_order": 50,
        "is_terminal": True,
        "ui_color": "green",
        "ui_icon": "done_all",
    },
    {
        "entity": "route_tracking",
        "code": "cancelled",
        "name": "Annulée",
        "description": "Cancelled with its order",
        "sequence_order": 90,
        "is_terminal": True,
        "ui_color": "red",
        "ui_icon": "block",
    },
    # entity "consolidation" — a grouped shipment over one route
    {
        "entity": "consolidation",
        "code": "pending",
        "name": "En attente",
        "sequence_order": 10,
        "ui_color": "grey",
        "ui_icon": "schedule",
    },
    {
        "entity": "consolidation",
        "code": "shipped",
        "name": "Expédiée",
        "sequence_order": 30,
        "ui_color": "indigo",
        "ui_icon": "flight_takeoff",
    },
    {
        "entity": "consolidation",
        "code": "delivered",
        "name": "Livrée",
        "sequence_order": 50,
        "is_terminal": True,
        "ui_color": "green",
        "ui_icon": "done_all",
    },
    {
        "entity": "consolidation",
        "code": "cancelled",
        "name": "Annulée",
        "description": "Every parcel of the lot was cancelled with its order",
        "sequence_order": 90,
        "is_terminal": True,
        "ui_color": "red",
        "ui_icon": "block",
    },
)
