from typing import Any

from app.api.base_router import BaseRouter
from app.api.policy import Policy
from app.features.shipping.crud import (
    crud_delivery_task,
)
from app.features.shipping.models.delivery_task import (
    DeliveryTask,
    DeliveryTaskCreate,
    DeliveryTaskPublic,
    DeliveryTasksPublic,
    DeliveryTaskUpdate,
)


class DeliveryTaskRouter(
    BaseRouter[
        DeliveryTask,
        DeliveryTaskCreate,
        DeliveryTaskUpdate,
        DeliveryTaskPublic,
        DeliveryTasksPublic,
        Any,
    ]
):
    """Represents delivery task router."""

    pass


# Delivery operations data: superusers only, end to end.
# Router pour les tâches de livraison
delivery_task_router = DeliveryTaskRouter(
    name="delivery_task",
    tags=["shipping"],
    crud=crud_delivery_task,
    schema_public=DeliveryTaskPublic,
    schema_publics=DeliveryTasksPublic,
    schema_create=DeliveryTaskCreate,
    schema_update=DeliveryTaskUpdate,
    policy=Policy(),
    sortable_fields={
        "scheduled_at": DeliveryTask.scheduled_at,
        "delivered_at": DeliveryTask.delivered_at,
        "created_at": DeliveryTask.created_at,
    },
    auto=True,
)
