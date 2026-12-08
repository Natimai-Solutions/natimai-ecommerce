"""Integration tests (real DB): rounding of computed prices — the settings,
both price paths agreeing, the catalogue re-priced on a change, the admin
margin preview showing the raw figure, and fixed prices left alone.

The suite runs with the step's default at "0" (``conftest.py``): the first
test stores the steps it needs; the second opts out to check the default the
shop ships with (step 100, up)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

import app.tasks.pricing_tasks as pricing_tasks
from app.api.routes.admin_product import MarginPreviewRequest, preview_margin
from app.api.routes.system_settings import admin_upsert_setting
from app.core.errors import AppError
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.pricing import (
    PricingContext,
    calculate_sale_price,
)
from app.features.product.services.pricing_parameters import (
    ROUNDING_MODE_KEY,
    ROUNDING_STEP_KEY,
    load_pricing_parameters,
    round_price,
)
from app.features.system.models.system_setting import SystemSettingUpdate
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices


@pytest.mark.asyncio
async def test_rounding_setting_drives_prices_preview_and_refresh(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        is_superuser=True,
        hashed_password="x",
    )
    computed = Product(
        name="Prix calculé",
        pricing_mode=PricingMode.DOMESTIC,
        cost_amount=Decimal("125963"),
        cost_currency="XPF",
        margin_rate_pct=Decimal("30"),
        is_enriched=True,
    )
    fixed = Product(
        name="Prix fixe",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("163754"),
        cost_amount=Decimal("100000"),
        cost_currency="XPF",
        is_enriched=True,
    )
    db_session.add_all([admin, computed, fixed])
    await db_session.flush()
    admin_view = cast(User, SimpleNamespace(id=admin.id))
    computed_id, fixed_id = computed.id, fixed.id
    await db_session.commit()

    scheduled: list[Any] = []

    async def _schedule(**kwargs: Any) -> str | None:
        scheduled.append(kwargs)
        return "job"

    monkeypatch.setattr(pricing_tasks, "schedule_price_refresh", _schedule)

    # Step 0: off, nothing changes.
    await admin_upsert_setting(
        ROUNDING_STEP_KEY, SystemSettingUpdate(value="0"), db_session, admin_view
    )
    parameters = await load_pricing_parameters(db_session)
    assert parameters.rounding_step == 0 and parameters.rounding_mode == "up"
    computed = cast(Product, await db_session.get(Product, computed_id))
    raw = await calculate_sale_price(db_session, computed)
    assert raw > 1000 and raw % 100 != 0

    # A step outside the offered choices is refused.
    with pytest.raises(AppError) as refused:
        await admin_upsert_setting(
            ROUNDING_STEP_KEY, SystemSettingUpdate(value="7"), db_session, admin_view
        )
    assert refused.value.code == "system_setting.invalid_value"

    scheduled.clear()
    saved = await admin_upsert_setting(
        ROUNDING_STEP_KEY, SystemSettingUpdate(value="100"), db_session, admin_view
    )
    assert saved.value == "100"
    assert scheduled == [{"reason": f"system_setting:{ROUNDING_STEP_KEY}"}]

    # Both price paths round identically, up by default.
    computed = cast(Product, await db_session.get(Product, computed_id))
    rounded = await calculate_sale_price(db_session, computed)
    assert rounded == round_price(raw, Decimal("100"), "up")
    assert rounded % 100 == 0 and rounded > raw
    context = await PricingContext.load(db_session)
    assert context.rounding_step == Decimal("100")
    assert context.price(computed) == rounded
    assert context.price(computed, rounded=False) == raw

    # A fixed price typed by the admin is never rounded.
    fixed = cast(Product, await db_session.get(Product, fixed_id))
    assert await calculate_sale_price(db_session, fixed) == Decimal("163754")
    assert context.price(fixed) == Decimal("163754")

    # The refresh task (what the queued job runs) materialises the new price.
    await refresh_sale_prices(db_session, product_ids=[computed_id, fixed_id])
    computed = cast(Product, await db_session.get(Product, computed_id))
    fixed = cast(Product, await db_session.get(Product, fixed_id))
    assert computed.sale_price_cached == rounded
    assert fixed.sale_price_cached == Decimal("163754")

    # The admin preview shows the raw computed figure next to the rounded one.
    preview = await preview_margin(
        MarginPreviewRequest(product_id=computed_id),
        cast(Any, db_session),
        cast(Any, admin),
    )
    assert preview.price_incl_tax == rounded
    assert preview.price_before_rounding == raw
    fixed_preview = await preview_margin(
        MarginPreviewRequest(product_id=fixed_id),
        cast(Any, db_session),
        cast(Any, admin),
    )
    assert fixed_preview.price_before_rounding is None

    # Nearest: the closest multiple.
    await admin_upsert_setting(
        ROUNDING_MODE_KEY,
        SystemSettingUpdate(value="nearest"),
        db_session,
        admin_view,
    )
    computed = cast(Product, await db_session.get(Product, computed_id))
    assert await calculate_sale_price(db_session, computed) == round_price(
        raw, Decimal("100"), "nearest"
    )


@pytest.mark.shipped_price_rounding
@pytest.mark.asyncio
async def test_a_fresh_shop_rounds_up_to_100(db_session: AsyncSession) -> None:
    """No row stored: the shipped default (step 100, up) prices the catalogue."""
    computed = Product(
        name="Prix calculé",
        pricing_mode=PricingMode.DOMESTIC,
        cost_amount=Decimal("125963"),
        cost_currency="XPF",
        margin_rate_pct=Decimal("30"),
        is_enriched=True,
    )
    db_session.add(computed)
    await db_session.flush()
    computed_id = computed.id
    await db_session.commit()
    computed = cast(Product, await db_session.get(Product, computed_id))

    parameters = await load_pricing_parameters(db_session)
    assert parameters.rounding_step == Decimal("100")
    assert parameters.rounding_mode == "up"

    context = await PricingContext.load(db_session)
    raw = context.price(computed, rounded=False)
    assert raw > 10_000 and raw % 100 != 0
    rounded = await calculate_sale_price(db_session, computed)
    assert rounded == round_price(raw, Decimal("100"), "up")
    assert rounded % 100 == 0 and raw < rounded < raw + 100
    assert context.price(computed) == rounded

    await refresh_sale_prices(db_session, product_ids=[computed_id])
    computed = cast(Product, await db_session.get(Product, computed_id))
    assert computed.sale_price_cached == rounded
