"""The customer's IBAN for a refund by transfer: checked, encrypted, masked.

An order paid by transfer, cheque or cash is refunded by a transfer the shop
makes by hand (lot 4): the return form asks for the account. The IBAN is
checked (shape and ISO 13616 mod-97 key), stored encrypted with
``app.core.secrets_box`` and only ever shown masked (``FR76 **** **** 1234``).
"""

from __future__ import annotations

import re
from datetime import datetime

from app.core.secrets_box import decrypt_json, encrypt_json
from app.features.returns.models import ReturnRequest

_SHAPE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")


def normalize_iban(raw: str | None) -> str:
    """Upper case, without spaces or dashes."""
    return re.sub(r"[\s-]+", "", raw or "").upper()


def iban_is_valid(raw: str | None) -> bool:
    """Shape (country, check digits, 11 to 30 characters) and mod-97 key."""
    iban = normalize_iban(raw)
    if not _SHAPE.match(iban):
        return False
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(char, 36)) for char in rearranged)
    return int(digits) % 97 == 1


def mask_iban(raw: str | None) -> str:
    """``FR76 **** **** 1234``: country and key, then the last four."""
    iban = normalize_iban(raw)
    if len(iban) < 8:
        return "****"
    return f"{iban[:4]} **** **** {iban[-4:]}"


def encrypt_iban(iban: str) -> str:
    """Encrypted form of a (normalized) IBAN; ``secrets.no_key`` without key."""
    return encrypt_json({"iban": normalize_iban(iban)})


def decrypt_iban(token: str | None) -> str | None:
    """The IBAN in clear, for the refund (lot 4); None when unreadable."""
    return decrypt_json(token).get("iban") or None


def erase_iban(request: ReturnRequest, moment: datetime) -> None:
    """Forget the account once no transfer will be made with it: the return
    is refunded, refused or closed without a refund."""
    if request.iban_encrypted or request.iban_masked or request.iban_holder:
        request.iban_encrypted = None
        request.iban_masked = None
        request.iban_holder = None
        request.iban_erased_at = moment


__all__ = [
    "decrypt_iban",
    "encrypt_iban",
    "erase_iban",
    "iban_is_valid",
    "mask_iban",
    "normalize_iban",
]
