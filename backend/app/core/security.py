import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import bcrypt
import jwt

from app.core.config import settings

# bcrypt reads the first 72 bytes of what it is given and nothing after: two
# passwords sharing those bytes were one and the same. A password is therefore
# reduced to a digest of fixed size before bcrypt sees it, so that every byte
# of it counts.
#
# The digest is an HMAC-SHA-256 keyed with the hash's own salt, in base64 (44
# ASCII bytes, no NUL). Keyed, not a bare SHA-256: with a bare one, the SHA-256
# of a password leaked by another site could be tried against our bcrypt
# without knowing the password itself. This is the construction of passlib's
# ``bcrypt_sha256`` (version 2).
#
# Such a hash is stored behind the marker below. A hash without it dates from
# before: bcrypt was given the password itself, cut at 72 bytes (what passlib
# did in silence, and bcrypt >= 5 refuses with a ValueError). It is still
# verified that way, bytes and not characters, and replaced by a marked hash
# at the account's next successful login (``CrudUser.authenticate``).
_PREHASHED_MARKER = "bcrypt_sha256$"
_BCRYPT_MAX_BYTES = 72
#: ``$2b$12$`` and the 22 characters of the salt: what ``bcrypt.gensalt``
#: returns, and the first bytes of every bcrypt hash.
_BCRYPT_SALT_LENGTH = 29


def _prehashed(password: str, salt: bytes) -> bytes:
    """What bcrypt is given for ``password`` under ``salt``."""
    digest = hmac.new(salt, password.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest)


def _legacy_bcrypt_input(password: str) -> bytes:
    """What bcrypt was given before the pre-hashing: the password itself,
    cut at 72 bytes (possibly in the middle of a UTF-8 character)."""
    return password.encode("utf-8")[:_BCRYPT_MAX_BYTES]


ALGORITHM = "HS256"


def new_security_stamp() -> str:
    """A fresh ``User.security_stamp``: changing it closes every session.

    The access token carries the stamp it was issued with (``stp``); the API
    refuses a token whose stamp is no longer the user's. Rotated on password
    change or reset, deactivation, change of rights and 2FA reset — what
    must not wait for the 15 minutes of an access token to expire.
    """
    return secrets.token_hex(16)


def create_access_token(
    subject: str | Any, expires_delta: timedelta, stamp: str | None = None
) -> str:
    """Create access token."""
    expire = datetime.now(UTC) + expires_delta
    to_encode = {"exp": expire, "sub": str(subject), "type": "access", "stp": stamp}
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


#: Lifetime of a homepage preview link (chantier accueil et messagerie, A4).
PREVIEW_TOKEN_MINUTES = 15


def create_preview_token(
    subject: str | Any,
    stamp: str,
    *,
    kind: str = "homepage_preview",
    target: str | None = None,
) -> tuple[str, datetime]:
    """A token that only opens a preview — the homepage's (drafts, simulated
    date and audience) or a blog draft's (``kind="blog_preview"``, ``target``
    the article's id): its own type, refused as an access token and the other
    way round, tied to the back-office user's ``security_stamp``."""
    expire = datetime.now(UTC) + timedelta(minutes=PREVIEW_TOKEN_MINUTES)
    to_encode: dict[str, Any] = {
        "exp": expire,
        "sub": str(subject),
        "type": kind,
        "stp": stamp,
    }
    if target is not None:
        to_encode["tgt"] = target
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM), expire


def create_refresh_token(
    subject: str | Any,
    expires_delta: timedelta,
    jti: str | None = None,
    stamp: str | None = None,
) -> str:
    """Create refresh token.

    It carries the user's ``security_stamp`` like the access token: the
    refresh endpoint refuses it once the stamp changed (password, 2FA reset,
    deactivation…), even if a path forgot to revoke the stored session.
    """
    expire = datetime.now(UTC) + expires_delta
    refresh_jti = jti or str(uuid.uuid4())
    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "type": "refresh",
        "jti": refresh_jti,
        "stp": stamp,
    }
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> dict[str, Any]:
    """Execute decode token."""
    # jwt.decode est déjà typé dict[str, Any] : le cast était redondant.
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Whether ``plain_password`` is the password of ``hashed_password``."""
    try:
        if hashed_password.startswith(_PREHASHED_MARKER):
            stored = hashed_password[len(_PREHASHED_MARKER) :].encode("utf-8")
            return bcrypt.checkpw(
                _prehashed(plain_password, stored[:_BCRYPT_SALT_LENGTH]), stored
            )
        return bcrypt.checkpw(
            _legacy_bcrypt_input(plain_password), hashed_password.encode("utf-8")
        )
    except ValueError:
        # An unreadable hash (empty column, cut, another format) is a failed
        # authentication, not a 500.
        return False


def get_password_hash(password: str) -> str:
    """The hash to store for ``password``: bcrypt (cost 12) of its keyed
    digest, behind the marker that says so."""
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(_prehashed(password, salt), salt)
    return _PREHASHED_MARKER + hashed.decode("utf-8")


def password_hash_is_outdated(hashed_password: str | None) -> bool:
    """A hash from before the pre-hashing, to replace once its password is
    known again (a successful login)."""
    return bool(hashed_password) and not str(hashed_password).startswith(
        _PREHASHED_MARKER
    )


async def averify_password(plain_password: str, hashed_password: str) -> bool:
    """:func:`verify_password` off the event loop: bcrypt (cost 12) takes
    ~0.25 s of CPU, during which a request handler would block every other
    request of the worker — a burst of logins froze the API."""
    return await anyio.to_thread.run_sync(
        verify_password, plain_password, hashed_password
    )


async def aget_password_hash(password: str) -> str:
    """:func:`get_password_hash` off the event loop (see :func:`averify_password`)."""
    return await anyio.to_thread.run_sync(get_password_hash, password)


def hash_reset_token(token: str) -> str:
    """Digest of an account recovery token (forgotten password,
    invitation). SHA-256 is enough: the token is already random (32 bytes
    of entropy), a bcrypt would only protect against a dictionary attack,
    which makes no sense here. Deterministic, hence searchable in the database.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
