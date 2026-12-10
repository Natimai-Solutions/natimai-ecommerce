"""The CRUD routes ``BaseRouter`` generates are closed by default: a
superuser only, unless a router's ``Policy`` opens an action explicitly (to
anyone, to signed-in users or to team roles). The opened ones are listed
here — opening a new one is a decision this test makes visible (a generated
route answers with the whole table, or the policy's scope)."""

from __future__ import annotations

import importlib
import pkgutil
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

import app.api.routes as routes_package
from app.api.base_router import BaseRouter
from app.api.policy import ACTIONS, Action
from app.api.routes.user_review import router as review_router
from app.api.routes.user_wishlist import router as wishlist_router
from app.core.errors import AppError
from app.features.user.models.user import User

#: (resource, permission) a non-superuser may call on a generated route.
OPEN_TO_CUSTOMERS = {
    ("brand", "read"),
    ("category", "read"),
    ("group", "read"),
    ("order", "read"),  # scoped to the caller by its policy
    ("order-status", "read"),
    ("payment_method", "read"),
    ("place", "read"),
    ("product", "read"),
    # Not "review": the generic reads would list unmoderated reviews.
}


def _routers() -> list[BaseRouter[Any, Any, Any, Any, Any, Any]]:
    found: dict[int, BaseRouter[Any, Any, Any, Any, Any, Any]] = {}
    for info in pkgutil.walk_packages(
        routes_package.__path__, routes_package.__name__ + "."
    ):
        module = importlib.import_module(info.name)
        for value in vars(module).values():
            if isinstance(value, BaseRouter):
                found[id(value)] = value
    return list(found.values())


def test_generated_routes_are_superuser_only_unless_listed() -> None:
    opened = {
        (router.resource_name, action)
        for router in _routers()
        for action in router.policy.opened()
    }
    assert opened == OPEN_TO_CUSTOMERS


def test_a_router_that_states_no_policy_is_closed() -> None:
    router: BaseRouter[Any, Any, Any, Any, Any, Any] = BaseRouter(
        name="silent", crud=cast(Any, SimpleNamespace())
    )
    assert router.policy.opened() == frozenset()
    assert not router.policy.may_include_archived(
        cast(User, SimpleNamespace(id=None, is_superuser=False))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("router", [wishlist_router, review_router])
@pytest.mark.parametrize("permission", ACTIONS)
async def test_a_customer_cannot_use_the_generic_routes(
    router: BaseRouter[Any, Any, Any, Any, Any, Any], permission: Action
) -> None:
    customer = cast(User, SimpleNamespace(id=None, is_superuser=False))
    with pytest.raises(AppError) as refused:
        await router._check_auth(cast(Any, AsyncMock()), permission, customer)
    assert refused.value.status_code == 403
