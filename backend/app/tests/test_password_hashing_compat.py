"""Password hashes: the ones in the database still verify, the new ones
count every byte of the password.

The hashes below were produced by the previous implementation (passlib 1.7.4
+ bcrypt 4.0.1, ``CryptContext(schemes=["bcrypt"])``) and copied as they
were. They are the hashes an existing account holds until its next login: if
one of them stops verifying, that account is locked out.

passlib cut a password at 72 bytes in silence, where bcrypt >= 5 raises a
ValueError: the last cases keep that cut reproduced exactly for these old
hashes. New hashes no longer have it (the password is reduced to a keyed
digest before bcrypt).
"""

import base64
import hashlib

import bcrypt
import pytest

from app.core.security import (
    get_password_hash,
    password_hash_is_outdated,
    verify_password,
)

# (plain password, hash produced by passlib before the migration)
LEGACY_HASHES: list[tuple[str, str]] = [
    # 28 bytes
    (
        "correct horse battery staple",
        "$2b$12$bgcKJtZlolRSYXEXiQP6MeZz6H7z8z6EQZ.7wVzLupHCWevNzbQzC",
    ),
    # 30 bytes
    (
        "Motdepasse-Élève-Tahiti-2026",
        "$2b$12$S5FV6FeFaWSd5zK5VP1dOeKCIM5QpDs8kYXCYnwkHtN21pguaLXBi",
    ),
    # 28 bytes
    (
        "🔐-clé-très-longue-ç-ü",
        "$2b$12$xLhbQekluboWae9YCPkX8uj0EmwZY6CxwO8ITjdO.7vHQ20.VaHPi",
    ),
    # 1 bytes
    ("a", "$2b$12$pQghzOsKsXFSUM6FdhPvpuMCjZhc470L5qQAL0KJ1IbNWgRVJgEkK"),
    # 72 bytes
    (
        "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "$2b$12$ECBumhAnhi1FLakVbitdVe7/TPRCd.GZmeixA6UkFqvUyOGE7vhHe",
    ),
    # 100 bytes
    (
        "yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy",
        "$2b$12$tF5SzoflbnOf4pcF2AqFQukYhRqPwybLgsB8jDinZzWgocs0/JmQq",
    ),
    # 80 bytes
    (
        "éééééééééééééééééééééééééééééééééééééééé",
        "$2b$12$9/SbGwTD5wS4KNlvCbm8CuYdEHfQgA0bKmEncIbUas34KXD3WGyHm",
    ),
]


@pytest.mark.parametrize(("plain", "hashed"), LEGACY_HASHES)
def test_legacy_passlib_hashes_still_verify(plain: str, hashed: str) -> None:
    assert verify_password(plain, hashed) is True


@pytest.mark.parametrize(("plain", "hashed"), LEGACY_HASHES)
def test_legacy_hashes_reject_a_wrong_password(plain: str, hashed: str) -> None:
    # The wrong variant is prefixed, not suffixed: past 72 bytes a suffix
    # falls in the part that was cut and gives the SAME password.
    assert verify_password("faux-" + plain, hashed) is False


def test_legacy_hashes_are_outdated_new_ones_are_not() -> None:
    assert all(password_hash_is_outdated(hashed) for _, hashed in LEGACY_HASHES)
    assert password_hash_is_outdated(get_password_hash("x")) is False
    assert password_hash_is_outdated(None) is False
    assert password_hash_is_outdated("") is False


def test_new_hashes_are_marked_and_keep_the_cost() -> None:
    """Cost 12: lowering it would weaken every account created afterwards."""
    assert get_password_hash("x").startswith("bcrypt_sha256$$2b$12$")


def test_a_new_hash_fits_the_column() -> None:
    """``users.hashed_password`` is 128 characters wide."""
    assert len(get_password_hash("z" * 128)) == len("bcrypt_sha256$") + 60


def test_round_trip() -> None:
    pwd = "Motdepasse-Élève-2026"
    assert verify_password(pwd, get_password_hash(pwd)) is True
    assert verify_password("autre", get_password_hash(pwd)) is False


def test_every_byte_of_a_long_password_counts() -> None:
    """bcrypt alone reads 72 bytes: two passwords sharing them were the same
    password. No longer."""
    base = "m" * 72
    hashed = get_password_hash(base + "-end-A")
    assert verify_password(base + "-end-A", hashed) is True
    assert verify_password(base + "-end-B", hashed) is False
    assert verify_password(base, hashed) is False


def test_the_longest_accepted_password_hashes_and_verifies() -> None:
    """128 characters of four bytes each: far past what bcrypt accepts raw."""
    pwd = "🔐" * 128
    hashed = get_password_hash(pwd)
    assert verify_password(pwd, hashed) is True
    assert verify_password("🔐" * 127, hashed) is False


def test_the_bare_sha256_of_a_password_is_not_its_bcrypt_input() -> None:
    """The digest is keyed with the hash's salt: the SHA-256 of a password
    leaked elsewhere cannot be tried against our hash in its place."""
    pwd = "correct horse battery staple"
    stored = get_password_hash(pwd).removeprefix("bcrypt_sha256$").encode()
    bare = hashlib.sha256(pwd.encode()).digest()
    assert bcrypt.checkpw(base64.b64encode(bare), stored) is False
    assert bcrypt.checkpw(bare.hex().encode(), stored) is False


def test_a_legacy_hash_over_72_bytes_is_cut_not_rejected() -> None:
    """What the old hashes were computed on, kept for them alone: bcrypt >= 5
    refuses more than 72 bytes, the verification would raise instead of
    answering."""
    long_pwd = "z" * 100
    legacy = bcrypt.hashpw(long_pwd.encode()[:72], bcrypt.gensalt(rounds=4)).decode()
    assert verify_password(long_pwd, legacy) is True
    # The cut itself: the first 72 bytes are enough.
    assert verify_password("z" * 72, legacy) is True


def test_a_malformed_hash_is_a_failure_not_an_exception() -> None:
    """An empty or corrupted column answers no, it does not crash in 500."""
    for bad in (
        "",
        "not-a-hash",
        "$2b$12$too-short",
        "bcrypt_sha256$",
        "bcrypt_sha256$not-a-hash",
        "bcrypt_sha256$$2b$12$too-short",
    ):
        assert verify_password("whatever", bad) is False
