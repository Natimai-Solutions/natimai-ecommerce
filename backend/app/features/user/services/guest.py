"""Order without an account: the “guest” account opened at payment.

The order funnel (addresses, quote, delivery, payment, tracking) relies on
an account. Rather than writing a second one for the visitors, the payment
opens an account **without a password**, marked ``is_guest``, and the session
of the browser that created it: what follows is everyone's funnel.

Three rules follow from this:

* **Never a session on an existing account.** An e-mail address already
  known opens nothing: otherwise typing someone else's e-mail would be enough
  to read their orders and their addresses. A former guest receives a link
  to take their account back; a customer signs in.
* **The account becomes a customer account by the proof of the address**: the
  link received by e-mail (same token as the admin invitation, A15), the
  sign-up by e-mail code or a verified OAuth sign-in. The sessions opened
  until then fall: nothing proved that the starting browser was theirs.
* **The account is offered, not imposed**: after the order, the storefront
  offers to send this link; otherwise the tracking goes through the signed
  link of the e-mails.
"""

from __future__ import annotations

import logging

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.security import new_security_stamp
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import queue_email
from app.features.user.crud.refresh_token import crud_user_refresh_token
from app.features.user.models.user import User
from app.features.user.services.invitation import (
    INVITATION_TOKEN_TTL_HOURS,
    build_invitation_url,
    issue_invitation_token,
    unusable_password_hash,
)

logger = logging.getLogger(__name__)


def new_guest_user(*, email: str, full_name: str, phone: str | None) -> User:
    """A passwordless, unverified customer account (not added to the session)."""
    return User(
        email=email,
        full_name=full_name,
        phone=phone,
        is_active=True,
        is_verified=False,
        is_guest=True,
        hashed_password=unusable_password_hash(),
        has_password=False,
    )


async def claim_guest_account(session: AsyncSession, user: User) -> None:
    """The owner of the address takes the account over (no commit).

    Every session opened so far is closed: it was opened by whoever typed the
    address at checkout, which proves nothing.
    """
    if not user.is_guest:
        return
    user.is_guest = False
    user.is_verified = True
    user.security_stamp = new_security_stamp()
    session.add(user)
    await crud_user_refresh_token.revoke_all_active_for_user(
        session=session, user_id=user.id, reason="guest_claimed"
    )


async def send_guest_activation_link(session: AsyncSession, user: User) -> None:
    """E-mail the link that turns the guest account into a customer account.

    Same token as an admin invitation: the link opens the « choisir un mot de
    passe » page, and following it proves the address. Commits the token.
    """
    email = user.email
    full_name = user.full_name
    token = issue_invitation_token(user)
    session.add(user)
    await session.commit()
    url = build_invitation_url(token)
    rendered = render_email(
        "guest_account",
        activation_url=url,
        full_name=full_name,
        valid_hours=INVITATION_TOKEN_TTL_HOURS,
        shop_name=await runtime_settings.get("shop_name"),
    )
    await queue_email(
        session,
        recipient=email,
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        event_type="user.guest_activation",
        resendable=False,  # carries a valid link
    )
    if settings.ENVIRONMENT == "local":
        # Sans mailer en local, le lien n'existerait nulle part. Jamais
        # journalisé hors local.
        logger.info("[DEV] guest activation link for %s = %s", email, url)


__all__ = [
    "claim_guest_account",
    "new_guest_user",
    "send_guest_activation_link",
]
