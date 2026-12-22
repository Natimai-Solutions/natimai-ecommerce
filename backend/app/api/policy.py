"""Who may call the CRUD routes a :class:`~app.api.base_router.BaseRouter`
generates.

A router states one :class:`Policy`: an :class:`Access` per action (read,
create, update, delete), who may see the archived rows, and optionally the
rows a non-superuser's reads are restricted to::

    Policy(read=PUBLIC)                       # public catalogue, admin writes
    Policy(read=AUTHENTICATED, scope=_own)    # each customer reads their rows
    Policy(read=roles("preparer"))            # a team role reads, admin writes
    Policy()                                  # superusers only

Closed by default: an action the policy does not open needs a superuser. A
generated route answers with the whole table (or the whole scope): open only
reads of public data, or scope them to the caller.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import _enrollment_required, must_enrol_second_factor
from app.core.errors import AppError
from app.features.base.crud import CrudBase
from app.features.user.models.user import User
from app.features.user.staff import STAFF_ROLES, has_role, is_back_office

Action = Literal["read", "create", "update", "delete"]
ACTIONS: tuple[Action, ...] = ("read", "create", "update", "delete")

#: The WHERE clause restricting a non-superuser's reads (``None``: anonymous).
RowScope = Callable[[User | None], Any]


@dataclass(frozen=True, slots=True)
class Access:
    """Who may do one action: anyone, any signed-in user, a superuser, or a
    superuser and the team members of the roles named (:func:`roles`)."""

    level: Literal["public", "authenticated", "superuser", "roles"]
    roles: tuple[str, ...] = ()

    def admits(self, user: User | None) -> bool:
        """Whether ``user`` (``None``: anonymous) has this access."""
        if self.level == "public":
            return True
        if user is None:
            return False
        if self.level == "authenticated":
            return True
        if self.level == "superuser":
            return bool(user.is_superuser)
        return has_role(user, *self.roles)


PUBLIC = Access("public")
AUTHENTICATED = Access("authenticated")
SUPERUSER = Access("superuser")


def roles(*staff_roles: str) -> Access:
    """A superuser, or a team member with one of ``staff_roles`` (the
    allow-list of ``deps._require_role``)."""
    unknown = sorted(set(staff_roles) - STAFF_ROLES.keys())
    if not staff_roles or unknown:
        raise ValueError(f"unknown or missing staff roles: {unknown}")
    return Access("roles", tuple(staff_roles))


@dataclass(frozen=True, slots=True)
class Policy:
    """The access of each generated action; superusers only by default.

    ``include_archived``: who may pass ``include_archived=true`` to the
    generated list; anyone else gets the list without the archived rows (the
    flag is ignored, as the product listing always did for visitors).

    ``scope``: the rows a non-superuser reads through the generated list and
    read, as a WHERE clause built for the caller (``None`` when anonymous); a
    superuser reads every row. Writes are not scoped: leave them to
    superusers, or override them with their own ownership check.
    """

    read: Access = SUPERUSER
    create: Access = SUPERUSER
    update: Access = SUPERUSER
    delete: Access = SUPERUSER
    include_archived: Access = SUPERUSER
    scope: RowScope | None = None

    def access(self, action: Action) -> Access:
        """The access ``action`` requires."""
        return {
            "read": self.read,
            "create": self.create,
            "update": self.update,
            "delete": self.delete,
        }[action]

    def opened(self) -> frozenset[Action]:
        """The actions someone other than a superuser may call."""
        return frozenset(a for a in ACTIONS if self.access(a) != SUPERUSER)

    def may_include_archived(self, user: User | None) -> bool:
        """Whether ``user`` sees the archived rows when they ask for them."""
        return self.include_archived.admits(user)

    def row_filter(self, user: User | None) -> Any | None:
        """The WHERE clause of ``user``'s reads (``None``: every row)."""
        if self.scope is None or (user is not None and user.is_superuser):
            return None
        return self.scope(user)

    async def check(
        self,
        action: Action,
        user: User | None,
        *,
        session: AsyncSession,
        crud: CrudBase[Any, Any, Any],
        resource: str,
    ) -> None:
        """Refuse ``user`` (``None``: anonymous) ``action`` on ``resource``,
        401 ``resource.authentication_required`` (anonymous, like every
        route that needs a sign-in), else 403:
        ``resource.superuser_required`` (a customer, or a team member where
        no role is named), ``auth.role.forbidden`` (a team member of another
        role), ``auth.totp.enrollment_required`` (back-office access without
        the required two-factor authentication), then
        ``resource.permission_denied`` (the group rules of
        ``crud.check_user_permission``)."""
        access = self.access(action)
        details: dict[str, Any] = {"resource": resource, "permission": action}
        if user is None:
            if access.level != "public":
                raise AppError(
                    code="resource.authentication_required",
                    status_code=401,
                    message="Sign in to continue.",
                    details=details,
                )
            return
        if access.level in ("superuser", "roles"):
            if not access.admits(user):
                if access.level == "roles" and is_back_office(user):
                    # A team member is refused for their role, not for not
                    # being an administrator: the screens tell them so.
                    raise AppError(
                        code="auth.role.forbidden",
                        status_code=403,
                        message="Your role does not give access to this action.",
                        details={**details, "user_id": str(user.id)},
                    )
                raise AppError(
                    code="resource.superuser_required",
                    status_code=403,
                    message="Administrator access required.",
                    details=details,
                )
            if must_enrol_second_factor(user):
                raise _enrollment_required(user)
        if not await crud.check_user_permission(session, user=user, permission=action):
            raise AppError(
                code="resource.permission_denied",
                status_code=403,
                message="You are not allowed to do this.",
                details={**details, "user_id": str(user.id)},
            )


__all__ = [
    "ACTIONS",
    "AUTHENTICATED",
    "PUBLIC",
    "SUPERUSER",
    "Access",
    "Action",
    "Policy",
    "RowScope",
    "roles",
]
