"""``Policy``: who may call each route a ``BaseRouter`` generates, who sees
the archived rows, which rows a non-superuser reads."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlmodel import col

from app.api.policy import (
    AUTHENTICATED,
    PUBLIC,
    SUPERUSER,
    Access,
    Policy,
    roles,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.product.models.brand import Brand
from app.features.user.models.user import User

PG = postgresql.dialect()  # type: ignore[no-untyped-call]


def _user(
    *, superuser: bool = False, role: str | None = None, totp: bool = True
) -> User:
    return cast(
        User,
        SimpleNamespace(
            id=uuid.uuid4(),
            is_superuser=superuser,
            staff_role=role,
            totp_enabled=totp,
        ),
    )


ANONYMOUS: User | None = None
CUSTOMER = _user()
PREPARER = _user(role="preparer")
WRITER = _user(role="writer")
SUPERUSER_ = _user(superuser=True)


@pytest.mark.parametrize(
    ("access", "admitted"),
    [
        (PUBLIC, {"anonymous", "customer", "preparer", "writer", "superuser"}),
        (AUTHENTICATED, {"customer", "preparer", "writer", "superuser"}),
        (SUPERUSER, {"superuser"}),
        (roles("preparer"), {"preparer", "superuser"}),
    ],
    ids=["public", "authenticated", "superuser", "roles"],
)
def test_who_each_access_admits(access: Access, admitted: set[str]) -> None:
    callers = {
        "anonymous": ANONYMOUS,
        "customer": CUSTOMER,
        "preparer": PREPARER,
        "writer": WRITER,
        "superuser": SUPERUSER_,
    }
    assert {name for name, user in callers.items() if access.admits(user)} == (admitted)


@pytest.mark.parametrize("names", [(), ("preparer", "janitor")], ids=str)
def test_roles_names_known_roles(names: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        roles(*names)


def test_a_policy_is_closed_by_default() -> None:
    policy = Policy()

    assert policy.opened() == frozenset()
    assert {policy.access(a) for a in ("read", "create", "update", "delete")} == {
        SUPERUSER
    }


def test_opened_lists_the_actions_not_reserved_to_superusers() -> None:
    policy = Policy(read=PUBLIC, update=roles("preparer"))

    assert policy.opened() == {"read", "update"}


async def _check(
    policy: Policy,
    action: Any,
    user: User | None,
    *,
    permitted: bool = True,
) -> AsyncMock:
    crud = AsyncMock()
    crud.check_user_permission.return_value = permitted
    await policy.check(
        action, user, session=cast(Any, AsyncMock()), crud=crud, resource="parcel"
    )
    return crud


async def _refusal(policy: Policy, action: Any, user: User | None) -> AppError:
    with pytest.raises(AppError) as refused:
        await _check(policy, action, user)
    assert refused.value.status_code == (401 if user is None else 403)
    return refused.value


@pytest.mark.asyncio
async def test_anyone_calls_a_public_action() -> None:
    crud = await _check(Policy(read=PUBLIC), "read", ANONYMOUS)

    # Group rules are about signed-in users: never asked for a visitor.
    crud.check_user_permission.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "policy",
    [Policy(), Policy(read=AUTHENTICATED), Policy(read=roles("preparer"))],
    ids=["superuser", "authenticated", "roles"],
)
async def test_an_anonymous_caller_is_asked_to_sign_in(policy: Policy) -> None:
    error = await _refusal(policy, "read", ANONYMOUS)

    assert error.code == "resource.authentication_required"
    assert error.message == "Sign in to continue."
    assert error.details == {"resource": "parcel", "permission": "read"}


@pytest.mark.asyncio
async def test_any_signed_in_user_calls_an_authenticated_action() -> None:
    crud = await _check(Policy(read=AUTHENTICATED), "read", CUSTOMER)

    crud.check_user_permission.assert_awaited_once()
    assert crud.check_user_permission.await_args.kwargs == {
        "user": CUSTOMER,
        "permission": "read",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("user", [CUSTOMER, PREPARER], ids=["customer", "team"])
async def test_a_superuser_action_refuses_everyone_else(user: User) -> None:
    error = await _refusal(Policy(read=PUBLIC), "delete", user)

    assert error.code == "resource.superuser_required"
    assert error.message == "Administrator access required."
    assert error.details == {"resource": "parcel", "permission": "delete"}


@pytest.mark.asyncio
async def test_a_superuser_calls_every_action() -> None:
    for action in ("read", "create", "update", "delete"):
        await _check(Policy(), action, SUPERUSER_)


@pytest.mark.asyncio
async def test_a_role_action_admits_its_roles() -> None:
    policy = Policy(read=roles("preparer", "accountant"))

    await _check(policy, "read", PREPARER)
    await _check(policy, "read", SUPERUSER_)


@pytest.mark.asyncio
async def test_a_team_member_of_another_role_is_refused_for_the_role() -> None:
    error = await _refusal(Policy(read=roles("preparer")), "read", WRITER)

    assert error.code == "auth.role.forbidden"
    assert error.message == "Your role does not give access to this action."
    assert error.details["user_id"] == str(WRITER.id)


@pytest.mark.asyncio
async def test_a_customer_is_refused_a_role_action_as_not_an_admin() -> None:
    error = await _refusal(Policy(read=roles("preparer")), "read", CUSTOMER)

    assert error.code == "resource.superuser_required"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("policy", "user"),
    [(Policy(read=roles("preparer")), "team"), (Policy(), "superuser")],
    ids=["roles", "superuser"],
)
async def test_back_office_access_needs_the_second_factor(
    monkeypatch: pytest.MonkeyPatch, policy: Policy, user: str
) -> None:
    monkeypatch.setattr(settings, "ADMIN_2FA_REQUIRED", True)
    caller = _user(role="preparer", totp=False)
    if user == "superuser":
        caller = _user(superuser=True, totp=False)

    error = await _refusal(policy, "read", caller)

    assert error.code == "auth.totp.enrollment_required"


@pytest.mark.asyncio
async def test_the_group_rules_still_apply() -> None:
    with pytest.raises(AppError) as refused:
        await _check(Policy(read=AUTHENTICATED), "read", CUSTOMER, permitted=False)

    assert refused.value.code == "resource.permission_denied"
    assert refused.value.details == {
        "resource": "parcel",
        "permission": "read",
        "user_id": str(CUSTOMER.id),
    }


def test_only_superusers_see_the_archived_rows_by_default() -> None:
    policy = Policy(read=PUBLIC)

    assert policy.may_include_archived(SUPERUSER_)
    assert not policy.may_include_archived(CUSTOMER)
    assert not policy.may_include_archived(PREPARER)
    assert not policy.may_include_archived(ANONYMOUS)


def test_the_archived_rows_may_be_opened_to_a_role() -> None:
    policy = Policy(read=roles("preparer"), include_archived=roles("preparer"))

    assert policy.may_include_archived(PREPARER)
    assert not policy.may_include_archived(WRITER)


def _own_brands(user: User | None) -> Any:
    return col(Brand.created_by_id) == (user.id if user is not None else None)


def test_no_scope_reads_every_row() -> None:
    assert Policy(read=PUBLIC).row_filter(CUSTOMER) is None


def test_a_scope_restricts_everyone_but_a_superuser() -> None:
    policy = Policy(read=PUBLIC, scope=_own_brands)

    assert policy.row_filter(SUPERUSER_) is None
    customer_filter = policy.row_filter(CUSTOMER)
    assert customer_filter is not None
    compiled = customer_filter.compile(dialect=PG)
    assert str(compiled) == "brands.created_by_id = %(created_by_id_1)s::UUID"
    assert compiled.params == {"created_by_id_1": CUSTOMER.id}
    # A visitor gets the scope built for nobody.
    assert str(policy.row_filter(ANONYMOUS)) == "brands.created_by_id IS NULL"
