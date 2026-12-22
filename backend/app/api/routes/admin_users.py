"""Back office of the user accounts (A15).

GET   /admin/users                          — list (search, group / active filter)
POST  /admin/users                          — create an account + invitation e-mail
PATCH /admin/users/{id}                     — name, phone, group, activation
POST  /admin/users/{id}/resend-invitation   — resend the link as long as the account
                                               has never been opened

Until now the admin only saw the customers by way of an order or a group
request; creating an account for a professional customer met over the phone
required making them go through the storefront sign-up flow. The direct
group assignment (A9, ``POST /admin/users/{id}/assign-price-group``) existed
without a screen, for lack of a list to find the user — this module makes it
usable and folds it into the PATCH.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, EmailStr, Field
from sqlmodel import col, or_, select

from app.api.deps import CurrentSuperUser, SessionDep
from app.api.pagination import Pagination, fetch_page, pagination
from app.core.errors import AppError
from app.core.logging_config import mask_email
from app.core.security import new_security_stamp
from app.features.base.page import Page
from app.features.messaging import service as messaging_service
from app.features.product.models.price_group import PriceGroup
from app.features.user.crud.refresh_token import crud_user_refresh_token
from app.features.user.models.user import User
from app.features.user.services.invitation import (
    issue_invitation_token,
    send_invitation_email,
    unusable_password_hash,
)
from app.features.user.services.two_factor import disable as disable_two_factor
from app.features.user.staff import STAFF_ROLES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/users", tags=["admin-users"])


# ---------------------------------------------------------------------------
# Schémas
# ---------------------------------------------------------------------------


class AdminUserItem(BaseModel):
    """An account as the back office sees it.

    Nothing secret leaves it: neither hash nor token. ``invitation_expires_at``
    is only set as long as the account has never been opened — this is what
    tells “invited, pending” from “active customer”.
    """

    id: uuid.UUID
    email: str
    full_name: str | None
    phone: str | None
    is_active: bool
    is_superuser: bool
    #: Back-office role of a team member (lot ROLE): customer_service, sales.
    staff_role: str | None = None
    is_verified: bool
    price_group_id: uuid.UUID | None
    price_group_code: str | None = None
    price_group_label: str | None = None
    created_at: datetime.datetime | None
    last_login: datetime.datetime | None
    locked_until: datetime.datetime | None
    #: Double authentification active (administrateurs).
    totp_enabled: bool = False
    #: Vrai tant que personne ne s'est jamais connecté avec ce compte.
    invitation_pending: bool
    invitation_expires_at: datetime.datetime | None


class AdminUsersPublic(Page[AdminUserItem]):
    """Page of results."""


class AdminUserCreate(BaseModel):
    """Creation of an account by an admin. No password: the invited person
    chooses it themselves through the link they receive."""

    email: EmailStr
    full_name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=255)
    price_group_id: uuid.UUID | None = None
    is_superuser: bool = False
    #: Désactivable pour créer un compte « à blanc » (import, test) sans
    #: solliciter la personne ; l'invitation peut être envoyée plus tard.
    send_invitation: bool = True


class AdminUserUpdate(BaseModel):
    """Editable fields. All optional: only those provided change."""

    full_name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=255)
    price_group_id: uuid.UUID | None = None
    is_active: bool | None = None
    #: ``customer_service``, ``sales`` or null (no back-office access).
    staff_role: str | None = None


class InvitationResult(BaseModel):
    """Acknowledgement of the sending of an invitation."""

    user: AdminUserItem
    email_sent: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def invitation_pending(user: User) -> bool:
    """An account is “pending” as long as nobody has either followed the link
    (which sets ``is_verified``) or opened a session."""
    return not user.is_verified and user.last_login is None


def _to_item(user: User, group: PriceGroup | None) -> AdminUserItem:
    pending = invitation_pending(user)
    return AdminUserItem(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        staff_role=getattr(user, "staff_role", None),
        is_verified=user.is_verified,
        price_group_id=user.price_group_id,
        price_group_code=group.code if group is not None else None,
        price_group_label=group.label if group is not None else None,
        created_at=user.created_at,
        last_login=user.last_login,
        locked_until=user.locked_until,
        totp_enabled=bool(getattr(user, "totp_enabled", False)),
        invitation_pending=pending,
        invitation_expires_at=user.password_reset_token_expires if pending else None,
    )


async def _load_user(session: SessionDep, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise AppError(
            code="auth.user.not_found",
            status_code=404,
            message="Account not found.",
            details={"user_id": str(user_id)},
        )
    return user


async def _load_active_price_group(
    session: SessionDep, price_group_id: uuid.UUID
) -> PriceGroup:
    group = await session.get(PriceGroup, price_group_id)
    if group is None or not group.is_active:
        raise AppError(
            code="resource.not_found",
            status_code=404,
            message="Item not found.",
            details={"resource": "price_group", "id": str(price_group_id)},
        )
    return group


async def _group_of(session: SessionDep, user: User) -> PriceGroup | None:
    if user.price_group_id is None:
        return None
    return await session.get(PriceGroup, user.price_group_id)


# ---------------------------------------------------------------------------
# Liste
# ---------------------------------------------------------------------------


@router.get("", response_model=AdminUsersPublic)
async def list_users(
    session: SessionDep,
    _current_user: CurrentSuperUser,
    page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
    q: str | None = Query(
        default=None,
        max_length=255,
        description="Search on the e-mail or the name (case-insensitive)",
    ),
    price_group_id: uuid.UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    pending: bool | None = Query(
        default=None,
        alias="invitation_pending",
        description="True: pending invitations; False: opened accounts",
    ),
) -> AdminUsersPublic:
    """List the accounts, most recent first."""
    stmt = select(User)
    if q:
        needle = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(col(User.email).ilike(needle), col(User.full_name).ilike(needle))
        )
    if price_group_id is not None:
        stmt = stmt.where(User.price_group_id == price_group_id)
    if is_active is not None:
        stmt = stmt.where(col(User.is_active).is_(is_active))
    pending_clause = col(User.is_verified).is_(False) & col(User.last_login).is_(None)
    if pending is True:
        stmt = stmt.where(pending_clause)
    elif pending is False:
        stmt = stmt.where(~pending_clause)

    # The e-mail is unique: it settles equal dates.
    users, total = await fetch_page(
        session,
        stmt,
        page,
        (col(User.created_at).desc().nulls_last(), col(User.email)),
    )

    groups: dict[uuid.UUID, PriceGroup] = {}
    group_ids = {u.price_group_id for u in users if u.price_group_id is not None}
    if group_ids:
        rows = await session.exec(
            select(PriceGroup).where(col(PriceGroup.id).in_(group_ids))
        )
        groups = {g.id: g for g in rows}

    return AdminUsersPublic(
        data=[
            _to_item(u, groups.get(u.price_group_id) if u.price_group_id else None)
            for u in users
        ],
        count=total,
    )


# ---------------------------------------------------------------------------
# Création + invitation
# ---------------------------------------------------------------------------


@router.post("", response_model=InvitationResult, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> InvitationResult:
    """Create an account and, unless asked otherwise, send the invitation.

    The account is created **before** the sending: an e-mail that does not go
    out does not cancel the creation, the admin sees it (``email_sent``) and
    can resend.
    """
    email = str(payload.email).strip().lower()
    existing = (
        await session.exec(select(User).where(col(User.email) == email))
    ).first()
    if existing is not None:
        raise AppError(
            code="admin.user.email_taken",
            status_code=409,
            message="An account already uses this address.",
            details={"email": email, "user_id": str(existing.id)},
        )

    if payload.price_group_id is not None:
        await _load_active_price_group(session, payload.price_group_id)

    admin_id = current_user.id  # capturé avant commit (MissingGreenlet)
    user = User(
        email=email,
        full_name=payload.full_name,
        phone=payload.phone,
        price_group_id=payload.price_group_id,
        is_superuser=payload.is_superuser,
        is_active=True,
        # Prouvée seulement quand le lien est suivi (reset_password le pose).
        is_verified=False,
        hashed_password=unusable_password_hash(),
        has_password=False,
        created_at=_utcnow(),
        created_by_id=admin_id,
    )
    token = issue_invitation_token(user) if payload.send_invitation else None
    session.add(user)
    await session.commit()
    await session.refresh(user)

    email_sent = False
    if token is not None:
        email_sent = await send_invitation_email(
            session, email=email, token=token, full_name=user.full_name
        )

    logger.info(
        "Admin created user: user_id=%s email=%s superuser=%s invited=%s admin=%s",
        user.id,
        mask_email(email),
        payload.is_superuser,
        token is not None,
        admin_id,
    )
    # Rechargé après le commit : l'instance validée plus haut est expirée.
    group = await _group_of(session, user)
    return InvitationResult(user=_to_item(user, group), email_sent=email_sent)


@router.post("/{user_id}/resend-invitation", response_model=InvitationResult)
async def resend_invitation(
    user_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> InvitationResult:
    """Resend an invitation link (the previous one stops working).

    Refused as soon as the account has been opened once: from then on,
    “forgotten password” applies, at the person's initiative — an admin
    must not be able to take back control of an active account.
    """
    user = await _load_user(session, user_id)
    if not invitation_pending(user):
        raise AppError(
            code="admin.user.already_activated",
            status_code=409,
            message="This account is already activated: the invitation is no longer needed.",
            details={"user_id": str(user_id)},
        )
    if not user.is_active:
        raise AppError(
            code="admin.user.inactive",
            status_code=409,
            message="Disabled account: reactivate it before resending the invitation.",
            details={"user_id": str(user_id)},
        )

    admin_id = current_user.id
    email = user.email
    full_name = user.full_name
    token = issue_invitation_token(user)
    session.add(user)
    await session.commit()
    await session.refresh(user)

    email_sent = await send_invitation_email(
        session, email=email, token=token, full_name=full_name
    )
    logger.info(
        "Invitation resent: user_id=%s sent=%s admin=%s", user_id, email_sent, admin_id
    )
    group = await _group_of(session, user)
    return InvitationResult(user=_to_item(user, group), email_sent=email_sent)


# ---------------------------------------------------------------------------
# Modification
# ---------------------------------------------------------------------------


@router.patch("/{user_id}", response_model=AdminUserItem)
async def update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> AdminUserItem:
    """Edit the name, phone, price group or activation.

    Deactivating an account also cuts its open sessions: otherwise the
    person would stay signed in until their refresh token expires.
    """
    user = await _load_user(session, user_id)
    fields = payload.model_dump(exclude_unset=True)

    if fields.get("is_active") is False and user.id == current_user.id:
        raise AppError(
            code="admin.user.self_deactivation",
            status_code=400,
            message="You cannot deactivate your own account.",
            details={"user_id": str(user_id)},
        )

    if "price_group_id" in fields and fields["price_group_id"] is not None:
        await _load_active_price_group(session, fields["price_group_id"])

    role_changed = "staff_role" in fields and fields["staff_role"] != user.staff_role
    if role_changed:
        role = fields["staff_role"]
        if role is not None and role not in STAFF_ROLES:
            raise AppError(
                code="admin.user.staff_role",
                status_code=400,
                message="Unknown team role: {role}.",
                details={"field": "staff_role", "role": role},
            )
        if user.is_superuser:
            raise AppError(
                code="admin.user.staff_role_superuser",
                status_code=400,
                message="An administrator already has every right: no team role.",
                details={"field": "staff_role"},
            )

    for name, value in fields.items():
        setattr(user, name, value)
    if fields.get("is_active") is False or role_changed:
        # Rights changed: every open session ends (signs in again with them).
        user.security_stamp = new_security_stamp()
    user.modify_at = _utcnow()
    user.modify_by_id = current_user.id
    session.add(user)
    if fields.get("is_active") is False or role_changed:
        # The conversations held on channels the new role does not cover go
        # back to the queue (lot ROLE): their holder no longer sees them.
        await messaging_service.release_out_of_scope(session, user, current_user)

    if fields.get("is_active") is False or role_changed:
        await crud_user_refresh_token.revoke_all_active_for_user(
            session=session,
            user_id=user_id,
            reason="admin_deactivated"
            if fields.get("is_active") is False
            else "role_changed",
        )

    await session.commit()
    await session.refresh(user)
    logger.info(
        "Admin updated user: user_id=%s fields=%s admin=%s",
        user_id,
        sorted(fields),
        user.modify_by_id,
    )
    group = await _group_of(session, user)
    return _to_item(user, group)


@router.post("/{user_id}/2fa/reset", response_model=AdminUserItem)
async def reset_two_factor(
    user_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> AdminUserItem:
    """Turn off another administrator's two-factor authentication (lost
    phone, no recovery code left): they enrol again at their next sign-in.

    Never one's own — that goes through ``/users/me/2fa/disable``, which asks
    for the password and a code. Journaled like every admin action.
    """
    if user_id == current_user.id:
        raise AppError(
            code="auth.totp.reset_self",
            status_code=400,
            message="Disable your own two-factor authentication from “Security”.",
            details={},
        )
    user = await _load_user(session, user_id)
    disable_two_factor(user)
    session.add(user)
    # Lost phone or stolen session: the stored refresh sessions end with the
    # new security stamp, not 30 days later.
    await crud_user_refresh_token.revoke_all_active_for_user(
        session=session, user_id=user_id, reason="2fa_reset"
    )
    await session.commit()
    await session.refresh(user)
    group = (
        await session.get(PriceGroup, user.price_group_id)
        if user.price_group_id
        else None
    )
    return _to_item(user, group)
