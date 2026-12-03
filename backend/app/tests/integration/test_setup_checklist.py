"""Integration tests: the admin start-up checklist is computed from the data."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import admin_setup_checklist as checklist
from app.core.errors import AppError
from app.features.payment.models.payment_method import PaymentMethod
from app.features.place.models import Place
from app.features.product.models.product import PricingMode, Product
from app.features.system.legal_identity import REQUIRED_FOR_INVOICING
from app.features.user.models.user import User


def _settings(monkeypatch: pytest.MonkeyPatch, values: dict[str, Any]) -> None:
    async def _get(key: str, _session: object = None, **_kw: object) -> Any:
        return values.get(key)

    monkeypatch.setattr("app.core.runtime_settings.get", _get)


def _legal(monkeypatch: pytest.MonkeyPatch, identity: dict[str, str]) -> None:
    async def _load(_session: object) -> dict[str, str]:
        return identity

    monkeypatch.setattr(checklist, "load_legal_identity", _load)


def _statuses(result: checklist.SetupChecklist) -> dict[str, tuple[str, int]]:
    return {item.key: (item.status, item.count) for item in result.items}


@pytest.mark.asyncio
async def test_a_new_shop_has_everything_to_do(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(monkeypatch, {})
    _legal(monkeypatch, {})

    result = await checklist.get_setup_checklist(db_session, cast(User, None))

    statuses = _statuses(result)
    assert statuses["legal_identity"] == ("todo", len(REQUIRED_FOR_INVOICING))
    assert statuses["support_email"][0] == "todo"
    assert statuses["payment_methods"][0] == "todo"
    assert statuses["catalogue"] == ("todo", 0)
    assert statuses["insurance_rate"][0] == "check"
    assert not result.ready
    assert result.total == len(result.items)


@pytest.mark.asyncio
async def test_a_configured_shop_only_misses_its_catalogue(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(monkeypatch, {"email_support": "boutique@example.pf"})
    _legal(monkeypatch, dict.fromkeys(REQUIRED_FOR_INVOICING, "x"))
    db_session.add(PaymentMethod(name="Virement", provider_code="manual"))
    db_session.add(
        Place(
            name="Port de Papeete", type="port", code="PPT-PORT", customs_clearance=True
        )
    )
    db_session.add(
        Place(
            name="Aéroport de Faa'a",
            type="airport",
            code="PPT-AIR",
            customs_clearance=True,
            customs_declaration_fee=Decimal("3500"),
        )
    )
    await db_session.commit()

    result = await checklist.get_setup_checklist(db_session, cast(User, None))

    statuses = _statuses(result)
    assert statuses["legal_identity"] == ("done", 0)
    assert statuses["support_email"][0] == "done"
    assert statuses["payment_methods"][0] == "done"
    # One clearance place has no declaration fee: to confirm, not blocking.
    assert statuses["customs_declaration_fees"] == ("check", 1)
    assert statuses["insurance_rate"][0] == "check"
    # The empty catalogue is the only thing left.
    assert [k for k, (s, _) in statuses.items() if s == "todo"] == ["catalogue"]
    assert not result.ready


@pytest.mark.asyncio
async def test_the_catalogue_is_counted_as_the_storefront_publishes_it(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A classic shop: products entered by hand (never enriched by Icecat),
    sold at a fixed price. They are online, and neither a customs rate nor a
    weight is needed for them: the checklist must not ask for one."""
    _settings(monkeypatch, {})
    _legal(monkeypatch, {})
    db_session.add_all(
        [
            Product(
                name="Câble HDMI",
                description="",
                base_price=Decimal("2500"),
                pricing_mode=PricingMode.FIXED,
                is_supplier_managed=False,
            ),
            # A supplier line still waiting for Icecat: not online yet.
            Product(
                name="SKU-IM-1",
                description="",
                base_price=Decimal("1"),
                is_supplier_managed=True,
            ),
        ]
    )
    await db_session.commit()

    statuses = _statuses(
        await checklist.get_setup_checklist(db_session, cast(User, None))
    )

    assert statuses["catalogue"] == ("done", 1)
    assert statuses["customs_rates"] == ("done", 0)
    assert statuses["weights"] == ("done", 0)


@pytest.mark.asyncio
async def test_import_routes_and_their_fixed_cost_are_checked(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of 17/11/2026 and decision of 18/11/2026: imported articles
    with no import route carrying a service level were sold without freight;
    a fixed cost with no weight to spread it over is billed nowhere."""
    from app.features.shipping.models.route import ShippingRoute

    _settings(monkeypatch, {})
    _legal(monkeypatch, {})
    db_session.add(
        Product(
            name="Écran",
            description="",
            base_price=Decimal("10000"),
            pricing_mode=PricingMode.IMPORT,
            is_supplier_managed=False,
        )
    )
    await db_session.commit()

    async def statuses() -> dict[str, tuple[str, int]]:
        return _statuses(
            await checklist.get_setup_checklist(db_session, cast(User, None))
        )

    assert (await statuses())["import_routes"][0] == "todo"

    hub = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    db_session.add_all([hub, papeete])
    await db_session.flush()
    route = ShippingRoute(
        from_place_id=hub.id,
        to_place_id=papeete.id,
        name="Import avion",
        mode="air",
        service_level="rapide",
        price_per_kg=Decimal("700"),
        base_price=Decimal("15000"),
    )
    db_session.add(route)
    await db_session.flush()
    route_id = route.id
    await db_session.commit()
    now = await statuses()
    assert now["import_routes"][0] == "done"
    assert now["import_fixed_cost"] == ("todo", 1)

    saved = await db_session.get(ShippingRoute, route_id)
    assert saved is not None
    saved.import_fixed_basis_kg = Decimal("200")
    db_session.add(saved)
    await db_session.commit()
    assert (await statuses())["import_fixed_cost"] == ("done", 0)


@pytest.mark.asyncio
async def test_articles_on_quote_need_a_way_to_reach_the_shop(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quotes and messaging off: an article on quote offers « Contact us » by
    the contact e-mail, else the contact phone. With neither, the page has no
    action at all: the checklist says so (verification of 01/12/2026)."""
    from app.features.product.models.pack import Pack
    from app.features.product.models.product import SaleMode

    _settings(monkeypatch, {})
    identity: dict[str, str] = {}
    _legal(monkeypatch, identity)
    modules = {"quotes": False, "messaging": False}

    async def _modules(_session: object) -> dict[str, bool]:
        return dict(modules)

    monkeypatch.setattr(checklist, "enabled_modules", _modules)

    async def status() -> tuple[str, int]:
        result = await checklist.get_setup_checklist(db_session, cast(User, None))
        return _statuses(result)["quote_contact"]

    # Nothing sold on quote, no configuration: nothing to reach.
    assert await status() == ("done", 0)

    parent = Product(
        name="Baie",
        description="",
        base_price=Decimal("0"),
        pricing_mode=PricingMode.FIXED,
        is_supplier_managed=False,
        has_variants=True,
        sale_mode=SaleMode.QUOTE,
    )
    db_session.add(parent)
    await db_session.flush()
    # Its variant inherits the mode: the storefront lists the parent once.
    db_session.add(
        Product(
            name="Baie — 42U",
            description="",
            base_price=Decimal("90000"),
            pricing_mode=PricingMode.FIXED,
            is_supplier_managed=False,
            parent_product_id=parent.id,
        )
    )
    db_session.add(
        Pack(name="Bureau complet", slug="bureau-complet", is_published=True)
    )
    await db_session.commit()
    assert await status() == ("todo", 2)

    # A direct parent with one variant on quote: the storefront shows that
    # variant « Contact us » on the parent's page — one more entry, counted
    # once for the parent.
    mixed = Product(
        name="Station",
        description="",
        base_price=Decimal("0"),
        pricing_mode=PricingMode.FIXED,
        is_supplier_managed=False,
        has_variants=True,
    )
    db_session.add(mixed)
    await db_session.flush()
    for label, mode in (
        ("i5", SaleMode.DIRECT),
        ("i7", SaleMode.QUOTE),
        ("i9", SaleMode.QUOTE),
    ):
        db_session.add(
            Product(
                name=f"Station — {label}",
                description="",
                base_price=Decimal("50000"),
                pricing_mode=PricingMode.FIXED,
                is_supplier_managed=False,
                parent_product_id=mixed.id,
                sale_mode=mode,
            )
        )
    await db_session.commit()
    assert await status() == ("todo", 3)

    # A value the storefront cannot use is no channel: a placeholder, or a
    # phone without a digit to dial.
    identity["legal_contact_phone"] = "à venir"
    identity["legal_contact_email"] = "[À COMPLÉTER : email de contact]"
    assert await status() == ("todo", 3)
    del identity["legal_contact_email"]

    # Any channel settles it: a phone, an e-mail, or a module back on.
    identity["legal_contact_phone"] = "40 50 60 70"
    assert await status() == ("done", 0)
    del identity["legal_contact_phone"]
    identity["legal_contact_email"] = "contact@example.pf"
    assert await status() == ("done", 0)
    del identity["legal_contact_email"]
    modules["messaging"] = True
    assert await status() == ("done", 0)
    modules["messaging"] = False
    modules["quotes"] = True
    assert await status() == ("done", 0)


@pytest.mark.asyncio
async def test_a_check_item_is_confirmed_for_its_current_values_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    values: dict[str, Any] = {"insurance_rate_pct": "0"}
    _settings(monkeypatch, values)
    _legal(monkeypatch, {})
    port = Place(name="Port", type="port", code="PPT-P", customs_clearance=True)
    db_session.add(port)
    await db_session.commit()
    admin = cast(User, None)

    before = await checklist.get_setup_checklist(db_session, admin)
    items = {item.key: item for item in before.items}
    assert items["insurance_rate"].status == "check"
    assert items["insurance_rate"].confirmable
    assert items["customs_declaration_fees"].confirmable

    result = await checklist.confirm_setup_item("insurance_rate", db_session, admin)
    assert _statuses(result)["insurance_rate"][0] == "done"
    result = await checklist.confirm_setup_item(
        "customs_declaration_fees", db_session, admin
    )
    assert _statuses(result)["customs_declaration_fees"] == ("done", 1)

    # Another clearance place without a fee: to confirm again.
    db_session.add(
        Place(name="Aéroport", type="airport", code="PPT-A", customs_clearance=True)
    )
    await db_session.commit()
    result = await checklist.get_setup_checklist(db_session, admin)
    assert _statuses(result)["customs_declaration_fees"] == ("check", 2)
    assert _statuses(result)["insurance_rate"][0] == "done"

    # A fee of 0 typed on the place is a choice: nothing left to confirm.
    port.customs_declaration_fee = Decimal("0")
    db_session.add(port)
    await db_session.commit()
    result = await checklist.get_setup_checklist(db_session, admin)
    assert _statuses(result)["customs_declaration_fees"] == ("check", 1)


@pytest.mark.asyncio
async def test_only_a_check_item_can_be_confirmed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(monkeypatch, {"insurance_rate_pct": "1.5"})
    _legal(monkeypatch, {})

    for key in ("insurance_rate", "legal_identity", "unknown"):
        with pytest.raises(AppError) as caught:
            await checklist.confirm_setup_item(key, db_session, cast(User, None))
        assert caught.value.code == "setup_checklist.not_confirmable"
