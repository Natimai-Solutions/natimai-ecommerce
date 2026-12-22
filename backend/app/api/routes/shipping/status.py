from typing import Any

from sqlalchemy.exc import IntegrityError

from app.api.base_router import BaseRouter
from app.api.policy import Policy
from app.core.errors import AppError
from app.features.base.status import key_conflict
from app.features.shipping.crud.status import (
    StatusDefinitionCrud,
    crud_status_definition,
    crud_status_transition,
)
from app.features.shipping.models.status import (
    StatusDefinition,
    StatusDefinitionCreate,
    StatusDefinitionPublic,
    StatusDefinitionsPublic,
    StatusDefinitionUpdate,
    StatusTransition,
    StatusTransitionCreate,
    StatusTransitionPublic,
    StatusTransitionsPublic,
    StatusTransitionUpdate,
)


class StatusDefinitionRouter(
    BaseRouter[
        StatusDefinition,
        StatusDefinitionCreate,
        StatusDefinitionUpdate,
        StatusDefinitionPublic,
        StatusDefinitionsPublic,
        StatusDefinitionCrud,
    ]
):
    """Represents status definition router."""

    def write_conflict(self, exc: IntegrityError) -> AppError | None:
        """Another active status of the entity already has the code (409)."""
        return key_conflict(self.crud, exc)


class StatusTransitionRouter(
    BaseRouter[
        StatusTransition,
        StatusTransitionCreate,
        StatusTransitionUpdate,
        StatusTransitionPublic,
        StatusTransitionsPublic,
        Any,
    ]
):
    """Represents status transition router."""

    pass


# Status catalogue (generated routes of both routers): superusers only.
# Router pour les définitions de statuts
status_definition_router = StatusDefinitionRouter(
    name="status_definition",
    tags=["shipping"],
    crud=crud_status_definition,
    schema_public=StatusDefinitionPublic,
    schema_publics=StatusDefinitionsPublic,
    schema_create=StatusDefinitionCreate,
    schema_update=StatusDefinitionUpdate,
    policy=Policy(),
    sortable_fields={
        "entity": StatusDefinition.entity,
        "code": StatusDefinition.code,
        "name": StatusDefinition.name,
        "sequence_order": StatusDefinition.sequence_order,
    },
    auto=True,
)

# Router pour les transitions de statuts
status_transition_router = StatusTransitionRouter(
    name="status_transition",
    tags=["shipping"],
    crud=crud_status_transition,
    schema_public=StatusTransitionPublic,
    schema_publics=StatusTransitionsPublic,
    schema_create=StatusTransitionCreate,
    schema_update=StatusTransitionUpdate,
    policy=Policy(),
    sortable_fields={
        "entity": StatusTransition.entity,
        "from_code": StatusTransition.from_code,
        "to_code": StatusTransition.to_code,
    },
    auto=True,
)
