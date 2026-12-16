from app.api.base_router import BaseRouter
from app.api.policy import Policy
from app.features.inventory.crud import InventoryCrud, crud_inventory
from app.features.inventory.models import (
    InventoriesPublic,
    Inventory,
    InventoryCreate,
    InventoryPublic,
    InventoryUpdate,
)


class InventoryRouter(
    BaseRouter[
        Inventory,
        InventoryCreate,
        InventoryUpdate,
        InventoryPublic,
        InventoriesPublic,
        InventoryCrud,
    ]
):
    """Represents inventory router."""

    pass


# Stock management: superusers only.
router = InventoryRouter(
    name="inventory",
    tags=["inventory"],
    crud=crud_inventory,
    schema_public=InventoryPublic,
    schema_publics=InventoriesPublic,
    schema_create=InventoryCreate,
    schema_update=InventoryUpdate,
    policy=Policy(),
    sortable_fields={
        "quantity": Inventory.quantity,
        "created_at": Inventory.created_at,
        "modify_at": Inventory.modify_at,
    },
    auto=True,
)
