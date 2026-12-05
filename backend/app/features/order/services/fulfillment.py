"""Where the units of an order line are served from (local stock or supplier).

The checkout splits each line between the shop's own stock (served first) and
the supplier, and records the split on the order line as text in
``OrderLine.notes``::

    fulfillment_segments=local:2,consolidation_pf:3

``OrderLine.quantity`` stays the full quantity the customer bought. Everything
that buys from or waits for the supplier (purchase orders, grouped
departures, goods receipt) must count only the supplier part:
:func:`supplier_quantity` is the one place that reads it back.

The writer (:func:`format_fulfillment_segments_note`) and the reader
(:func:`parse_fulfillment_segments_note`) live together so the format cannot
drift between them.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Protocol

NOTE_PREFIX = "fulfillment_segments="


class FulfillmentSegment(StrEnum):
    """Where an allocation is served from, and how it reaches the customer.

    Values are frozen: they are written into ``OrderLine.notes``
    (``fulfillment_segments=…``) and read back by reports and tests.
    """

    LOCAL = "local"  # own stock in the main warehouse
    SUPPLIER_DIRECT = "supplier_direct"  # dropshipping: supplier → customer
    # Supplier goods regrouped at the main warehouse before the last leg.
    # Historical value: the flow was born on the Polynesia corridor.
    VIA_MAIN_WAREHOUSE = "consolidation_pf"
    CONSOLIDATION_PF = "consolidation_pf"  # alias, kept for older call sites


@dataclass(frozen=True)
class FulfillmentAllocation:
    """A part of an order line and where it is served from."""

    segment: FulfillmentSegment
    quantity: Decimal
    # Origin place of this allocation (own warehouse for LOCAL, supplier origin
    # for supplier segments). Drives the first-leg route; None → generic fallback.
    origin_place_id: uuid.UUID | None = None


def _format_quantity(quantity: Decimal) -> str:
    if quantity == quantity.to_integral_value():
        return str(int(quantity))
    return format(quantity.normalize(), "f")


def format_fulfillment_segments_note(
    segments: list[FulfillmentAllocation],
) -> str | None:
    """The ``OrderLine.notes`` text recording the split (None: no segment)."""
    if not segments:
        return None
    serialized = ",".join(
        f"{segment.segment.value}:{_format_quantity(segment.quantity)}"
        for segment in segments
    )
    return f"{NOTE_PREFIX}{serialized}"


def parse_fulfillment_segments_note(
    notes: str | None,
) -> list[tuple[str, Decimal]] | None:
    """The ``(segment value, quantity)`` pairs of a note, in order.

    ``None`` when the note carries no readable split (no note, a legacy line,
    a free text, a malformed entry): the caller then falls back to the
    historical behaviour. Unknown segment values are returned as they are.
    """
    if not notes:
        return None
    start = notes.find(NOTE_PREFIX)
    if start < 0:
        return None
    payload = notes[start + len(NOTE_PREFIX) :].split()
    if not payload:
        return None
    pairs: list[tuple[str, Decimal]] = []
    for entry in payload[0].strip(";").split(","):
        name, sep, raw = entry.partition(":")
        if not sep or not name.strip():
            return None
        try:
            quantity = Decimal(raw.strip())
        except InvalidOperation:
            return None
        if not quantity.is_finite() or quantity < 0:
            return None
        pairs.append((name.strip(), quantity))
    return pairs or None


class _LineLike(Protocol):
    quantity: int
    notes: str | None


def local_quantity(line: _LineLike) -> Decimal:
    """Units of the line served from the shop's own stock (0 when unknown)."""
    pairs = parse_fulfillment_segments_note(line.notes)
    if pairs is None:
        return Decimal(0)
    return sum(
        (q for name, q in pairs if name == FulfillmentSegment.LOCAL.value),
        Decimal(0),
    )


def supplier_quantity(line: _LineLike) -> int:
    """Units of the line the supplier has to provide.

    The full quantity less the units served from local stock. A line with no
    readable split (legacy line, line written by another path) keeps its full
    quantity: the historical behaviour, never an under-order. Never negative.
    """
    full = Decimal(int(line.quantity))
    remaining = full - local_quantity(line)
    if remaining <= 0:
        return 0
    # A fractional local part never under-orders a unit.
    return min(int(full), math.ceil(remaining))


__all__ = [
    "NOTE_PREFIX",
    "FulfillmentAllocation",
    "FulfillmentSegment",
    "format_fulfillment_segments_note",
    "local_quantity",
    "parse_fulfillment_segments_note",
    "supplier_quantity",
]
