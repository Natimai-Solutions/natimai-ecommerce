"""Every route is guarded as its kind says, checked over HTTP without a
database (the session raises when touched: a refusal comes before any query).

- a route that needs a signed-in user refuses an anonymous caller (401);
- a back-office route refuses a customer (403), and a team member whose
  role its guard does not name (:data:`GUARD_ROLES`, the grid of
  ``app.features.user.staff``);
- a route ``BaseRouter`` generates answers as its router's ``Policy`` says;
- every route is one of these, or listed in :data:`OPEN_ROUTES`: opening a
  route is a decision this test makes visible;
- a list refuses to sort on a column it does not offer (400), before it
  queries anything.

Who may read whose rows (an order, an address) is checked on a real database:
``integration/test_route_ownership.py``.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Callable, Generator, Iterator
from typing import Any, Literal, Union, get_args, get_origin
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute, RouteContext
from fastapi.testclient import TestClient

from app.api import deps
from app.api.base_router import BaseRouter
from app.api.policy import Access, Action
from app.core.db import get_db
from app.core.errors import AppError
from app.features.system import modules
from app.features.user.models.user import User
from app.features.user.staff import (
    EDITORIAL_ROLES,
    MESSAGING_ROLES,
    ORDER_READER_ROLES,
    RETURNS_READER_ROLES,
    STAFF_ROLES,
    is_back_office,
)
from app.main import app
from app.tests.utils.routes import (
    api_routes,
    base_routers,
    example_path,
    guard_names,
    methods,
    query_params,
    route_path,
)

pytestmark = pytest.mark.usefixtures("no_rate_limit")

#: The dependencies giving the signed-in user; an anonymous caller is
#: refused (401) where a route takes one of them.
SIGNED_IN = frozenset({"get_current_user", "get_current_user_enrolling"})

#: The back-office guards and the team roles each lets in besides the
#: superusers (``app.api.deps``).
GUARD_ROLES: dict[str, frozenset[str]] = {
    "get_current_active_superuser": frozenset(),
    "get_current_accountant": frozenset({"accountant"}),
    "get_current_preparer": frozenset({"preparer"}),
    "get_current_logistics_admin": frozenset({"preparer"}),
    "get_current_messaging_staff": frozenset(MESSAGING_ROLES),
    "get_current_order_reader": frozenset(ORDER_READER_ROLES),
    "get_current_quote_staff": frozenset({"sales"}),
    "get_current_quote_reader": frozenset(MESSAGING_ROLES),
    "get_current_returns_reader": frozenset(RETURNS_READER_ROLES),
    "get_current_returns_decider": frozenset({"customer_service"}),
    "get_current_returns_receiver": frozenset({"preparer"}),
    "get_current_returns_refunder": frozenset({"accountant"}),
    "get_current_journey_reader": frozenset(
        {*MESSAGING_ROLES, "preparer", "accountant"}
    ),
    "get_current_editorial_staff": frozenset(EDITORIAL_ROLES),
    "get_current_ai_requester": frozenset(EDITORIAL_ROLES),
    "get_current_editor": frozenset({"editor"}),
    "get_current_superuser_enrolling": frozenset(STAFF_ROLES),
}

#: The user dependencies that guard nothing by themselves.
USER_DEPENDENCIES = frozenset(
    {*SIGNED_IN, "get_current_user_optional", "get_current_verified_user"}
)

#: How a back-office guard refuses a customer or a team member.
BACK_OFFICE_REFUSALS = frozenset(
    {"auth.superuser.required", "auth.logistics.required", "auth.role.forbidden"}
)

#: The routes ``BaseRouter`` generates, by method and path under the
#: router's prefix: their action.
GENERATED: dict[tuple[str, str], Action] = {
    ("GET", "/"): "read",
    ("GET", "/{id}"): "read",
    ("POST", "/"): "create",
    ("PUT", "/{id}"): "update",
    ("DELETE", "/{id}"): "delete",
}

#: Routes a ``BaseRouter`` declares besides the generated ones that check
#: the router's policy (its ``caller`` dependency): the action.
POLICY_CHECKED: dict[tuple[str, str], Action] = {
    ("GET", "/api/v1/place/{id}/postal-codes"): "read",
    ("PUT", "/api/v1/place/{id}/postal-codes"): "update",
    ("POST", "/api/v1/place/{id}/set-main-warehouse"): "update",
    ("GET", "/api/v1/shipping/route/{id}/served-places"): "read",
    ("PUT", "/api/v1/shipping/route/{id}/served-places"): "update",
}

#: Routes that take the optional user and refuse an anonymous caller in
#: their body: the code they answer.
SIGNED_IN_CHECKED: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/group/pricing"): "group.authentication_required",
    ("GET", "/api/v1/group/by-type/{group_type}"): "group.authentication_required",
}

#: Routes no account guards: open to visitors (a signed-in customer may get
#: their own prices), or guarded otherwise — a signature (webhooks), a token
#: in the link (tracking, payment status, previews, internal storage), the
#: scraper's token (metrics).
OPEN_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/login/access-token"),
        ("POST", "/api/v1/login/refresh-token"),
        ("POST", "/api/v1/login/logout"),
        ("POST", "/api/v1/login/forgot-password"),
        ("POST", "/api/v1/login/reset-password"),
        ("GET", "/api/v1/auth/{provider}/login"),
        ("GET", "/api/v1/auth/{provider}/callback"),
        ("POST", "/api/v1/signup/send-otp"),
        ("POST", "/api/v1/signup/verify-otp"),
        ("POST", "/api/v1/signup/complete"),
        ("POST", "/api/v1/signup/guest"),
        ("GET", "/api/v1/place/geo/tree"),
        ("GET", "/api/v1/place/geo/postal-codes"),
        ("GET", "/api/v1/place/geo/resolve-postal"),
        ("GET", "/api/v1/payments/status/{payment_id}"),
        ("POST", "/api/v1/payments/webhooks/{provider_code}"),
        ("PUT", "/api/v1/internal/storage/{token}"),
        ("GET", "/api/v1/internal/storage/{token}"),
        ("GET", "/api/v1/product/{product_id}/shipping-modes"),
        ("GET", "/api/v1/product/{product_id}/offers"),
        ("GET", "/api/v1/product/by-ids"),
        ("GET", "/api/v1/product/compare"),
        ("GET", "/api/v1/product/{product_id}/key-specs"),
        ("GET", "/api/v1/product/{product_id}/variants/{variant_id}/specs"),
        ("GET", "/api/v1/product/{product_id}/related"),
        ("POST", "/api/v1/product/related-to"),
        ("POST", "/api/v1/product/search"),
        ("GET", "/api/v1/product/suggest"),
        ("GET", "/api/v1/product/{product_id}/variants"),
        ("GET", "/api/v1/product/popular"),
        ("POST", "/api/v1/product/{product_id}/view"),
        ("GET", "/api/v1/product/sitemap"),
        ("GET", "/api/v1/product/featured"),
        ("GET", "/api/v1/product/categories/{category_id}/spec-facets"),
        ("GET", "/api/v1/discount/promotions/product/{product_id}"),
        ("GET", "/api/v1/discount/promotions/category/{category_id}"),
        ("GET", "/api/v1/cart/import-modes"),
        ("GET", "/api/v1/cart/guest"),
        ("PUT", "/api/v1/cart/guest/items"),
        ("DELETE", "/api/v1/cart/guest/items"),
        ("PATCH", "/api/v1/cart/guest"),
        ("POST", "/api/v1/cart/guest-quote-request"),
        ("GET", "/api/v1/cart/guest/last-leg-options"),
        ("GET", "/api/v1/cart/estimate/product/{product_id}"),
        ("POST", "/api/v1/cart/quote-request/direct"),
        ("GET", "/api/v1/category/sitemap"),
        ("GET", "/api/v1/brands/page/{slug}"),
        ("GET", "/api/v1/brands/showcase"),
        ("GET", "/api/v1/brands/directory"),
        ("GET", "/api/v1/brands/sitemap"),
        ("GET", "/api/v1/packs"),
        ("GET", "/api/v1/packs/page/{slug}"),
        ("POST", "/api/v1/packs/cart-check"),
        ("GET", "/api/v1/packs/sitemap"),
        ("GET", "/api/v1/blog/posts"),
        ("GET", "/api/v1/blog/sitemap"),
        ("POST", "/api/v1/blog/posts/{post_id}/view"),
        ("GET", "/api/v1/blog/posts/{slug}"),
        ("GET", "/api/v1/blog/preview/{slug}"),
        ("GET", "/api/v1/messaging/info"),
        ("POST", "/api/v1/contact"),
        ("GET", "/api/v1/contact/continue/{token}"),
        ("POST", "/api/v1/contact/continue/{token}/signup"),
        ("GET", "/api/v1/orders/track/{order_id}"),
        ("GET", "/api/v1/review/products/{product_id}/reviews"),
        ("GET", "/api/v1/review/products/{product_id}/reviews/average"),
        ("GET", "/api/v1/reviews/product/{product_id}"),
        ("GET", "/api/v1/wishlist/public"),
        ("GET", "/api/v1/system/config"),
        ("GET", "/api/v1/system/settings"),
        ("GET", "/api/v1/currency/display-rates"),
        ("GET", "/api/v1/pages/{slug}"),
        ("GET", "/api/v1/media/{asset_id}/{name}"),
        ("GET", "/api/v1/homepage"),
        ("GET", "/api/v1/homepage/announcement"),
        ("GET", "/api/v1/homepage/preview"),
        ("GET", "/api/v1/branding/{asset_id}/icon-{size}.png"),
        ("GET", "/api/v1/branding/{asset_id}/site.webmanifest"),
        ("GET", "/api/v1/branding/{asset_id}/logo.webp"),
        ("GET", "/api/v1/grouped-departures/next"),
        ("GET", "/api/v1/grouped-departures/{departure_id}"),
        ("POST", "/api/v1/stock-alerts"),
        ("GET", "/api/v1/utils/health-check"),
        ("POST", "/api/v1/webhooks/ingram/order-status"),
        ("GET", "/api/v1/healthz/liveness"),
        ("GET", "/api/v1/healthz/ready"),
        ("POST", "/api/v1/shipping/route/quote"),
        ("GET", "/api/v1/shipping/route/paths/{from_place_id}/{to_place_id}"),
        ("GET", "/api/v1/shipping/route/optimal/{from_place_id}/{to_place_id}"),
        ("GET", "/api/v1/shipping/route/statistics/{from_place_id}/{to_place_id}"),
        ("GET", "/metrics"),
    }
)

#: The query parameters naming the column a list sorts on.
SORT_PARAMETERS = ("sort_by", "order_by", "sort")


def _user(**fields: Any) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:8]}@test.local",
        hashed_password="x",
        **fields,
    )


CUSTOMER = _user()
ADMIN = _user(is_superuser=True)
TEAM = {role: _user(staff_role=role, totp_enabled=True) for role in STAFF_ROLES}


class DatabaseTouched(Exception):
    """A route queried the database before refusing the caller."""


def _untouchable_session() -> MagicMock:
    session = MagicMock()
    for name in ("exec", "execute", "get", "scalar", "scalars", "commit", "flush"):
        setattr(session, name, AsyncMock(side_effect=DatabaseTouched(name)))
    return session


class Caller:
    """Requests to the application as one user (``None``: anonymous)."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def __call__(
        self,
        user: User | None,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
    ) -> tuple[int, str | None]:
        """The status and the error code of the request."""
        user_dependencies = (
            deps.get_current_user,
            deps.get_current_user_enrolling,
            deps.get_current_user_optional,
        )
        for dependency in user_dependencies:
            if user is None:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = _returning(user)
        response = self.client.request(method, path, params=params, json=json)
        try:
            body = response.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        return response.status_code, code


def _returning(user: User) -> Callable[[], Any]:
    async def dependency() -> User:
        return user

    return dependency


@pytest.fixture
def call(monkeypatch: pytest.MonkeyPatch) -> Generator[Caller, None, None]:
    """Requests on the application with a database nobody may touch, every
    module switched on (environment gates included); no rate limit
    (``pytestmark``)."""

    async def _enabled(_session: object, _key: str) -> bool:
        return True

    monkeypatch.setattr(modules, "module_enabled", _enabled)

    async def _db() -> Any:
        yield _untouchable_session()

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _db
    try:
        yield Caller(TestClient(app, raise_server_exceptions=False))
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


def _key(route: RouteContext) -> tuple[str, str]:
    return methods(route)[0], route_path(route)


def _signed_in_routes() -> Iterator[RouteContext]:
    return (route for route in api_routes() if guard_names(route) & SIGNED_IN)


def _back_office_guards(route: RouteContext) -> set[str]:
    return guard_names(route) & GUARD_ROLES.keys()


def _back_office_routes() -> Iterator[RouteContext]:
    return (route for route in api_routes() if _back_office_guards(route))


def _routers_by_route() -> dict[int, BaseRouter[Any, Any, Any, Any, Any, Any]]:
    """Each route a ``BaseRouter`` holds (its ``id``) → the router."""
    return {id(route): router for router in base_routers() for route in router.routes}


def _policy_action(
    route: RouteContext, routers: dict[int, BaseRouter[Any, Any, Any, Any, Any, Any]]
) -> Action | None:
    """The action whose policy a route checks: a route its ``BaseRouter``
    generated, or one of :data:`POLICY_CHECKED` (None: neither)."""
    router = routers.get(id(route.original_route))
    if router is None:
        return None
    method = methods(route)[0]
    original = route.original_route
    assert isinstance(original, APIRoute)
    relative = original.path.removeprefix(router.prefix)
    return GENERATED.get((method, relative)) or POLICY_CHECKED.get(_key(route))


def _policy_routes() -> Iterator[tuple[RouteContext, Access]]:
    """The routes checking their router's policy, with the access it gives
    their action."""
    routers = _routers_by_route()
    for route in api_routes():
        action = _policy_action(route, routers)
        if action is not None:
            router = routers[id(route.original_route)]
            yield route, router.policy.access(action)


def _policy_refusal(access: Access, user: User | None) -> str | None:
    """The code a policy refuses ``user`` with (None: it lets them in)."""
    if access.admits(user):
        return None
    if user is None:
        return "resource.authentication_required"
    if access.level == "roles" and is_back_office(user):
        return "auth.role.forbidden"
    return "resource.superuser_required"


def _report(deviations: list[str]) -> str:
    return f"{len(deviations)} route(s):\n" + "\n".join(sorted(deviations))


def test_the_routes_are_all_read() -> None:
    assert len(api_routes()) > 600


def test_every_guard_is_in_the_grid() -> None:
    """A new ``get_current_*`` guard gets its line in :data:`GUARD_ROLES`."""
    used = {
        name
        for route in api_routes()
        for name in guard_names(route)
        if name.startswith("get_current_")
    }
    assert used - USER_DEPENDENCIES == GUARD_ROLES.keys()


@pytest.mark.anyio
@pytest.mark.parametrize("guard", sorted(GUARD_ROLES))
async def test_the_grid_is_the_guards(guard: str) -> None:
    """Each guard lets in the superusers and the roles of its line, and
    refuses everyone else (403)."""
    dependency = getattr(deps, guard)
    takes_session = "session" in inspect.signature(dependency).parameters
    session = _untouchable_session()

    async def lets_in(user: User) -> bool:
        try:
            if takes_session:
                await dependency(user, session)
            else:
                await dependency(user)
        except AppError as refused:
            assert refused.status_code == 403
            assert refused.code in BACK_OFFICE_REFUSALS
            return False
        return True

    assert await lets_in(ADMIN)
    assert not await lets_in(CUSTOMER)
    admitted = {role for role, member in TEAM.items() if await lets_in(member)}
    assert admitted == GUARD_ROLES[guard]


def test_anonymous_callers_are_refused(call: Caller) -> None:
    deviations = []
    for route in _signed_in_routes():
        method, path = _key(route)
        status, code = call(None, method, example_path(path))
        if status != 401:
            deviations.append(f"{method} {path}: {status} {code}")
    assert not deviations, _report(deviations)


def test_customers_are_refused_the_back_office(call: Caller) -> None:
    deviations = []
    for route in _back_office_routes():
        method, path = _key(route)
        status, code = call(CUSTOMER, method, example_path(path))
        if status != 403 or code not in BACK_OFFICE_REFUSALS:
            deviations.append(f"{method} {path}: {status} {code}")
    assert not deviations, _report(deviations)


def test_team_members_are_refused_outside_their_roles(call: Caller) -> None:
    deviations = []
    for route in _back_office_routes():
        method, path = _key(route)
        allowed = frozenset(STAFF_ROLES).intersection(
            *(GUARD_ROLES[guard] for guard in _back_office_guards(route))
        )
        for role in sorted(STAFF_ROLES.keys() - allowed):
            status, code = call(TEAM[role], method, example_path(path))
            if status != 403 or code not in BACK_OFFICE_REFUSALS:
                deviations.append(f"{method} {path} as {role}: {status} {code}")
    assert not deviations, _report(deviations)


def test_generated_routes_follow_their_policy(call: Caller) -> None:
    """Anonymous, customer and every team role on each generated route
    (and each route checking its router's policy): refused with the policy's
    code wherever the policy does not let them in. The request is sent no
    body: the policy is checked before the request is read."""
    deviations = []
    callers: list[tuple[str, User | None]] = [
        ("anonymous", None),
        ("customer", CUSTOMER),
        *TEAM.items(),
    ]
    for route, access in _policy_routes():
        method, path = _key(route)
        for who, user in callers:
            expected = _policy_refusal(access, user)
            if expected is None:
                continue
            status, code = call(user, method, example_path(path))
            if (status, code) != (401 if user is None else 403, expected):
                deviations.append(f"{method} {path} as {who}: {status} {code}")
    assert not deviations, _report(deviations)


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        (None, "resource.authentication_required"),
        (CUSTOMER, "resource.superuser_required"),
    ],
)
def test_a_refused_caller_is_refused_before_the_body_is_read(
    call: Caller, user: User | None, expected: str
) -> None:
    """An invalid body sent to a generated create by a caller its policy
    refuses gets the refusal (401 anonymous, else 403), not the body's 422; let in, the caller
    gets the 422."""
    invalid = {"name": ["not", "a", "name"]}
    assert call(user, "POST", "/api/v1/order-status/", json=invalid) == (
        401 if user is None else 403,
        expected,
    )
    status, _code = call(ADMIN, "POST", "/api/v1/order-status/", json=invalid)
    assert status == 422


def test_routes_checking_a_sign_in_in_their_body(call: Caller) -> None:
    for (method, path), expected in SIGNED_IN_CHECKED.items():
        assert call(None, method, example_path(path)) == (401, expected), path


def test_every_route_is_classified() -> None:
    """A route needs a signed-in user, is a back-office route, follows its
    router's policy, checks a sign-in in its body, or is open: each one
    exactly one of these."""
    routers = _routers_by_route()
    unclassified, twice = [], []
    for route in api_routes():
        key = _key(route)
        kinds = [
            kind
            for kind, member in (
                ("signed-in", bool(guard_names(route) & SIGNED_IN)),
                ("policy", _policy_action(route, routers) is not None),
                ("checked in body", key in SIGNED_IN_CHECKED),
                ("open", key in OPEN_ROUTES),
            )
            if member
        ]
        if not kinds:
            unclassified.append(" ".join(key))
        elif len(kinds) > 1:
            twice.append(f"{' '.join(key)}: {', '.join(kinds)}")
    assert not unclassified, "Classify these routes:\n" + "\n".join(unclassified)
    assert not twice, "Routes in two classes:\n" + "\n".join(twice)
    known = {_key(route) for route in api_routes()}
    stale = (OPEN_ROUTES | POLICY_CHECKED.keys() | SIGNED_IN_CHECKED.keys()) - known
    assert not stale, f"Routes listed here that no longer exist: {sorted(stale)}"


def _is_literal(annotation: Any) -> bool:
    if get_origin(annotation) is Literal:
        return True
    if get_origin(annotation) in (Union, type(int | None)):
        return any(_is_literal(arg) for arg in get_args(annotation))
    return False


def test_lists_refuse_an_unknown_sort(call: Caller) -> None:
    """``__nope__`` is no list's column: 400 ``query.order_by_not_allowed``
    before any query (422 where the parameter is a closed ``Literal``)."""
    deviations = []
    sortable = 0
    for route in api_routes():
        method, path = _key(route)
        if method != "GET":
            continue
        params = query_params(route)
        for name in SORT_PARAMETERS:
            if name not in params:
                continue
            sortable += 1
            literal = _is_literal(params[name].field_info.annotation)
            expected = (422, None) if literal else (400, "query.order_by_not_allowed")
            status, code = call(
                ADMIN, method, example_path(path), params={name: "__nope__"}
            )
            if (status, None if literal else code) != expected:
                deviations.append(f"{method} {path}?{name}: {status} {code}")
    assert sortable > 40
    assert not deviations, _report(deviations)
