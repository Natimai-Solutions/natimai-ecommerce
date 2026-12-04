"""Integration (real DB): a route bills its freight by volume or by weight.

December 2026: the sea route was entered at 180/kg and billed by volume at
1 000 kg per m³ (the sea convention, 1 m³ = 1 tonne): 180 000 per m³, more
than the plane for a bulky article. A sea tariff is quoted per m³ (the price
per kg is then that ÷ 1 000), or per actual kg (the volume ignored): the
route now says which, and a basis or factor the freight would misread is
refused when it is saved.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.place.models import Place
from app.features.product.models.product import Product
from app.features.product.services.pricing import calculate_sale_price
from app.features.shipping.crud.route import crud_shipping_route as crud_route
from app.features.shipping.models.route import (
    ShippingRouteCreate,
    ShippingRouteUpdate,
)


async def _places(session: AsyncSession) -> tuple[Any, Any]:
    hub = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(
        name="Papeete", type="warehouse", is_warehouse=True, customs_clearance=True
    )
    session.add_all([hub, papeete])
    await session.flush()
    ids = (hub.id, papeete.id)
    await session.commit()
    return ids


def _sea(
    hub: Any, papeete: Any, metadata: dict[str, Any] | None
) -> ShippingRouteCreate:
    return ShippingRouteCreate(
        name="Bateau",
        from_place_id=hub,
        to_place_id=papeete,
        mode="sea",
        service_level="economique",
        is_default_import=True,
        # 45 000 per m³ (or per tonne) ÷ 1 000 kg per m³.
        price_per_kg=Decimal("45"),
        route_metadata=metadata,
    )


async def _bulky(session: AsyncSession) -> Any:
    """5 kg in a 50 × 40 × 30 cm box (0.06 m³), sold at cost plus freight."""
    product = Product(
        name="Écran",
        base_price=Decimal("10000"),
        cost_amount=Decimal("10000"),
        cost_currency="XPF",
        weight=5.0,
        dimensions_length=50,
        dimensions_width=40,
        dimensions_height=30,
        customs_rate_pct=Decimal("0"),
        margin_rate_pct=Decimal("0"),
    )
    session.add(product)
    product_id = product.id
    await session.commit()
    return product_id


@pytest.mark.asyncio
async def test_the_route_says_whether_volume_counts(db_session: AsyncSession) -> None:
    hub, papeete = await _places(db_session)
    route = await crud_route.create(
        db_session,
        data=_sea(hub, papeete, {"billing_basis": "volumetric_max"}),
        user=None,
    )
    route_id = route.id
    product_id = await _bulky(db_session)

    async def price() -> Decimal:
        db_session.info.clear()  # the request's copy of the import routes
        product = await db_session.get(Product, product_id)
        assert product is not None
        return await calculate_sale_price(db_session, product)

    # By volume: 0.06 m³ × 1 000 kg = 60 kg billed, 2 700 of freight.
    assert await price() == Decimal("12700")

    # A forwarder counting 333 kg per m³: 20 kg billed.
    await crud_route.update(
        db_session,
        id=route_id,
        data=ShippingRouteUpdate(
            route_metadata={
                "billing_basis": "volumetric_max",
                "dim_factor_kg_per_m3": "333.33",
            }
        ),
        user=None,
    )
    assert await price() == Decimal("10000") + Decimal("45") * Decimal("20.00")

    # By actual weight: the 5 kg only.
    await crud_route.update(
        db_session,
        id=route_id,
        data=ShippingRouteUpdate(route_metadata={"billing_basis": "actual_weight"}),
        user=None,
    )
    assert await price() == Decimal("10225")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("metadata", "code"),
    [
        ({"billing_basis": "per_m3"}, "shipping_route.billing_basis_invalid"),
        ({"dim_factor_kg_per_m3": "0"}, "shipping_route.dim_factor_invalid"),
        ({"dim_factor_kg_per_m3": "-5"}, "shipping_route.dim_factor_invalid"),
        ({"dim_factor_kg_per_m3": "mille"}, "shipping_route.dim_factor_invalid"),
    ],
)
async def test_a_basis_the_freight_would_misread_is_refused(
    db_session: AsyncSession, metadata: dict[str, Any], code: str
) -> None:
    hub, papeete = await _places(db_session)
    with pytest.raises(AppError) as refused:
        await crud_route.create(
            db_session, data=_sea(hub, papeete, metadata), user=None
        )
    assert refused.value.code == code
    await db_session.rollback()

    route = await crud_route.create(
        db_session, data=_sea(hub, papeete, None), user=None
    )
    route_id = route.id
    with pytest.raises(AppError) as refused_update:
        await crud_route.update(
            db_session,
            id=route_id,
            data=ShippingRouteUpdate(route_metadata=metadata),
            user=None,
        )
    assert refused_update.value.code == code


@pytest.mark.asyncio
async def test_a_factor_by_actual_weight_is_not_read(db_session: AsyncSession) -> None:
    """Billed on the actual weight, a stale factor never blocks a save."""
    hub, papeete = await _places(db_session)
    route = await crud_route.create(
        db_session,
        data=_sea(
            hub,
            papeete,
            {"billing_basis": "actual_weight", "dim_factor_kg_per_m3": "0"},
        ),
        user=None,
    )
    assert route.route_metadata == {
        "billing_basis": "actual_weight",
        "dim_factor_kg_per_m3": "0",
    }
