"""A hash from before the pre-hashing is replaced at the next login.

bcrypt reads 72 bytes: the old hashes were computed on the password cut
there. The password itself is only known when its owner signs in, so that is
when the account moves to a hash counting every byte. Real session: the
login commits, and the hash has to be the one read back from the database.
"""

import uuid

import bcrypt
import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import (
    get_password_hash,
    password_hash_is_outdated,
    verify_password,
)
from app.features.user.crud.user import crud_user
from app.features.user.models.user import User

_IP = "203.0.113.24"


def _legacy_hash(password: str) -> str:
    """What the previous implementation stored: bcrypt of the first 72 bytes."""
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=4)).decode()


async def _make_user(session: AsyncSession, hashed_password: str) -> str:
    email = f"rehash+{uuid.uuid4().hex[:8]}@t.l"
    session.add(User(email=email, hashed_password=hashed_password, is_active=True))
    await session.flush()
    return email


async def _stored_hash(session: AsyncSession, email: str) -> str:
    return (
        await session.exec(select(col(User.hashed_password)).where(User.email == email))
    ).one()


@pytest.mark.asyncio
async def test_a_successful_login_replaces_an_old_hash(
    db_session: AsyncSession,
) -> None:
    password = "p" * 72 + "-the-end-that-did-not-count"
    email = await _make_user(db_session, _legacy_hash(password))

    user = await crud_user.authenticate(
        session=db_session, email=email, password=password, client_ip=_IP
    )

    assert user is not None
    stored = await _stored_hash(db_session, email)
    assert password_hash_is_outdated(stored) is False
    assert verify_password(password, stored) is True
    # The end of the password counts now: the first 72 bytes no longer do.
    assert verify_password("p" * 72, stored) is False
    assert (
        await crud_user.authenticate(
            session=db_session, email=email, password="p" * 72, client_ip=_IP
        )
        is None
    )
    assert (
        await crud_user.authenticate(
            session=db_session, email=email, password=password, client_ip=_IP
        )
        is not None
    )


@pytest.mark.asyncio
async def test_a_failed_login_leaves_an_old_hash_as_it_is(
    db_session: AsyncSession,
) -> None:
    legacy = _legacy_hash("the-right-password")
    email = await _make_user(db_session, legacy)

    assert (
        await crud_user.authenticate(
            session=db_session, email=email, password="a-wrong-one", client_ip=_IP
        )
        is None
    )
    assert await _stored_hash(db_session, email) == legacy


@pytest.mark.asyncio
async def test_a_current_hash_is_not_rewritten(db_session: AsyncSession) -> None:
    current = get_password_hash("the-right-password")
    email = await _make_user(db_session, current)

    assert (
        await crud_user.authenticate(
            session=db_session,
            email=email,
            password="the-right-password",
            client_ip=_IP,
        )
        is not None
    )
    assert await _stored_hash(db_session, email) == current
