"""Reset of a forgotten password (PP-F).

The ``password_reset_token`` and ``password_reset_token_expires`` columns
existed on ``User`` without any route using them: a customer who had lost
their password had no way of getting back into their account.

Three precautions shape this flow:

* **Reveal nothing.** The request always answers the same thing, whether the
  address has an account or not. Otherwise, the endpoint becomes an account
  existence test even handier than the login — which was hardened precisely
  for that (S4).
* **Store a digest, not the token.** The token goes out by e-mail; the database
  only keeps its SHA-256. A leak of the table therefore does not allow anyone
  to take control of the accounts.
* **Invalidate the sessions.** A password change revokes the refresh
  tokens: if the password was lost because it was compromised, letting the
  existing sessions live would empty the operation of its meaning.
"""

from __future__ import annotations

import datetime
import logging
import secrets

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field
from sqlmodel import col, select

from app.api.deps import SessionDep
from app.core import runtime_settings
from app.core.config import settings
from app.core.errors import AppError
from app.core.rate_limit import get_client_ip, hit_rate_limit
from app.core.security import (
    aget_password_hash,
    hash_reset_token,
    new_security_stamp,
)
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import queue_email
from app.features.user.crud.refresh_token import crud_user_refresh_token
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(tags=["login"])

#: Durée de validité du lien. Court : c'est un jeton de reprise de compte
#: envoyé par email, un canal qu'on ne maîtrise pas.
RESET_TOKEN_TTL_MINUTES = 30


class ForgotPasswordRequest(BaseModel):
    """Request to send a reset link."""

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    """New password, together with the token received by e-mail."""

    token: str = Field(..., min_length=16, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)


class OkMessage(BaseModel):
    """Generic acknowledgement."""

    message: str


#: Réponse volontairement identique dans tous les cas — voir le docstring.
_NEUTRAL_RESPONSE = OkMessage(
    message=("If an account exists for this address, a reset link has just been sent.")
)


def _utcnow() -> datetime.datetime:
    """Timezone-aware UTC timestamp, like the rest of the schema (timestamptz)."""
    return datetime.datetime.now(datetime.UTC)


async def _send_reset_email(session: SessionDep, email: str, token: str) -> None:
    """Queue the reset link: sent by the worker, so the answer takes the same
    time whether the account exists or not."""
    reset_url = f"{settings.FRONTEND_HOST.rstrip('/')}/reinitialiser?token={token}"
    rendered = render_email(
        "password_reset",
        reset_url=reset_url,
        valid_minutes=RESET_TOKEN_TTL_MINUTES,
        shop_name=runtime_settings.peek("shop_name"),
    )
    await queue_email(
        session,
        recipient=email,
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        event_type="password.reset_requested",
        resendable=False,  # carries a valid reset link
    )
    if settings.ENVIRONMENT == "local":
        # Confort de développement : sans mailer configuré, le lien n'existerait
        # nulle part. Jamais journalisé hors local.
        logger.info("[DEV] password reset link for %s = %s", email, reset_url)


@router.post("/login/forgot-password", response_model=OkMessage)
async def forgot_password(
    body: ForgotPasswordRequest,
    session: SessionDep,
    request: Request,
) -> OkMessage:
    """Send a reset link, without revealing whether the account exists."""
    client_ip = get_client_ip(request)
    if await hit_rate_limit(
        f"password-reset:ip:{client_ip}",
        limit=settings.PASSWORD_RESET_RATE_LIMIT_ATTEMPTS,
        window_seconds=settings.PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS,
    ):
        # Le throttle protège autant la boîte du client (harcèlement par
        # renvois) que le quota du fournisseur d'emails.
        raise AppError(
            code="password_reset.rate_limited",
            status_code=429,
            message="Too many requests. Try again in a few minutes.",
            details={
                "retry_after_seconds": (
                    settings.PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS
                )
            },
        )

    email = str(body.email).strip().lower()
    result = await session.exec(select(User).where(col(User.email) == email))
    user = result.first()

    # Compte inexistant ou désactivé : même réponse, aucun email.
    if user is not None and user.is_active:
        token = secrets.token_urlsafe(32)
        user.password_reset_token = hash_reset_token(token)
        user.password_reset_token_expires = _utcnow() + datetime.timedelta(
            minutes=RESET_TOKEN_TTL_MINUTES
        )
        session.add(user)
        await session.commit()
        await _send_reset_email(session, email, token)

    return _NEUTRAL_RESPONSE


@router.post("/login/reset-password", response_model=OkMessage)
async def reset_password(
    body: ResetPasswordRequest,
    session: SessionDep,
) -> OkMessage:
    """Set a new password from the token received by e-mail."""
    token_hash = hash_reset_token(body.token)
    result = await session.exec(
        select(User).where(col(User.password_reset_token) == token_hash)
    )
    user = result.first()

    expired = (
        user is not None
        and user.password_reset_token_expires is not None
        and user.password_reset_token_expires < _utcnow()
    )
    if user is None or expired or not user.is_active:
        # Un seul code d'erreur : distinguer « inconnu » de « expiré »
        # apprendrait à un attaquant qu'un jeton deviné a existé.
        raise AppError(
            code="password_reset.token.invalid",
            status_code=400,
            message="Invalid or expired reset link.",
            details={"reason": "invalid_or_expired"},
        )

    user.hashed_password = await aget_password_hash(body.password)
    user.has_password = True
    user.security_stamp = new_security_stamp()
    # Jeton à usage unique.
    user.password_reset_token = None
    user.password_reset_token_expires = None
    # Le lien n'a pu être suivi que depuis la boîte mail : l'adresse est donc
    # prouvée. C'est ce qui active un compte créé par un admin (A15), dont
    # l'invitation emprunte ce même flux ; pour un compte ordinaire non
    # vérifié, c'est une preuve de plus, pas un contournement.
    user.is_verified = True
    # Un compte ouvert au paiement sans mot de passe devient un compte client.
    user.is_guest = False
    # Le compte a pu être verrouillé par les tentatives ratées qui ont mené
    # ici : reprendre la main doit lever le verrou.
    user.failed_login_attempts = 0
    user.locked_until = None
    session.add(user)

    # Toutes les sessions ouvertes tombent : si le mot de passe a été perdu
    # parce qu'il était compromis, en laisser vivre une viderait l'opération
    # de son sens.
    await crud_user_refresh_token.revoke_all_active_for_user(
        session=session, user_id=user.id, reason="password_reset"
    )
    await session.commit()

    return OkMessage(message="Password reset. You can sign in.")
