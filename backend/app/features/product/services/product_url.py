"""The address of a product page on the storefront: ``/produit/<id>/<slug>``.

The slug is built from the product's name in the shop's source language,
whatever language the page is read in: one address per product, the English
version only adding ``?lang=en`` (search engines see the same page in two
languages, not two products). Same rule as ``slugifyProductName`` in the
storefront (``frontend/src/utils/productRoute.ts``), kept in sync by hand.
"""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def product_slug(name: str | None) -> str:
    """``Écran 27" Dell`` → ``ecran-27-dell`` (at most 90 characters)."""
    decomposed = unicodedata.normalize("NFD", (name or "").lower())
    stripped = "".join(ch for ch in decomposed if not ("\u0300" <= ch <= "\u036f"))
    return _NON_ALNUM.sub("-", stripped).strip("-")[:90]
