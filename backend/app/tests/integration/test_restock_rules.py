"""Integration tests (real DB): restock rules of the warehouse stock — which
products need restocking (own threshold, shop default, scope), the suggested
quantity (a target not above the threshold ignored), the 90-day sales (sold orders only), the daily digest (once per
crossing, re-armed after a restock or a released reservation, nothing when nothing is new, recipients)
and who may read the list."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import get_current_logistics_admin
from app.api.routes import admin_inventory
from app.core import runtime_settings
from app.core.errors import AppError
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import (
    InventoryStockMovement,
    MovementStatus,
    MovementType,
    ReferenceType,
)
from app.features.inventory.services import restock
from app.features.inventory.services.stock_release import release_order_stock
from app.features.notification import mailer
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.product.models.product import (
    AvailabilityMode,
    Product,
    ProductPublic,
)
from app.features.system.models.system_setting import SystemSetting
from app.features.user.models.user import User

NOW = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def _fresh_settings() -> AsyncGenerator[None, None]:
    runtime_settings.invalidate_cache()
    yield
    runtime_settings.invalidate_cache()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    outbox: list[dict[str, Any]] = []

    async def queue_email(_session: Any, **kwargs: Any) -> uuid.UUID:
        outbox.append(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(mailer, "queue_email", queue_email)
    return outbox


async def _default(session: AsyncSession, value: int) -> None:
    session.add(SystemSetting(key="restock_default_threshold", value=str(value)))
    await session.commit()
    runtime_settings.invalidate_cache()


async def _product(
    session: AsyncSession,
    name: str,
    *,
    local: str | None = None,
    **fields: Any,
) -> uuid.UUID:
    product = Product(name=name, **fields)
    session.add(product)
    await session.flush()
    product_id = product.id
    if local is not None:
        session.add(Inventory(product_id=product_id, quantity=Decimal(local)))
    await session.commit()
    return product_id


async def _set_local(session: AsyncSession, product_id: uuid.UUID, qty: str) -> None:
    row = (
        await session.exec(
            select(Inventory).where(
                Inventory.product_id == product_id,
                Inventory.place_id == None,  # noqa: E711
            )
        )
    ).one()
    row.quantity = Decimal(qty)
    session.add(row)
    await session.commit()


async def _user(
    session: AsyncSession,
    *,
    superuser: bool = False,
    role: str | None = None,
    active: bool = True,
) -> User:
    user = User(
        email=f"u+{uuid.uuid4().hex[:8]}@test.local",
        is_active=active,
        is_superuser=superuser,
        staff_role=role,
        hashed_password="x",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def _names(session: AsyncSession) -> dict[str, restock.RestockLine]:
    lines, total = await restock.list_restock(session, now=NOW)
    assert total == len(lines)
    return {line.product_name: line for line in lines}


async def test_no_default_and_no_own_threshold_means_no_rule(
    db_session: AsyncSession,
) -> None:
    await _product(db_session, "Empty shelf", local="0")
    await _product(db_session, "Own goods")
    assert await _names(db_session) == {}
    assert await restock.count_restock(db_session) == 0


async def test_own_threshold_target_and_suggested_quantity(
    db_session: AsyncSession,
) -> None:
    await _product(db_session, "Mouse", local="2", restock_threshold=3)
    await _product(
        db_session, "Keyboard", local="1", restock_threshold=2, restock_target=10
    )
    await _product(db_session, "Screen", local="4", restock_threshold=3)
    lines = await _names(db_session)

    assert set(lines) == {"Mouse", "Keyboard"}
    mouse = lines["Mouse"]
    assert (mouse.threshold, mouse.target, mouse.to_order) == (3, 6, Decimal(4))
    assert mouse.target_is_default and not mouse.threshold_is_default
    assert mouse.on_order == 0
    keyboard = lines["Keyboard"]
    assert (keyboard.target, keyboard.to_order) == (10, Decimal(9))
    assert not keyboard.target_is_default
    # At the threshold exactly: due.
    await _set_local(db_session, (await _id(db_session, "Screen")), "3")
    assert "Screen" in await _names(db_session)


async def test_target_not_above_the_threshold_falls_back_to_the_default(
    db_session: AsyncSession,
) -> None:
    # Shop default 5, own target 3: it would suggest ordering nothing.
    await _default(db_session, 5)
    await _product(db_session, "Mouse", local="4", restock_target=3)
    await _product(
        db_session, "Keyboard", local="1", restock_threshold=2, restock_target=2
    )
    lines = await _names(db_session)

    mouse = lines["Mouse"]
    assert (mouse.threshold, mouse.target, mouse.to_order) == (5, 10, Decimal(6))
    assert mouse.target_is_default
    keyboard = lines["Keyboard"]
    assert (keyboard.target, keyboard.to_order) == (4, Decimal(3))
    assert keyboard.target_is_default


async def _id(session: AsyncSession, name: str) -> uuid.UUID:
    return (await session.exec(select(Product.id).where(Product.name == name))).one()


async def test_shop_default_scope_and_overrides(db_session: AsyncSession) -> None:
    await _default(db_session, 5)
    await _product(db_session, "Stocked", local="4")
    await _product(db_session, "Warehouse only, never stocked")
    await _product(db_session, "Above", local="6")
    # A product's own threshold wins over the default, its 0 switches it off.
    await _product(db_session, "Own lower", local="4", restock_threshold=2)
    await _product(db_session, "Switched off", local="0", restock_threshold=0)
    # Only ever bought from a supplier: the default does not apply…
    await _product(db_session, "Dropship", supplier_name="acme")
    # …unless the warehouse holds it, or the product has its own rule.
    await _product(db_session, "Hybrid", supplier_name="acme", local="1")
    await _product(
        db_session, "Dropship own", supplier_name="acme", restock_threshold=1
    )
    await _product(
        db_session, "On demand", availability_mode=AvailabilityMode.ON_DEMAND
    )
    await _product(db_session, "Service", local="0", is_service=True)
    await _product(db_session, "Gift card", gift_card_amount=Decimal("50"))
    await _product(db_session, "Draft", local="0", is_draft=True)
    await _product(db_session, "Inactive", local="0", is_active=False)
    parent = await _product(
        db_session, "T-shirt", has_variants=True, variants_optional=False
    )
    await _product(db_session, "T-shirt M", local="1", parent_product_id=parent)
    await _product(
        db_session, "Pack", local="1", has_variants=True, variants_optional=True
    )

    lines = await _names(db_session)
    assert set(lines) == {
        "Stocked",
        "Warehouse only, never stocked",
        "Hybrid",
        "Dropship own",
        "T-shirt M",
        "Pack",
    }
    assert lines["Stocked"].threshold_is_default
    assert (lines["Stocked"].threshold, lines["Stocked"].to_order) == (5, Decimal(6))
    assert lines["Warehouse only, never stocked"].local_quantity == 0
    assert await restock.count_restock(db_session) == 6

    # Search narrows the list (name or supplier).
    found, total = await restock.list_restock(db_session, search="acme")
    assert total == 2 and {line.product_name for line in found} == {
        "Hybrid",
        "Dropship own",
    }


async def test_sales_count_only_sold_orders_of_the_window(
    db_session: AsyncSession,
) -> None:
    product_id = await _product(db_session, "Mouse", local="0", restock_threshold=1)
    buyer = await _user(db_session)
    statuses = {
        name: OrderStatus(name=name)
        for name in (
            "Paid",
            "DepositPaid",
            "Delivered",
            "PartiallyRefunded",
            "Pending",
            "AwaitingPayment",
            "PaymentFailed",
            "PaymentReview",
            "PartiallyPaid",
            "Cancelled",
            "Refunded",
        )
    }
    db_session.add_all(statuses.values())
    await db_session.flush()

    def order(status: str, qty: int, *, days_ago: int = 1, active: bool = True) -> None:
        o = Order(
            user_id=buyer.id,
            order_status_id=statuses[status].id,
            total_amount=Decimal("10"),
            created_at=NOW - timedelta(days=days_ago),
            is_active=active,
        )
        db_session.add(o)
        db_session.add(
            OrderLine(
                order_id=o.id,
                product_id=product_id,
                quantity=qty,
                unit_price=Decimal("10"),
            )
        )

    # Counted: 1 + 2 + 4 + 8 = 15.
    order("Paid", 1)
    order("DepositPaid", 2)
    order("Delivered", 4, days_ago=89)
    order("PartiallyRefunded", 8)
    # Not counted.
    for status in (
        "Pending",
        "AwaitingPayment",
        "PaymentFailed",
        "PaymentReview",
        "PartiallyPaid",
        "Cancelled",
        "Refunded",
    ):
        order(status, 100)
    order("Paid", 100, days_ago=91)
    order("Paid", 100, active=False)
    await db_session.commit()

    assert await restock.sales_by_product(db_session, [product_id], now=NOW) == {
        product_id: 15
    }
    assert (await _names(db_session))["Mouse"].sold_90d == 15


async def test_digest_once_per_crossing_and_rearm(
    db_session: AsyncSession, sent: list[dict[str, Any]]
) -> None:
    recipients = sorted(
        [
            str((await _user(db_session, superuser=True)).email),
            str((await _user(db_session, role="preparer")).email),
        ]
    )
    await _user(db_session, role="preparer", active=False)
    await _user(db_session, role="sales")
    await _user(db_session)

    # Nothing to restock: nothing is sent.
    mouse = await _product(db_session, "Mouse", local="5", restock_threshold=2)
    assert (await restock.send_restock_digest(db_session, now=NOW))["sent"] == 0
    assert sent == []

    # Mouse crosses its threshold: one e-mail per recipient, listing it.
    await _set_local(db_session, mouse, "2")
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert result == {"due": 1, "new": 1, "sent": 2, "rearmed": 0}
    assert sorted(m["recipient"] for m in sent) == recipients
    assert "Mouse" in sent[0]["text"] and "Mouse" in sent[0]["html"]
    assert sent[0]["event_type"] == "inventory.restock_digest"
    sent.clear()

    # Still below the next day: not again. The admin list still shows it.
    assert (await restock.send_restock_digest(db_session, now=NOW))["sent"] == 0
    assert sent == []
    line = (await _names(db_session))["Mouse"]
    assert line.alerted_at is not None

    # A second product crosses: only the new one is e-mailed.
    await _product(db_session, "Keyboard", local="0", restock_threshold=1)
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert (result["due"], result["new"]) == (2, 1)
    assert "Keyboard" in sent[0]["text"] and "Mouse" not in sent[0]["text"]
    sent.clear()

    # Restocked above the threshold (by the job's pass)…
    await _set_local(db_session, mouse, "6")
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert (result["rearmed"], result["sent"]) == (1, 0)
    # …then below again: e-mailed again.
    await _set_local(db_session, mouse, "1")
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert result["new"] == 1 and "Mouse" in sent[0]["text"]


async def test_inventory_adjustment_rearms_the_product(
    db_session: AsyncSession, sent: list[dict[str, Any]]
) -> None:
    admin = await _user(db_session, superuser=True)
    mouse = await _product(db_session, "Mouse", local="0", restock_threshold=2)
    await restock.send_restock_digest(db_session, now=NOW)
    assert len(sent) == 1

    await db_session.refresh(admin)
    await admin_inventory.adjust_inventory(
        admin_inventory.InventoryAdjustRequest(
            product_id=mouse, quantity=Decimal("3"), reason="Reception"
        ),
        db_session,
        admin,
    )
    product = await db_session.get(Product, mouse)
    assert product is not None and product.restock_alerted_at is None

    # Sold down to the threshold before the next digest: listed again.
    await _set_local(db_session, mouse, "2")
    sent.clear()
    assert (await restock.send_restock_digest(db_session, now=NOW))["new"] == 1
    assert len(sent) == 1


async def test_released_order_stock_rearms_the_product(
    db_session: AsyncSession, sent: list[dict[str, Any]]
) -> None:
    await _user(db_session, superuser=True)
    mouse = await _product(db_session, "Mouse", local="1", restock_threshold=2)
    keyboard = await _product(db_session, "Keyboard", local="0", restock_threshold=2)
    await restock.send_restock_digest(db_session, now=NOW)
    assert len(sent) == 1

    # An unpaid checkout had reserved 3 mice and 1 keyboard; it is released.
    order_id = uuid.uuid4()
    for product_id, qty in ((mouse, "3"), (keyboard, "1")):
        db_session.add(
            InventoryStockMovement(
                movement_type=MovementType.OUTGOING.value,
                reference_type=ReferenceType.ORDER.value,
                reference_id=order_id,
                product_id=product_id,
                from_place_id=None,
                quantity=Decimal(qty),
                reason="Local stock reserved during checkout (segment=local)",
                status=MovementStatus.PENDING.value,
            )
        )
    await db_session.commit()
    assert await release_order_stock(db_session, order_id=order_id) == 2
    await db_session.commit()

    # Mouse back to 4 (> 2): re-armed. Keyboard back to 1 (<= 2): not.
    product = await db_session.get(Product, mouse)
    assert product is not None and product.restock_alerted_at is None
    other = await db_session.get(Product, keyboard)
    assert other is not None and other.restock_alerted_at is not None

    # Sold down below the threshold before the next digest: e-mailed again.
    await _set_local(db_session, mouse, "2")
    sent.clear()
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert result["new"] == 1 and "Mouse" in sent[0]["text"]
    assert "Keyboard" not in sent[0]["text"]


async def test_no_recipient_keeps_the_products_to_tell(
    db_session: AsyncSession, sent: list[dict[str, Any]]
) -> None:
    await _product(db_session, "Mouse", local="0", restock_threshold=2)
    assert sent == []
    result = await restock.send_restock_digest(db_session, now=NOW)
    assert (result["new"], result["sent"]) == (1, 0)
    await _user(db_session, role="preparer")
    assert (await restock.send_restock_digest(db_session, now=NOW))["sent"] == 1
    assert len(sent) == 1


async def test_access_and_no_internal_figures(db_session: AsyncSession) -> None:
    customer = await _user(db_session)
    sales = await _user(db_session, role="sales")
    preparer = await _user(db_session, role="preparer")
    admin = await _user(db_session, superuser=True)
    for user in (customer, sales, preparer, admin):
        await db_session.refresh(user)
    for refused in (customer, sales):
        with pytest.raises(AppError) as error:
            await get_current_logistics_admin(refused, db_session)
        assert error.value.code == "auth.logistics.required"
    for allowed in (preparer, admin):
        assert await get_current_logistics_admin(allowed, db_session) is allowed

    await _product(
        db_session,
        "Mouse",
        local="1",
        restock_threshold=2,
        cost_amount=Decimal("12"),
    )
    await db_session.refresh(preparer)
    listed = await admin_inventory.list_restock_items(
        db_session, preparer, search=None, skip=0, limit=50
    )
    assert listed.count == 1
    item = listed.data[0].model_dump()
    assert item["to_order"] == Decimal(3) and item["sold_90d"] == 0
    assert not {"cost_amount", "margin_cached", "unit_cost_cached"} & set(item)
    counted = await admin_inventory.count_restock_items(db_session, preparer)
    assert counted.count == 1

    # The storefront never receives the rule (internal product fields).
    product = (await db_session.exec(select(Product))).one()
    public = ProductPublic.model_validate(product).model_dump()
    assert "restock_threshold" not in public and "restock_target" not in public


@pytest.mark.parametrize(
    ("lang", "subject", "heading"),
    [
        ("en", "[Restock] 2 products", "to order 4"),
        ("fr", "[Réassort] 2 articles", "à commander 4"),
    ],
)
async def test_digest_is_rendered_in_both_languages(
    lang: str, subject: str, heading: str
) -> None:
    from app.features.notification.email_renderer import render_email

    line = {
        "name": "Mouse <USB>",
        "local": "1",
        "threshold": 2,
        "target": 5,
        "to_order": "4",
        "sold_90d": 7,
    }
    email = render_email(
        "restock_digest",
        lang=lang,
        lines=[line],
        more=1,
        new_count=2,
        total=3,
        admin_url="https://admin.test/#/inventory?restock=1",
    )
    assert email.subject.startswith(subject)
    assert heading in email.text and "Mouse <USB>" in email.text
    assert "Mouse &lt;USB&gt;" in email.html
    assert "#/inventory?restock=1" in email.html
