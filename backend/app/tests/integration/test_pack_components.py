"""Integration tests (real DB): what a configuration's components allow —
verification of 01/12/2026 of the brand and quote chantier.

* a gift card is refused as a component, and a parent whose variant must be
  chosen as a required one (the cart refuses it: the variant itself is
  added, see ``test_pack_variants.py``); a parent already saved makes the
  configuration unavailable;
* each line says whether it can go in the cart from the page (an option on
  quote or with its price hidden goes through a quote);
* the admin list says which required components keep a configuration from
  being bought, and why;
* the delay is the longest of the required components, counted as the
  product page counts it;
* the sitemap lists only configurations whose required components are shown;
* a product appears at most once per configuration, in the database too.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import packs as pack_routes
from app.core.errors import AppError
from app.features.integrations.models.supplier import Supplier
from app.features.inventory.models import Inventory
from app.features.place.models import Place
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import Product, QuotePriceHint, SaleMode
from app.features.product.services.pack_update import PackItemWrite
from app.features.shipping.models.route import ShippingRoute
from app.tests.integration.test_packs import (
    ADMIN,
    _create,
    _page,
    _product,
    _Request,
    _seed,
)

pytestmark = pytest.mark.asyncio


async def _admin_view(session: AsyncSession, pack_id: uuid.UUID) -> Any:
    views = await pack_routes.admin_list_packs(
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN,
    )
    return next(view for view in views if view.id == pack_id)


async def test_a_gift_card_or_a_required_parent_with_variants_is_refused(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    card = _product("Carte cadeau 10 000", "10000", gift_card_amount=Decimal("10000"))
    parent = _product(
        "Switch 24 ports", "30000", has_variants=True, variants_optional=False
    )
    card_id, parent_id = card.id, parent.id
    db_session.add_all([card, parent])
    await db_session.commit()

    for optional in (False, True):
        with pytest.raises(AppError) as gift:
            await _create(
                db_session,
                seed,
                items=[
                    PackItemWrite(product_id=seed.nas),
                    PackItemWrite(product_id=card_id, is_optional=optional),
                ],
            )
        assert gift.value.code == "pack.item_gift_card"
        assert gift.value.details["name"] == "Carte cadeau 10 000"

    with pytest.raises(AppError) as variants:
        await _create(
            db_session,
            seed,
            items=[
                PackItemWrite(product_id=seed.nas),
                PackItemWrite(product_id=parent_id),
            ],
        )
    assert variants.value.code == "pack.item_has_variants"
    assert variants.value.details["name"] == "Switch 24 ports"

    # As an option it may stay (it goes through the quote), not in the cart.
    created = await _create(
        db_session,
        seed,
        items=[
            PackItemWrite(product_id=seed.nas),
            PackItemWrite(product_id=parent_id, is_optional=True),
        ],
    )
    page = await _page(db_session, created.slug)
    by_id = {line.product.id: line for line in page.lines}
    assert by_id[seed.nas].buyable is True
    assert by_id[parent_id].buyable is False
    assert page.available is True


async def test_a_required_parent_with_variants_saved_before_is_not_orderable(
    db_session: AsyncSession,
) -> None:
    """A configuration saved before the check: the page no longer offers the
    cart (checkout refused the parent), the admin list says why."""
    seed = await _seed(db_session)
    parent = _product(
        "Switch 48 ports", "50000", has_variants=True, variants_optional=False
    )
    pack = Pack(name="Réseau", slug=f"reseau-{uuid.uuid4().hex[:6]}", is_published=True)
    db_session.add_all([parent, pack])
    await db_session.flush()
    db_session.add_all(
        [
            PackItem(pack_id=pack.id, product_id=seed.nas, position=0),
            PackItem(pack_id=pack.id, product_id=parent.id, position=1),
        ]
    )
    slug, pack_id, parent_id = pack.slug, pack.id, parent.id
    await db_session.commit()

    page = await _page(db_session, slug)
    assert page.complete is True
    assert page.available is False
    assert {line.product.id: line.buyable for line in page.lines}[parent_id] is False

    view = await _admin_view(db_session, pack_id)
    assert {item.product_id: item.issue for item in view.items} == {
        seed.nas: None,
        parent_id: "variants",
    }
    assert view.blocked_count == 1 and view.hidden_count == 0


async def test_an_option_on_quote_or_with_a_hidden_price_goes_through_a_quote(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    shown = _product("Garantie 5 ans", "12000", sale_mode=SaleMode.QUOTE)
    hidden = _product(
        "Installation",
        "20000",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    shown_id, hidden_id = shown.id, hidden.id
    db_session.add_all([shown, hidden])
    await db_session.commit()
    created = await _create(
        db_session,
        seed,
        items=[
            PackItemWrite(product_id=seed.nas),
            PackItemWrite(product_id=shown_id, is_optional=True),
            PackItemWrite(product_id=hidden_id, is_optional=True),
        ],
    )

    page = await _page(db_session, created.slug)
    by_id = {line.product.id: line for line in page.lines}
    # The configuration itself is bought directly; the options are not.
    assert page.on_quote is False and page.available is True
    assert by_id[seed.nas].buyable is True
    assert by_id[shown_id].buyable is False
    assert by_id[hidden_id].buyable is False
    assert by_id[hidden_id].product.base_price == Decimal("0")
    # Options never block the configuration in the admin list.
    view = await _admin_view(db_session, created.id)
    assert view.blocked_count == 0
    issues = {item.product_id: item.issue for item in view.items}
    assert issues[shown_id] == "on_quote" and issues[hidden_id] == "on_quote"


async def test_the_admin_list_flags_a_required_component_on_quote(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await _create(db_session, seed)
    assert created.blocked_count == 0
    assert all(item.issue is None for item in created.items)

    disk = await db_session.get(Product, seed.disk)
    assert disk is not None
    disk.sale_mode = SaleMode.QUOTE
    db_session.add(disk)
    nas = await db_session.get(Product, seed.nas)
    assert nas is not None
    nas.is_active = False
    db_session.add(nas)
    await db_session.commit()

    view = await _admin_view(db_session, created.id)
    issues = {item.product_id: item.issue for item in view.items}
    assert issues[seed.disk] == "on_quote"
    assert issues[seed.nas] == "hidden"
    assert view.blocked_count == 2 and view.hidden_count == 1


async def test_the_delay_is_the_longest_required_component(
    db_session: AsyncSession,
) -> None:
    """Route 3 days; the supplier takes 5 more for an article it must send
    first; an article local stock covers waits for neither (0: ready to leave
    our warehouse, the delivery mode adds its own delay). The option's delay
    does not count."""
    code = f"sup-{uuid.uuid4().hex[:6]}"
    db_session.add(Supplier(code=code, name="Grossiste", lead_time_days=5))
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    db_session.add_all([origin, papeete])
    await db_session.flush()
    db_session.add(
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
            eta_days=3,
        )
    )
    in_stock = _product("Routeur", "20000", supplier_name=code)
    ordered = _product("Borne Wi-Fi", "15000", supplier_name=code)
    option = _product("Câble", "1000", supplier_name=code)
    db_session.add_all([in_stock, ordered, option])
    await db_session.flush()
    db_session.add(
        Inventory(
            product_id=in_stock.id, quantity=Decimal("5"), compute_from_movements=False
        )
    )
    in_stock_id, ordered_id, option_id = in_stock.id, ordered.id, option.id
    await db_session.commit()

    pack = await pack_routes.admin_create_pack(
        pack_routes.PackWrite(
            name="Wi-Fi TPE",
            is_published=True,
            items=[
                PackItemWrite(product_id=in_stock_id),
                PackItemWrite(product_id=option_id, is_optional=True),
            ],
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )
    page = await _page(db_session, pack.slug)
    assert page.lead_days == 0  # in local stock: no supplier, no import transit

    await pack_routes.admin_update_pack(
        pack.id,
        pack_routes.PackWrite(
            name="Wi-Fi TPE",
            is_published=True,
            items=[
                PackItemWrite(product_id=in_stock_id),
                PackItemWrite(product_id=ordered_id),
            ],
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )
    page = await _page(db_session, pack.slug)
    assert page.lead_days == 8  # 5 days at the supplier + 3 in the air

    # Six routers wanted, five in stock: the sixth comes from the supplier.
    await pack_routes.admin_update_pack(
        pack.id,
        pack_routes.PackWrite(
            name="Wi-Fi TPE",
            is_published=True,
            items=[PackItemWrite(product_id=in_stock_id, quantity=6)],
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )
    page = await _page(db_session, pack.slug)
    assert page.lead_days == 8


async def test_the_sitemap_lists_only_whole_configurations(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    whole = await _create(db_session, seed)
    hidden_option = await _create(
        db_session,
        seed,
        name="Option masquée",
        items=[
            PackItemWrite(product_id=seed.disk),
            PackItemWrite(product_id=seed.nas, is_optional=True),
        ],
    )
    nas = await db_session.get(Product, seed.nas)
    assert nas is not None
    slugs = {entry.slug for entry in await pack_routes.pack_sitemap(db_session)}
    assert {whole.slug, hidden_option.slug} <= slugs

    nas.is_active = False
    db_session.add(nas)
    await db_session.commit()
    slugs = {entry.slug for entry in await pack_routes.pack_sitemap(db_session)}
    # The NAS is required in the first one, an option in the second.
    assert whole.slug not in slugs
    assert hidden_option.slug in slugs


async def test_a_product_appears_once_per_configuration_in_the_database(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await _create(db_session, seed)
    db_session.add(PackItem(pack_id=created.id, product_id=seed.nas, position=9))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_the_cards_show_the_delay_of_the_page_for_a_bounded_cost(
    db_session: AsyncSession,
) -> None:
    """The cards (brand page, « Fait partie de ») carry the very delay the
    configuration page shows; listing more configurations costs a bounded
    number of queries per card, not one per component."""
    from sqlalchemy import event
    from starlette.responses import Response

    from app.features.product.models.brand import Brand

    code = f"sup-{uuid.uuid4().hex[:6]}"
    db_session.add(Supplier(code=code, name="Grossiste", lead_time_days=5))
    origin = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(name="Papeete", type="warehouse", is_warehouse=True, country="PF")
    brand = Brand(name="Ubiquiti", slug="ubiquiti")
    db_session.add_all([origin, papeete, brand])
    await db_session.flush()
    db_session.add(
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
            eta_days=3,
        )
    )
    parts = [_product(f"Borne {n}", "15000", supplier_name=code) for n in range(4)]
    db_session.add_all(parts)
    await db_session.flush()
    part_ids = [p.id for p in parts]
    brand_id = brand.id
    await db_session.commit()

    async def create(n: int) -> None:
        await pack_routes.admin_create_pack(
            pack_routes.PackWrite(
                name=f"Wi-Fi {n}",
                brand_id=brand_id,
                is_published=True,
                items=[PackItemWrite(product_id=pid) for pid in part_ids],
            ),
            _Request(),  # type: ignore[arg-type]
            db_session,
            ADMIN,
        )

    statements: list[str] = []
    assert db_session.bind is not None
    engine = db_session.bind.sync_engine

    def count(*args: Any) -> None:
        statements.append(str(args[2]))

    async def listed() -> tuple[list[Any], int]:
        db_session.expire_all()
        db_session.info.clear()  # the request's caches start empty
        statements.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            cards = await pack_routes.list_packs(
                _Request(),  # type: ignore[arg-type]
                Response(),
                db_session,
                None,
                brand_id=brand_id,
                limit=48,
            )
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return cards, len(statements)

    await create(0)
    cards, _ = await listed()
    page = await _page(db_session, cards[0].slug)
    assert cards[0].lead_days == page.lead_days == 8  # 5 at the supplier + 3

    await create(1)
    two, with_two = await listed()
    for n in range(2, 6):
        await create(n)
    six, with_six = await listed()
    assert len(two) == 2 and len(six) == 6
    assert {card.lead_days for card in six} == {8}
    # Measured on 01/12/2026: 8 queries per card, whatever its number of
    # components (4 here) — the delay takes 2 of them (local stock and
    # suppliers; the default route is read once per request).
    per_card = (with_six - with_two) / 4
    assert per_card <= 10, per_card
