"""Per-field locks on the synchronised products (A14).

A supplier product is rewritten at every Ingram synchronisation and at every
Icecat enrichment. So that an admin can correct a title, a description or an
image without being overwritten, ``Product.overridden_fields`` lists the
fields they set by hand: the two automatic write flows **must** remove
these keys from what they apply. This module is the only place that knows
the rule — the admin adds locks to it, the sync and the enrichment respect
them, the admin can remove some.

Choice (b) “locks” rather than (a) “override columns” means that the
supplier value is not kept alongside: releasing a field does not restore
it at once, it is the next synchronisation (every 2 h) or the next
enrichment that brings it back.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: Drapeaux et tenue de livre : jamais des « contenus » qu'un admin verrouille.
LOCK_EXEMPT_FIELDS = frozenset(
    {
        "is_active",
        "is_admin_active",
        "is_draft",
        "overridden_fields",
        # Admin publication decision: neither the sync nor Icecat write it.
        "published_without_enrichment",
        # Back-office only (R9 / T3): no supplier feed ever writes it.
        "translations",
        # Restock rule of the warehouse: no supplier feed writes it.
        "restock_threshold",
        "restock_target",
    }
)


#: How many gallery images a product may carry.
GALLERY_MAX_IMAGES = 20


def clean_gallery_urls(urls: Iterable[str] | None) -> list[str]:
    """The gallery as stored: trimmed, non-empty, deduplicated, capped
    (``GALLERY_MAX_IMAGES``), each URL at most 500 characters."""
    out: list[str] = []
    for raw in urls or ():
        url = str(raw or "").strip()
        if not url or url in out:
            continue
        if len(url) > 500:
            raise ValueError("an image URL is longer than 500 characters")
        out.append(url)
        if len(out) == GALLERY_MAX_IMAGES:
            break
    return out


def merge_locks(existing: Iterable[str] | None, edited: Iterable[str]) -> list[str]:
    """Add the edited fields to the existing locks (sorted, no duplicates)."""
    locks = set(existing or ()) | {f for f in edited if f not in LOCK_EXEMPT_FIELDS}
    return sorted(locks)


def release_lock(existing: Iterable[str] | None, field: str) -> list[str]:
    """Remove a lock; returns the remaining list (sorted)."""
    return sorted(f for f in (existing or ()) if f != field)


def strip_locked(
    data: Mapping[str, Any], locked: Iterable[str] | None
) -> dict[str, Any]:
    """Copy of ``data`` without the locked fields.

    Omitting a key from a partial update leaves the persisted value
    intact: this is how the sync and the enrichment “respect” a lock,
    without having to know the admin's value.
    """
    locks = set(locked or ())
    if not locks:
        return dict(data)
    return {key: value for key, value in data.items() if key not in locks}
