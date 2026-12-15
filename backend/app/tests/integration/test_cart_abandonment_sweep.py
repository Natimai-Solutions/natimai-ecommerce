"""Integration: the abandoned-cart sweep (real Postgres).

A quiet open cart is reminded once (one ``cart.abandoned`` outbox event, the
cart stamped); a fresh one, an ordered one, an empty one or an opted-out
customer's are not. The back-office overview counts them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.pagination import Pagination
from app.api.routes.admin_carts import list_abandoned_carts
from app.core.config import settings
from app.features.cart.models.cart import Cart, CartItem
from app.features.cart.services.abandonment import (
    EVENT_CART_ABANDONED,
    remind_abandoned_carts,
)
from app.features.product.models.product import PricingMode, Product, SaleMode
from app.features.user.models.user import User
from app.features.user.models.user_preference import UserPreference
from app.outbox.models import OutboxEvent
from app.tests.factories import make_admin

NOW = datetime(2026, 9, 10, 12, 0, tzinfo=UTC)


async def _user(
    session: AsyncSession, *, marketing: bool | None = None, verified: bool = True
) -> User:
    user = User(
        email=f"c+{uuid.uuid4().hex[:8]}@test.local",
        full_name="Client Test",
        is_active=True,
        is_verified=verified,
        hashed_password="x",
    )
    session.add(user)
    await session.flush()
    if marketing is not None:
        session.add(UserPreference(user_id=user.id, marketing_email_enabled=marketing))
        await session.flush()
    return user


async def _cart(
    session: AsyncSession,
    user: User,
    product: Product | None,
    *,
    quiet_hours: float,
    checked_out: bool = False,
) -> Cart:
    stamp = NOW - timedelta(hours=quiet_hours)
    cart = Cart(
        user_id=user.id,
        currency="XPF",
        total_amount=Decimal("1500.00"),
        is_checked_out=checked_out,
        created_at=stamp,
        last_activity_at=stamp,
    )
    session.add(cart)
    await session.flush()
    if product is not None:
        session.add(
            CartItem(
                cart_id=cart.id,
                product_id=product.id,
                quantity=1,
                unit_price=Decimal("1500.00"),
                is_active=not checked_out,
            )
        )
        await session.flush()
    return cart


@pytest.mark.asyncio
async def test_quiet_open_carts_are_reminded_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "CART_ABANDONMENT_REMINDER_DELAY_HOURS", 24)
    monkeypatch.setattr(settings, "CART_ABANDONMENT_MAX_AGE_DAYS", 14)
    product = Product(
        name="Câble", pricing_mode=PricingMode.FIXED, base_price=Decimal("1500")
    )
    db_session.add(product)
    await db_session.flush()

    quiet = await _cart(db_session, await _user(db_session), product, quiet_hours=30)
    fresh = await _cart(db_session, await _user(db_session), product, quiet_hours=2)
    ordered = await _cart(
        db_session, await _user(db_session), product, quiet_hours=30, checked_out=True
    )
    empty = await _cart(db_session, await _user(db_session), None, quiet_hours=30)
    ancient = await _cart(
        db_session, await _user(db_session), product, quiet_hours=24 * 20
    )
    opted_out = await _cart(
        db_session, await _user(db_session, marketing=False), product, quiet_hours=30
    )
    # Read before any commit: committed rows expire and cannot lazy-load.
    quiet_id = quiet.id
    await db_session.commit()

    stats = await remind_abandoned_carts(db_session, now=NOW)
    assert stats["reminded"] == 1
    assert stats["skipped_opt_out"] == 1

    events = (
        await db_session.exec(
            select(OutboxEvent).where(col(OutboxEvent.type) == EVENT_CART_ABANDONED)
        )
    ).all()
    assert [e.payload["cart_id"] for e in events] == [str(quiet_id)]
    assert events[0].payload["items"][0]["name"] == "Câble"

    for cart in (quiet, fresh, ordered, empty, ancient, opted_out):
        await db_session.refresh(cart)
    assert quiet.abandonment_reminded_at is not None
    assert opted_out.abandonment_reminded_at is not None  # stamped, never mailed
    assert all(
        c.abandonment_reminded_at is None for c in (fresh, ordered, empty, ancient)
    )

    # Next tick: nothing left to do.
    again = await remind_abandoned_carts(db_session, now=NOW + timedelta(hours=1))
    assert again["reminded"] == 0

    overview = await list_abandoned_carts(
        db_session, await make_admin(db_session), Pagination(skip=0, limit=50)
    )
    # quiet, fresh, ancient, opted_out (not ordered/empty)
    assert overview.count == overview.counters["open"] == 4
    assert overview.counters["reminded"] == 2
    assert overview.counters["recovered"] == 0
    assert {row["cart_id"] for row in overview.data} == {
        str(c.id) for c in (quiet, fresh, ancient, opted_out)
    }


@pytest.mark.asyncio
async def test_a_guest_checkout_account_is_not_reminded(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit 2026-11, S8 (review): ``POST /signup/guest`` creates an account
    for any address, unverified. Its cart has a ``user_id`` — it was still
    reminded, at an address nobody confirmed."""
    monkeypatch.setattr(settings, "CART_ABANDONMENT_REMINDER_DELAY_HOURS", 24)
    monkeypatch.setattr(settings, "CART_ABANDONMENT_MAX_AGE_DAYS", 14)
    product = Product(
        name="Câble", pricing_mode=PricingMode.FIXED, base_price=Decimal("1500")
    )
    db_session.add(product)
    await db_session.flush()
    guest = await _user(db_session, verified=False)
    cart = await _cart(db_session, guest, product, quiet_hours=30)
    await db_session.commit()

    stats = await remind_abandoned_carts(db_session, now=NOW)

    assert stats["reminded"] == 0 and stats["skipped_unverified"] == 1
    await db_session.refresh(cart)
    assert cart.abandonment_reminded_at is not None  # stamped, never mailed


@pytest.mark.asyncio
async def test_a_line_gone_on_quote_is_shown_on_quote_not_at_zero(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line whose article went on quote is kept by the cart at 0: the
    reminder says « Sur devis », and a cart holding only such lines (nothing
    left to order online) is not reminded."""
    from app.features.notification.email_renderer import render_email

    monkeypatch.setattr(settings, "CART_ABANDONMENT_REMINDER_DELAY_HOURS", 24)
    monkeypatch.setattr(settings, "CART_ABANDONMENT_MAX_AGE_DAYS", 14)
    cable = Product(
        name="Câble", pricing_mode=PricingMode.FIXED, base_price=Decimal("1500")
    )
    rack = Product(
        name="Baie",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("450000"),
        sale_mode=SaleMode.QUOTE,
    )
    db_session.add_all([cable, rack])
    await db_session.flush()
    mixed = await _cart(db_session, await _user(db_session), cable, quiet_hours=30)
    db_session.add(
        CartItem(
            cart_id=mixed.id, product_id=rack.id, quantity=2, unit_price=Decimal(0)
        )
    )
    only_quote = Cart(
        user_id=(await _user(db_session)).id,
        currency="XPF",
        total_amount=Decimal("0"),
        created_at=NOW - timedelta(hours=30),
        last_activity_at=NOW - timedelta(hours=30),
    )
    db_session.add(only_quote)
    await db_session.flush()
    db_session.add(
        CartItem(
            cart_id=only_quote.id, product_id=rack.id, quantity=1, unit_price=Decimal(0)
        )
    )
    mixed_id = mixed.id
    await db_session.commit()

    stats = await remind_abandoned_carts(db_session, now=NOW)
    assert stats["reminded"] == 1 and stats["skipped_on_quote"] == 1

    [event] = (
        await db_session.exec(
            select(OutboxEvent).where(col(OutboxEvent.type) == EVENT_CART_ABANDONED)
        )
    ).all()
    assert event.payload["cart_id"] == str(mixed_id)
    flags = {line["name"]: line["on_quote"] for line in event.payload["items"]}
    assert flags == {"Câble": False, "Baie": True}

    for lang, label in (("fr", "Sur devis"), ("en", "On quote")):
        email = render_email(
            "cart_abandoned",
            lang=lang,
            full_name="Client",
            items=event.payload["items"],
            total_amount="1500.00",
            currency="XPF",
            cart_url="https://shop.test/panier",
            preferences_url="https://shop.test/mon-compte",
            shop_name="Boutique",
        )
        assert f"Baie × 2 — {label}" in email.text
        assert "— 0.00 XPF" not in email.text
        assert label in email.html
