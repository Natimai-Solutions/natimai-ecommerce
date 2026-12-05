"""The fulfilment split written on an order line, read back (no database)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.features.order.services.fulfillment import (
    FulfillmentAllocation,
    FulfillmentSegment,
    format_fulfillment_segments_note,
    local_quantity,
    parse_fulfillment_segments_note,
    supplier_quantity,
)


def _line(quantity: int, notes: str | None) -> SimpleNamespace:
    return SimpleNamespace(quantity=quantity, notes=notes)


def test_round_trip_of_the_written_note() -> None:
    note = format_fulfillment_segments_note(
        [
            FulfillmentAllocation(FulfillmentSegment.LOCAL, Decimal("2")),
            FulfillmentAllocation(FulfillmentSegment.VIA_MAIN_WAREHOUSE, Decimal("3")),
        ]
    )
    assert note == "fulfillment_segments=local:2,consolidation_pf:3"
    assert parse_fulfillment_segments_note(note) == [
        ("local", Decimal("2")),
        ("consolidation_pf", Decimal("3")),
    ]
    assert supplier_quantity(_line(5, note)) == 3
    assert local_quantity(_line(5, note)) == Decimal("2")


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        ("fulfillment_segments=local:4", 0),
        ("fulfillment_segments=supplier_direct:4", 4),
        ("fulfillment_segments=local:1,supplier_direct:3", 3),
        # Legacy / foreign / broken notes: the full quantity (historical).
        (None, 4),
        ("", 4),
        ("gift wrap please", 4),
        ("fulfillment_segments=", 4),
        ("fulfillment_segments=local", 4),
        ("fulfillment_segments=local:abc", 4),
        ("fulfillment_segments=local:-1", 4),
        # Never negative, never more than the line.
        ("fulfillment_segments=local:9", 0),
        # A fractional local part never under-orders a unit.
        ("fulfillment_segments=local:2.5", 2),
    ],
)
def test_supplier_quantity(notes: str | None, expected: int) -> None:
    assert supplier_quantity(_line(4, notes)) == expected


def test_no_segment_writes_no_note() -> None:
    assert format_fulfillment_segments_note([]) is None
