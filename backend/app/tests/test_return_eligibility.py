"""The return rules (12/2026): who may return what, for which reason."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.features.returns.eligibility import (
    LineFacts,
    OrderFacts,
    ReturnReason,
    line_refusal,
    order_refusal,
    withdrawal_deadline,
)

DELIVERED = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _order(**changes: object) -> OrderFacts:
    values: dict[str, object] = {
        "status": "Delivered",
        "delivered_at": DELIVERED,
        "customer_kind": "consumer",
    }
    values.update(changes)
    return OrderFacts(**values)  # type: ignore[arg-type]


def _line(**changes: object) -> LineFacts:
    values: dict[str, object] = {
        "quantity": 2,
        "already_returned": 0,
        "is_service": False,
        "is_gift_card": False,
        "returnable": True,
        "warranty_until": None,
    }
    values.update(changes)
    return LineFacts(**values)  # type: ignore[arg-type]


def _refusal(order: OrderFacts, reason: ReturnReason, days_after: float) -> str | None:
    return order_refusal(
        order,
        reason,
        now=DELIVERED + timedelta(days=days_after),
        withdrawal_days=14,
    )


def test_withdrawal_within_the_period_for_consumers_only() -> None:
    w = ReturnReason.WITHDRAWAL
    assert _refusal(_order(), w, 13.9) is None
    assert _refusal(_order(), w, 14.1) == "expired"
    assert _refusal(_order(customer_kind="professional"), w, 1) == "professional"
    assert (
        order_refusal(_order(), w, now=DELIVERED, withdrawal_days=0) == "no_withdrawal"
    )
    assert withdrawal_deadline(DELIVERED, 14) == DELIVERED + timedelta(days=14)
    assert withdrawal_deadline(None, 14) is None


def test_defects_and_delivery_errors_have_no_withdrawal_period() -> None:
    for reason in (ReturnReason.DEFECT, ReturnReason.WRONG_ITEM):
        assert _refusal(_order(), reason, 200) is None
        assert _refusal(_order(customer_kind="professional"), reason, 200) is None


def test_the_order_must_be_delivered_and_open() -> None:
    for reason in ReturnReason:
        assert _refusal(_order(delivered_at=None), reason, 1) == "not_delivered"
        assert _refusal(_order(status="Refunded"), reason, 1) == "closed"
        assert _refusal(_order(status="Cancelled"), reason, 1) == "closed"


def test_lines() -> None:
    today = date(2026, 12, 5)
    w, d = ReturnReason.WITHDRAWAL, ReturnReason.DEFECT
    assert line_refusal(_line(), w, today=today) is None
    assert line_refusal(_line(already_returned=1), w, today=today) is None
    assert line_refusal(_line(already_returned=2), w, today=today) == "already_returned"
    assert line_refusal(_line(returnable=False), w, today=today) == "not_returnable"
    # A non-returnable article is still taken back when faulty.
    assert line_refusal(_line(returnable=False), d, today=today) is None
    for never in ({"is_service": True}, {"is_gift_card": True}):
        for reason in ReturnReason:
            assert line_refusal(_line(**never), reason, today=today) == "not_returnable"
    assert (
        line_refusal(_line(warranty_until=date(2026, 12, 4)), d, today=today)
        == "out_of_warranty"
    )
    assert line_refusal(_line(warranty_until=date(2026, 12, 5)), d, today=today) is None
