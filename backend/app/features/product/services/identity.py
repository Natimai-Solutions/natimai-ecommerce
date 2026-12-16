"""Identity of an item beyond the supplier reference.

The same physical product can arrive under a different reference (the
supplier renumbers, a file types the reference differently); what does not
change is the barcode (EAN-13 / UPC-A) and, failing that, the pair
brand + manufacturer part number. These helpers normalise these keys so that
the matching at import (see ``supplier_sync_orchestrator``) and, later,
a storefront grouping “other offers” compare the same thing.
"""

from __future__ import annotations

import re

_DIGITS_RE = re.compile(r"\D+")
#: « 3,66397E+12 » : Excel a converti le code-barres en nombre et perdu des
#: chiffres ; le comparer ferait rapprocher n'importe quoi.
_SCIENTIFIC_RE = re.compile(r"\d[.,]?\d*[eE][+-]?\d+")
#: En dessous, ce n'est pas un GTIN (EAN-8 est le plus court) mais du bruit.
_MIN_GTIN_LENGTH = 8


def normalize_gtin(value: str | None) -> str | None:
    """Keep only the digits; ``None`` if too short to be a barcode."""
    if not value:
        return None
    if _SCIENTIFIC_RE.search(str(value)):
        return None
    digits = _DIGITS_RE.sub("", str(value))
    if len(digits) < _MIN_GTIN_LENGTH:
        return None
    return digits


def gtin_variants(value: str | None) -> set[str]:
    """All the equivalent spellings of a barcode.

    A UPC-A (12 digits) is the EAN-13 of the same value preceded by a zero;
    Excel exports often lose the leading zeros. So the value is compared
    raw, without its leading zeros, and with a zero in front.
    """
    digits = normalize_gtin(value)
    if digits is None:
        return set()
    variants = {digits}
    stripped = digits.lstrip("0")
    if len(stripped) >= _MIN_GTIN_LENGTH:
        variants.add(stripped)
    if len(digits) == 12:
        variants.add("0" + digits)
    return variants


def normalize_text_key(value: str | None) -> str | None:
    """Comparison key insensitive to case and to the surrounding spaces."""
    if value is None:
        return None
    key = str(value).strip().casefold()
    return key or None


def canonical_gtin(value: str | None) -> str | None:
    """Canonical form of a barcode: digits without leading zeros.

    Two equivalent spellings (UPC-A, EAN-13 with a leading zero, zeros lost
    by Excel) give the same key.
    """
    digits = normalize_gtin(value)
    if digits is None:
        return None
    stripped = digits.lstrip("0")
    return stripped if len(stripped) >= _MIN_GTIN_LENGTH else digits


def product_identity_key(product: object) -> str | None:
    """“Same physical product” key, all suppliers taken together.

    The barcode first (EAN then UPC), otherwise brand + manufacturer part
    number; ``None`` when the item has none of these — it is then grouped
    with nobody.
    """
    for attr in ("ean", "upc"):
        key = canonical_gtin(getattr(product, attr, None))
        if key:
            return f"gtin:{key}"
    maker = normalize_text_key(getattr(product, "manufacturer", None))
    part = normalize_text_key(getattr(product, "vendor_part_number", None))
    if maker and part:
        return f"mpn:{maker}|{part}"
    return None
