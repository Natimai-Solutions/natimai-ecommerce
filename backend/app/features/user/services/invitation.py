"""Invitation of an account created by an administrator (A15).

An account created from the back office has no password known to anyone:
the invited person chooses one themselves by following a link received
by e-mail. This link reuses the “forgotten password” mechanism — same
``password_reset_token`` column (SHA-256 digest), same storefront page, same
``POST /login/reset-password`` endpoint — rather than a second set of tokens
that would have to be hardened and tested separately.

Two differences from the classic reset:

* the lifetime is **long** (72 h): the invited person is not waiting for the
  e-mail, they discover it;
* the account is marked **verified** at the moment the link is consumed, which
  ``reset_password`` already does.
"""

from __future__ import annotations

import datetime
import logging
import secrets

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.security import get_password_hash, hash_reset_token
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

#: Validité du lien d'invitation. Bien plus long qu'une réinitialisation
#: (30 min) : l'invité ne guette pas sa boîte mail.
INVITATION_TOKEN_TTL_HOURS = 72


def _utcnow() -> datetime.datetime:
    """Timezone-aware UTC timestamp, like the rest of the schema (timestamptz)."""
    return datetime.datetime.now(datetime.UTC)


def unusable_password_hash() -> str:
    """Hash of a password that nobody knows.

    ``User.hashed_password`` is non-null; an invited account must nevertheless
    only be openable after following the link. Hashing 32 random bytes
    thrown away at once gives a valid hash against which no input will
    succeed — and which cannot be told from another in the database.
    """
    return get_password_hash(secrets.token_urlsafe(32))


def issue_invitation_token(user: User) -> str:
    """Set an invitation token on ``user`` and return its value in clear.

    Does not commit: the caller decides on the transaction. A previous token
    (invitation resent) is simply replaced — a single valid link at a
    time.
    """
    token = secrets.token_urlsafe(32)
    user.password_reset_token = hash_reset_token(token)
    user.password_reset_token_expires = _utcnow() + datetime.timedelta(
        hours=INVITATION_TOKEN_TTL_HOURS
    )
    return token


def build_invitation_url(token: str) -> str:
    """Link to the storefront page for choosing the password, in invitation mode."""
    return f"{settings.FRONTEND_HOST.rstrip('/')}/reinitialiser?token={token}&mode=invitation"


async def send_invitation_email(
    session: AsyncSession, *, email: str, token: str, full_name: str | None
) -> bool:
    """Send the invitation e-mail; returns True if it went out.

    A failed sending is not an exception: the account already exists, the admin
    sees in the list that the invitation is pending and can resend it.
    Journaled, without being resendable as is: the link carries a token.
    """
    invitation_url = build_invitation_url(token)
    rendered = render_email(
        "account_invitation",
        invitation_url=invitation_url,
        full_name=full_name,
        valid_hours=INVITATION_TOKEN_TTL_HOURS,
        shop_name=await runtime_settings.get("shop_name"),
    )
    result = await send_email(
        session,
        recipient=email,
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        event_type="user.invited",
        resendable=False,
    )
    if settings.ENVIRONMENT == "local":
        # Confort de développement : sans mailer, le lien n'existerait nulle
        # part. Jamais journalisé hors local.
        logger.info("[DEV] invitation link for %s = %s", email, invitation_url)
    return bool(result.delivered)
