"""Unit tests for the rounding of computed prices (``pricing_rounding_step`` /
``pricing_rounding_mode``): the rounding function, its guard for cheap items,
and both price paths (``calculate_sale_price`` and ``PricingContext.price``).
Fixed prices typed by the admin are never rounded. Mock sessions, no DB.

The suite runs with the step's default at "0" (``conftest.py``): each test
here sets the step it needs, or opts out with ``shipped_price_rounding`` to
check the default the shop ships with.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

import app.features.product.services.pricing as pricing_module
from app.core import runtime_settings
from app.features.product.models.product import PricingMode
from app.features.product.services.pricing_parameters import (
    ROUNDING_MODE_KEY,
    ROUNDING_STEP_KEY,
    PricingParameters,
    effective_rounding_step,
    finalize_computed_price,
    load_pricing_parameters,
    round_price,
)
from app.tests.test_pricing_context import _context
from app.tests.test_pricing_context import _product as _context_product
from app.tests.test_product_pricing_modes import _group, _product, _route, _session


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("price", "step", "mode", "expected"),
    [
        # The owner's example: QNAP TS-632X at 163 754 F.
        ("163754", "100", "up", "163800"),
        ("163754", "1000", "up", "164000"),
        ("163754", "100", "nearest", "163800"),
        ("163749", "100", "nearest", "163700"),
        ("163750", "100", "nearest", "163800"),
        ("163701", "100", "up", "163800"),
        # Exact multiples are left alone.
        ("163800", "100", "up", "163800"),
        ("163800", "100", "nearest", "163800"),
        ("150000", "1000", "up", "150000"),
        # Off.
        ("163754", "0", "up", "163754"),
        ("163754", "0", "nearest", "163754"),
        # Nothing to round.
        ("0", "100", "up", "0"),
    ],
)
def test_round_price(price: str, step: str, mode: str, expected: str) -> None:
    assert round_price(Decimal(price), Decimal(step), mode) == Decimal(expected)


def test_up_never_goes_below_and_nearest_moves_half_a_step_at_most() -> None:
    for raw in range(100_000, 101_000, 7):
        price = Decimal(raw)
        up = round_price(price, Decimal("100"), "up")
        nearest = round_price(price, Decimal("100"), "nearest")
        assert up >= price and up - price < 100 and up % 100 == 0
        assert abs(nearest - price) <= 50 and nearest % 100 == 0


@pytest.mark.parametrize(
    ("price", "step", "used"),
    [
        ("163754", "100", "100"),
        ("163754", "1000", "1000"),
        # 1 % of 4 990 is 49.90: step 100 falls back to 10.
        ("4990", "100", "10"),
        ("4995", "100", "10"),
        # 1 % of 150 is 1.50: no step fits, no rounding.
        ("150", "1000", "0"),
        # 1 % of 60 000 is 600: step 1000 falls back to 500.
        ("60000", "1000", "500"),
        ("60000", "0", "0"),
    ],
)
def test_the_step_is_capped_for_cheap_items(price: str, step: str, used: str) -> None:
    assert effective_rounding_step(Decimal(price), Decimal(step)) == Decimal(used)


def test_cheap_items_are_rounded_with_a_smaller_step_or_not_at_all() -> None:
    assert round_price(Decimal("4995"), Decimal("100"), "up") == Decimal("5000")
    assert round_price(Decimal("4990"), Decimal("100"), "up") == Decimal("4990")
    assert round_price(Decimal("150"), Decimal("1000"), "up") == Decimal("150")


def test_rounding_comes_after_the_commission() -> None:
    # 100 000 grossed up for 2 % → 102 041, then up to 102 100.
    assert finalize_computed_price(
        Decimal("100000"),
        commission_pct=Decimal("2"),
        rounding_step=Decimal("100"),
        rounding_mode="up",
    ) == Decimal("102100")
    assert finalize_computed_price(
        Decimal("100000"),
        commission_pct=Decimal("2"),
        rounding_step=Decimal("100"),
        rounding_mode="up",
        rounded=False,
    ) == Decimal("102041")


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------


@pytest.mark.shipped_price_rounding
@pytest.mark.anyio
async def test_rounding_is_on_by_default_up_to_100() -> None:
    assert runtime_settings.require_spec(ROUNDING_STEP_KEY).default == "100"
    assert runtime_settings.require_spec(ROUNDING_MODE_KEY).default == "up"
    # No stored row (unit tests read none): the shipped default applies.
    parameters = await load_pricing_parameters(cast(AsyncSession, None))
    assert parameters.rounding_step == Decimal("100")
    assert parameters.rounding_mode == "up"
    assert finalize_computed_price(
        Decimal("163754"),
        commission_pct=parameters.payment_commission_pct,
        rounding_step=parameters.rounding_step,
        rounding_mode=parameters.rounding_mode,
    ) == Decimal("163800")
    # And through the price formula: 150 805 F computed → 150 900 F.
    product = _product(pricing_mode=PricingMode.DOMESTIC, cost_amount="100003")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("150900")


@pytest.mark.anyio
async def test_the_suite_runs_with_rounding_off() -> None:
    """The conftest fixture the formula tests rely on (exact amounts)."""
    parameters = await load_pricing_parameters(cast(AsyncSession, None))
    assert parameters.rounding_step == 0
    product = _product(pricing_mode=PricingMode.DOMESTIC, cost_amount="100003")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("150805")


# ---------------------------------------------------------------------------
# PricingContext.price
# ---------------------------------------------------------------------------


def test_context_rounds_computed_prices_only() -> None:
    context = dataclasses.replace(
        _context(group_margin="20"), rounding_step=Decimal("100")
    )
    # 1 234 × 1.20 × 1.16 = 1 717.73 → 1 718 F; 1 % is 17.18 → step 10.
    domestic = _context_product(cost_amount=Decimal("1234"))
    assert context.price(domestic, rounded=False) == Decimal("1718")
    assert context.price(domestic) == Decimal("1720")

    big = _context_product(cost_amount=Decimal("117636"))
    # 117 636 × 1.392 = 163 749.31 → 163 749 → 163 800 (up).
    assert context.price(big, rounded=False) == Decimal("163749")
    assert context.price(big) == Decimal("163800")
    nearest = dataclasses.replace(context, rounding_mode="nearest")
    assert nearest.price(big) == Decimal("163700")

    fixed = _context_product(
        pricing_mode=PricingMode.FIXED, base_price=Decimal("163754"), cost_amount=1
    )
    assert context.price(fixed) == Decimal("163754")


# ---------------------------------------------------------------------------
# calculate_sale_price / calculate_price_by_mode
# ---------------------------------------------------------------------------


def _with_rounding(
    monkeypatch: pytest.MonkeyPatch, step: str, mode: str = "up"
) -> None:
    async def _load(_session: Any) -> PricingParameters:
        return PricingParameters(rounding_step=Decimal(step), rounding_mode=mode)

    monkeypatch.setattr(pricing_module, "load_pricing_parameters", _load)


@pytest.mark.anyio
async def test_calculate_sale_price_rounds_computed_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 100 003 × 1.30 × 1.16 = 150 804.52 → 150 805 F.
    product = _product(pricing_mode=PricingMode.DOMESTIC, cost_amount="100003")
    _with_rounding(monkeypatch, "0")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("150805")
    _with_rounding(monkeypatch, "100")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("150900")
    _with_rounding(monkeypatch, "100", "nearest")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("150800")


@pytest.mark.anyio
async def test_calculate_sale_price_leaves_fixed_prices_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_rounding(monkeypatch, "1000")
    product = _product(pricing_mode=PricingMode.FIXED, base_price="163754")
    assert await pricing_module.calculate_sale_price(
        _session(), product, group=_group()
    ) == Decimal("163754")


@pytest.mark.anyio
async def test_shipping_mode_prices_are_rounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    product = _product(cost_amount="100003")
    _with_rounding(monkeypatch, "0")
    [raw] = await pricing_module.calculate_price_by_mode(
        _session(), product, [_route()], group=_group()
    )
    assert raw.sale_price % 100 != 0
    _with_rounding(monkeypatch, "100")
    [rounded] = await pricing_module.calculate_price_by_mode(
        _session(), product, [_route()], group=_group()
    )
    assert rounded.sale_price == round_price(raw.sale_price, Decimal("100"), "up")
    assert rounded.sale_price % 100 == 0 and rounded.sale_price > raw.sale_price
