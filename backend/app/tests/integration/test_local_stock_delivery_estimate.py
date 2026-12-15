"""Integration tests: the delivery estimate when local stock covers the order.

Goods already in the main warehouse (the ``Inventory`` row with no place)
travel on no import route and wait for no supplier: their estimate is the
last leg only. An article ordered from the supplier — wholly, or the part
local stock does not cover — waits for the supplier's lead time, then the
import transit of its line's mode, then the last leg; a ``domestic`` article
crosses no border and has no import transit. The order takes its slowest
line (``lead_times``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.cart import estimate_product_shipping
from app.features.integrations.models.supplier import Supplier
from app.features.inventory.models import Inventory
from app.features.order.services.checkout_shipping import price_last_legs
from app.features.place.models import Place
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.lead_times import (
    EstimateLine,
    delivery_days,
    order_upstream_days,
    upstream_days,
    with_last_leg,
)
from app.features.shipping.models.route import ShippingRoute

LEAD = 5  # days at the supplier
RAPIDE = 3  # import transit, default mode
ECO = 30  # import transit, the slow mode
HOME = 2  # last leg


def test_upstream_days_rule() -> None:
    assert (
        upstream_days(from_local_stock=True, supplier_lead_days=5, import_eta_days=3)
        == 0
    )
    assert (
        upstream_days(from_local_stock=True, supplier_lead_days=5, import_eta_days=None)
        == 0
    )
    assert (
        upstream_days(from_local_stock=False, supplier_lead_days=5, import_eta_days=3)
        == 8
    )
    assert (
        upstream_days(
            from_local_stock=False, supplier_lead_days=5, import_eta_days=None
        )
        is None
    )
    assert with_last_leg(0, 2) == 2
    assert with_last_leg(8, 2) == 10
    assert with_last_leg(None, 2) is None
    assert with_last_leg(8, None) is None


def _product(name: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "description": "test article",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal("10000"),
        "supplier_sku": f"sku-{uuid.uuid4().hex[:8]}",
        "supplier_quantity": Decimal("50"),
        "is_enriched": True,
        "weight": Decimal("1"),
    }
    return Product(name=name, **{**values, **fields})


async def _seed(session: AsyncSession) -> dict[str, Product]:
    """Two import modes, one home delivery, a supplier, four articles:
    ``local`` (4 in local stock), ``supplier`` (none), ``domestic`` (none,
    priced ``domestic``), ``service``."""
    code = f"sup-{uuid.uuid4().hex[:6]}"
    session.add(Supplier(code=code, name="Wholesaler", lead_time_days=LEAD))
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    customer = Place(name="Customer zone", type="address")
    session.add_all([origin, papeete, customer])
    await session.flush()
    session.add_all(
        [
            ShippingRoute(
                from_place_id=origin.id,
                to_place_id=papeete.id,
                name="Import rapide",
                mode="air",
                service_level="rapide",
                customer_label="Rapide",
                is_default_import=True,
                priority=1,
                price_per_kg=Decimal("0"),
                eta_days=RAPIDE,
            ),
            ShippingRoute(
                from_place_id=origin.id,
                to_place_id=papeete.id,
                name="Import économique",
                mode="sea",
                service_level="economique",
                customer_label="Économique",
                priority=2,
                price_per_kg=Decimal("0"),
                eta_days=ECO,
            ),
            ShippingRoute(
                from_place_id=papeete.id,
                to_place_id=customer.id,
                name="Livraison domicile",
                mode="road",
                is_to_customer=True,
                last_leg_delivery_type="home_delivery",
                price_per_kg=Decimal("0"),
                eta_days=HOME,
            ),
        ]
    )
    local = _product("Router", supplier_name=code)
    supplier = _product("Access point", supplier_name=code)
    domestic = _product("Cable", supplier_name=code, pricing_mode=PricingMode.DOMESTIC)
    service = _product("Installation", supplier_name=None, is_service=True)
    session.add_all([local, supplier, domestic, service])
    await session.flush()
    session.add(
        Inventory(
            product_id=local.id, quantity=Decimal("4"), compute_from_movements=False
        )
    )
    await session.commit()
    products = {
        "local": local,
        "supplier": supplier,
        "domestic": domestic,
        "service": service,
    }
    for product in products.values():
        await session.refresh(product)
    return products


async def _options_eta(
    session: AsyncSession, lines: list[EstimateLine]
) -> dict[str, int | None]:
    response = await price_last_legs(
        session,
        products=[line.product for line in lines],
        declared_value=Decimal("0"),
        total_weight_kg=Decimal("1"),
        currency="XPF",
        destination_chain=[],
        estimate_lines=lines,
    )
    return {option.delivery_type: option.order_eta_days for option in response.options}


@pytest.mark.asyncio
async def test_local_stock_covers_the_order_last_leg_only(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    lines = [EstimateLine(products["local"], 4, "economique")]
    # Whatever the import mode: the goods are already here.
    assert await order_upstream_days(db_session, lines) == 0
    assert await _options_eta(db_session, lines) == {"home_delivery": HOME}


@pytest.mark.asyncio
async def test_supplier_line_adds_lead_and_its_mode_transit(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    rapide = [EstimateLine(products["supplier"], 1, "rapide")]
    eco = [EstimateLine(products["supplier"], 1, "economique")]
    default = [EstimateLine(products["supplier"], 1, None)]
    assert await _options_eta(db_session, rapide) == {
        "home_delivery": LEAD + RAPIDE + HOME
    }
    assert await _options_eta(db_session, eco) == {"home_delivery": LEAD + ECO + HOME}
    assert await _options_eta(db_session, default) == {
        "home_delivery": LEAD + RAPIDE + HOME
    }


@pytest.mark.asyncio
async def test_partial_split_waits_for_the_supplier_part(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    lines = [EstimateLine(products["local"], 5, "rapide")]  # 4 local + 1 supplier
    assert await order_upstream_days(db_session, lines) == LEAD + RAPIDE


@pytest.mark.asyncio
async def test_lines_of_one_product_share_its_local_stock(
    db_session: AsyncSession,
) -> None:
    """Reserved line after line, local first: 3 + 3 for 4 in stock leaves
    the second line short."""
    products = await _seed(db_session)
    first = EstimateLine(products["local"], 3, "rapide")
    second = EstimateLine(products["local"], 3, "economique")
    assert await order_upstream_days(db_session, [first]) == 0
    assert await order_upstream_days(db_session, [first, second]) == LEAD + ECO


@pytest.mark.asyncio
async def test_the_slowest_line_decides(db_session: AsyncSession) -> None:
    products = await _seed(db_session)
    lines = [
        EstimateLine(products["local"], 1, "rapide"),
        EstimateLine(products["supplier"], 1, "rapide"),
        EstimateLine(products["service"], 1, None),
    ]
    assert await _options_eta(db_session, lines) == {
        "home_delivery": LEAD + RAPIDE + HOME
    }


@pytest.mark.asyncio
async def test_services_only_have_no_estimate(db_session: AsyncSession) -> None:
    products = await _seed(db_session)
    lines = [EstimateLine(products["service"], 1, None)]
    assert await order_upstream_days(db_session, lines) is None
    assert await _options_eta(db_session, lines) == {"home_delivery": None}


@pytest.mark.asyncio
async def test_configuration_delay_counts_local_stock(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    local, supplier = products["local"], products["supplier"]
    days = await delivery_days(db_session, [local, supplier], {local.id: 2})
    assert days == {local.id: 0, supplier.id: LEAD + RAPIDE}
    days = await delivery_days(db_session, [local], {local.id: 6})
    assert days == {local.id: LEAD + RAPIDE}  # partial: the supplier part
    assert await delivery_days(db_session, [products["service"]]) is None


@pytest.mark.asyncio
async def test_product_estimate_endpoint_carries_the_order_estimate(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    local_id, supplier_id = products["local"].id, products["supplier"].id
    covered = await estimate_product_shipping(db_session, local_id, None, 2, None)
    assert [o.order_eta_days for o in covered.options] == [HOME]
    short = await estimate_product_shipping(db_session, local_id, None, 9, None)
    assert [o.order_eta_days for o in short.options] == [LEAD + RAPIDE + HOME]
    ordered = await estimate_product_shipping(db_session, supplier_id, None, 1, None)
    assert [o.order_eta_days for o in ordered.options] == [LEAD + RAPIDE + HOME]
    # The last leg's own delay is unchanged.
    assert [o.eta_days for o in ordered.options] == [HOME]


@pytest.mark.asyncio
async def test_product_estimate_counts_the_mode_picked_on_the_page(
    db_session: AsyncSession,
) -> None:
    products = await _seed(db_session)
    local_id, supplier_id = products["local"].id, products["supplier"].id
    eco = await estimate_product_shipping(
        db_session, supplier_id, None, 1, "economique"
    )
    assert [o.order_eta_days for o in eco.options] == [LEAD + ECO + HOME]
    # An unknown mode falls back on the default route, as a cart line does.
    unknown = await estimate_product_shipping(
        db_session, supplier_id, None, 1, "withdrawn"
    )
    assert [o.order_eta_days for o in unknown.options] == [LEAD + RAPIDE + HOME]
    # Covered by local stock: the mode does not matter.
    covered = await estimate_product_shipping(
        db_session, local_id, None, 1, "economique"
    )
    assert [o.order_eta_days for o in covered.options] == [HOME]


@pytest.mark.asyncio
async def test_domestic_article_has_no_import_transit(
    db_session: AsyncSession,
) -> None:
    """A ``domestic`` article out of local stock waits for its supplier only,
    then the last leg — whatever mode the line carries."""
    products = await _seed(db_session)
    domestic = products["domestic"]
    for level in (None, "economique"):
        lines = [EstimateLine(domestic, 1, level)]
        assert await order_upstream_days(db_session, lines) == LEAD
        assert await _options_eta(db_session, lines) == {"home_delivery": LEAD + HOME}
    assert await delivery_days(db_session, [domestic]) == {domestic.id: LEAD}
    page = await estimate_product_shipping(
        db_session, domestic.id, None, 1, "economique"
    )
    assert [o.order_eta_days for o in page.options] == [LEAD + HOME]
    # In a mixed order the imported line still decides.
    mixed = [
        EstimateLine(domestic, 1, None),
        EstimateLine(products["supplier"], 1, "economique"),
    ]
    assert await order_upstream_days(db_session, mixed) == LEAD + ECO
