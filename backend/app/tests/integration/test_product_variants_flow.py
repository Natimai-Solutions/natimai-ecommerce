"""Integration: variants end to end (real Postgres).

A variant is a product row under its parent: the admin adds it, the parent
becomes the listed entry showing the cheapest variant, the listings and the
search hide the variants, the parent's « en stock » follows its variants'
stock, and the cart refuses the parent while it accepts a variant.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_product import (
    VariantCreateRequest,
    admin_create_product,
    admin_create_variant,
    admin_deactivate_variant,
    admin_list_variants,
    admin_reactivate_variant,
    admin_realign_variants,
    admin_update_product,
)
from app.api.routes.product_catalog import get_product_variants
from app.core.errors import AppError
from app.features.cart.services.line_pricing import get_active_product_or_404
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.services.availability import publish_with_availability
from app.features.product.crud.product import crud_product
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductCreate,
    ProductUpdate,
)
from app.features.product.services.variant_options import register_options
from app.features.product.services.variants import list_variants
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices


@pytest_asyncio.fixture(autouse=True)
async def _referential(db_session: AsyncSession) -> None:
    """The options these variants use, in the referential (12/2026)."""
    for options in (
        {"Taille": "S"},
        {"Taille": "M"},
        {"Taille": "L"},
        {"Taille": "XL"},
        {"Couleur": "Noir"},
        {"Couleur": "Rouge"},
        {"Couleur": "Bleu"},
        {"Processeur": "i5"},
        {"Processeur": "i7"},
        {"Durée": "1 h"},
    ):
        await register_options(db_session, options)


async def _admin(session: AsyncSession) -> User:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        is_superuser=True,
        hashed_password="x",
    )
    session.add(admin)
    await session.flush()
    return admin


async def _fresh(session: AsyncSession, user: User) -> User:
    await session.refresh(user)
    return user


async def admin_update_variant_cost(
    session: AsyncSession, admin: User, variant_id: uuid.UUID
) -> None:
    """Give a variant a purchase cost, so it carries a margin to roll up."""
    await admin_update_product(
        session=session,
        current_user=await _fresh(session, admin),
        product_id=variant_id,
        payload=ProductUpdate(cost_amount=Decimal("1000")),
    )


@pytest.mark.asyncio
async def test_variants_are_sold_and_listed_through_their_parent(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="T-shirt Natimai",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("0"),
            # A parent from before the 01/12/2026 default: a variant must be chosen.
            variants_optional=False,
        ),
    )
    parent_id = parent.id

    medium = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Taille": "M", "Couleur": "Noir"},
            supplier_sku="TS-M-NOIR",
            base_price=Decimal("2900"),
        ),
    )
    large = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Taille": "L", "Couleur": "Noir"},
            supplier_sku="TS-L-NOIR",
            base_price=Decimal("3100"),
        ),
    )
    assert medium.name == "T-shirt Natimai — M / Noir"
    assert medium.parent_product_id == parent_id
    assert medium.pricing_mode == PricingMode.FIXED

    with pytest.raises(AppError) as duplicate:
        await admin_create_variant(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=parent_id,
            payload=VariantCreateRequest(options={"Taille": "M", "Couleur": "Noir"}),
        )
    assert duplicate.value.code == "product.variant.duplicate"

    # The parent is the listed entry: has_variants, cheapest price.
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert parent_row.has_variants is True
    assert parent_row.sale_price_cached == Decimal("2900.00")

    # Editing the parent itself keeps the roll-up (price and margin of the
    # cheapest variant), never its own — absent — cost.
    await admin_update_variant_cost(db_session, admin, medium.id)
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(description="Coton bio"),
    )
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert parent_row.sale_price_cached == Decimal("2900.00")
    assert parent_row.unit_cost_cached == Decimal("1000.00")
    assert parent_row.margin_cached is not None and parent_row.margin_cached > 0

    # Warehouse stock on the M only: the parent shows as in stock through it.
    db_session.add(
        Inventory(
            product_id=medium.id,
            place_id=None,
            quantity=Decimal("4"),
            compute_from_movements=False,
        )
    )
    await db_session.commit()
    await refresh_sale_prices(db_session)

    listed = await crud_product.search_products(db_session, group_offers=False)
    names = {p.name for p in listed["data"]}
    assert "T-shirt Natimai" in names
    assert not any(" — " in name for name in names)  # variants never listed alone
    in_stock = await crud_product.search_products(
        db_session, in_stock=True, group_offers=False
    )
    assert {p.name for p in in_stock["data"]} == {"T-shirt Natimai"}
    # Its variants' warehouse stock puts the parent « en stock chez nous ».
    local = await crud_product.search_products(
        db_session, stock="local", group_offers=False
    )
    assert {p.name for p in local["data"]} == {"T-shirt Natimai"}
    supplier = await crud_product.search_products(
        db_session, stock="supplier", group_offers=False
    )
    assert "T-shirt Natimai" not in {p.name for p in supplier["data"]}

    # The product page: axes and variants with their stock.
    page = await get_product_variants(
        session=db_session, product_id=parent_id, current_user=None
    )
    assert page.axes == ["Taille", "Couleur"]
    by_name = {v.name: v for v in page.variants}
    assert by_name["T-shirt Natimai — M / Noir"].available_quantity == Decimal("4")
    assert by_name["T-shirt Natimai — L / Noir"].available_quantity == Decimal("0")

    # The cart refuses the parent, accepts a variant.
    with pytest.raises(AppError) as refused:
        await get_active_product_or_404(db_session, product_id=parent_id)
    assert refused.value.code == "cart.product.has_variants"
    sellable = await get_active_product_or_404(db_session, product_id=medium.id)
    assert sellable.base_price == Decimal("2900.00")

    # Retiring the cheapest variant moves the parent's price to the next one.
    await admin_deactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=medium.id,
    )
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert parent_row.has_variants is True
    assert parent_row.sale_price_cached == Decimal("3100.00")
    admin_view = await admin_list_variants(
        session=db_session,
        _current_user=await _fresh(db_session, admin),
        product_id=parent_id,
    )
    assert len(admin_view.variants) == 2  # inactive ones stay visible to the admin
    assert (
        len(
            (
                await get_product_variants(
                    session=db_session, product_id=parent_id, current_user=None
                )
            ).variants
        )
        == 1
    )
    assert large.id in {v.id for v in admin_view.variants}


@pytest.mark.asyncio
async def test_a_variant_supplement_follows_the_parent_price(
    db_session: AsyncSession,
) -> None:
    """R9 / T6: « i5 à 30 000, i7 à + 10 000 » — the i7 price is derived from
    the parent's and recomputed when the parent price changes; the parent
    keeps its reference price instead of the cheapest variant."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="PC fixe",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("30000"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id
    i5 = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Processeur": "i5"}, price_extra=Decimal("0")
        ),
    )
    i7 = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Processeur": "i7"}, price_extra=Decimal("10000")
        ),
    )
    assert (i5.base_price, i7.base_price) == (Decimal("30000.00"), Decimal("40000.00"))
    assert i7.price_extra == Decimal("10000.00")

    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    assert parent_row.base_price == Decimal("30000.00")  # reference, not rolled up
    assert parent_row.sale_price_cached == Decimal("30000.00")  # « à partir de »

    # The parent price moves: both supplements follow.
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(base_price=Decimal("32000")),
    )
    prices = {
        v.variant_options["Processeur"]: (v.base_price, v.sale_price_cached)
        for v in await list_variants(db_session, parent_id)
        if v.variant_options
    }
    assert prices == {
        "i5": (Decimal("32000.00"), Decimal("32000.00")),
        "i7": (Decimal("42000.00"), Decimal("42000.00")),
    }
    # Its « à partir de » follows the variants' new prices, on the storefront
    # too — up and down.
    db_session.expire_all()
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    assert parent_row.base_price == Decimal("32000.00")
    assert parent_row.sale_price_cached == Decimal("32000.00")
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(base_price=Decimal("25000")),
    )
    db_session.expire_all()
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    assert parent_row.sale_price_cached == Decimal("25000.00")
    read = await crud_product.read(db_session, id=parent_id)
    [public] = await publish_with_availability(db_session, [read], customer=None)
    assert Decimal(public.base_price) == Decimal("25000.00")
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(base_price=Decimal("32000")),
    )

    # Changing the supplement re-derives the price; dropping it frees the price.
    changed = await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=i7.id,
        payload=ProductUpdate(price_extra=Decimal("5000")),
    )
    assert changed.base_price == Decimal("37000.00")
    freed = await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=i7.id,
        payload=ProductUpdate(price_extra=None, base_price=Decimal("45000")),
    )
    assert (freed.price_extra, freed.base_price) == (None, Decimal("45000.00"))


@pytest.mark.asyncio
async def test_optional_variants_keep_the_base_product_sellable(
    db_session: AsyncSession,
) -> None:
    """« PC à 18 000, i7 à + 3 000 » with the i5 machine sold as is: the
    parent keeps its own price and stock, the cart accepts it, and the
    variant is an option on top. Switching the rule off brings the entry-only
    behaviour back (cheapest variant, variants' stock, cart refusal)."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="PC HP EliteDesk",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("18000"),
            variants_optional=True,
        ),
    )
    parent_id = parent.id
    i7 = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Processeur": "i7"}, base_price=Decimal("12000")
        ),
    )
    db_session.add_all(
        [
            Inventory(
                product_id=parent_id,
                place_id=None,
                quantity=Decimal("1"),
                compute_from_movements=False,
            ),
            Inventory(
                product_id=i7.id,
                place_id=None,
                quantity=Decimal("2"),
                compute_from_movements=False,
            ),
        ]
    )
    await db_session.commit()
    await refresh_sale_prices(db_session)

    # Priced as itself, not « à partir de » the (cheaper) variant.
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert parent_row.has_variants is True
    assert parent_row.sale_price_cached == Decimal("18000.00")

    # Sold as is, with its own stock (the one the checkout reserves).
    sold = await get_active_product_or_404(db_session, product_id=parent_id)
    assert sold.base_price == Decimal("18000.00")
    (published,) = await publish_with_availability(db_session, [parent_row])
    assert published.variants_count == 1
    assert published.available_quantity == Decimal("1")
    listed = await crud_product.search_products(
        db_session, stock="local", group_offers=False
    )
    assert "PC HP EliteDesk" in {p.name for p in listed["data"]}

    # Back to the entry-only rule: cheapest variant, variants' stock, no sale.
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(variants_optional=False),
    )
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert parent_row.sale_price_cached == Decimal("12000.00")
    (published,) = await publish_with_availability(db_session, [parent_row])
    assert published.available_quantity == Decimal("3")
    with pytest.raises(AppError) as refused:
        await get_active_product_or_404(db_session, product_id=parent_id)
    assert refused.value.code == "cart.product.has_variants"


@pytest.mark.asyncio
async def test_the_create_form_choice_on_optional_variants_is_kept(
    db_session: AsyncSession,
) -> None:
    """The product form sends ``variants_optional`` on create: both choices
    are stored as sent, and leaving it out keeps the default (on)."""
    admin = await _admin(db_session)
    stored: dict[str, bool] = {}
    for label, payload in (
        ("off", ProductCreate(name="Entrée seule", variants_optional=False)),
        ("on", ProductCreate(name="Base vendue", variants_optional=True)),
        ("default", ProductCreate(name="Sans choix")),
    ):
        created = await admin_create_product(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            payload=payload,
        )
        row = await db_session.get(Product, created.id)
        assert row is not None
        stored[label] = row.variants_optional
    assert stored == {"off": False, "on": True, "default": True}


@pytest.mark.asyncio
async def test_a_retired_variant_can_be_put_back_on_sale(
    db_session: AsyncSession,
) -> None:
    """Removing a variant is a soft retirement: it must be undoable, and the
    parent's « à partir de » follows both ways. Refused once another active
    variant carries the same options."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Casquette",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("0"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id

    async def add(options: dict[str, str], price: str) -> uuid.UUID:
        variant = await admin_create_variant(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=parent_id,
            payload=VariantCreateRequest(options=options, base_price=Decimal(price)),
        )
        return variant.id

    async def parent_price() -> Decimal | None:
        row = await db_session.get(Product, parent_id)
        assert row is not None
        await db_session.refresh(row)
        return row.sale_price_cached

    cheap_id = await add({"Couleur": "Noir"}, "1500")
    await add({"Couleur": "Bleu"}, "1900")
    assert await parent_price() == Decimal("1500")

    await admin_deactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=cheap_id,
    )
    assert await parent_price() == Decimal("1900")

    back = await admin_reactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=cheap_id,
    )
    assert back.is_active is True
    assert await parent_price() == Decimal("1500")

    # Retired again, then replaced by a new variant with the same options:
    # the old one cannot come back next to it.
    await admin_deactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=cheap_id,
    )
    await add({"Couleur": "Noir"}, "1600")
    with pytest.raises(AppError) as refused:
        await admin_reactivate_variant(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=parent_id,
            variant_id=cheap_id,
        )
    assert refused.value.code == "product.variant.duplicate"


@pytest.mark.asyncio
async def test_variants_follow_their_parent_pricing_mode_and_category(
    db_session: AsyncSession,
) -> None:
    """A variant copied the parent's pricing mode and category once, when
    created: a parent switched to a fixed price afterwards left its variants
    on « local » — their typed price ignored, no price at all without a cost
    — and on the old category's characteristics."""
    from app.features.product.models.category import Category

    admin = await _admin(db_session)
    old_cat = Category(name="Textile", is_active=True)
    new_cat = Category(name="T-shirts", is_active=True)
    db_session.add_all([old_cat, new_cat])
    await db_session.flush()
    old_cat_id, new_cat_id = old_cat.id, new_cat.id

    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="T-shirt",
            pricing_mode=PricingMode.DOMESTIC,
            cost_amount=Decimal("0"),
            category_id=old_cat_id,
            variants_optional=False,
        ),
    )
    parent_id = parent.id

    async def add(size: str, price: str) -> uuid.UUID:
        variant = await admin_create_variant(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=parent_id,
            payload=VariantCreateRequest(
                options={"Taille": size}, base_price=Decimal(price)
            ),
        )
        return variant.id

    followed_id = await add("M", "2900")
    own_id = await add("L", "3100")
    # One variant is given a pricing mode of its own: it keeps it.
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=own_id,
        payload=ProductUpdate(pricing_mode=PricingMode.IMPORT),
    )

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(pricing_mode=PricingMode.FIXED, category_id=new_cat_id),
    )

    async def row(product_id: uuid.UUID) -> Product:
        found = await db_session.get(Product, product_id)
        assert found is not None
        await db_session.refresh(found)
        return found

    followed = await row(followed_id)
    assert followed.pricing_mode == PricingMode.FIXED
    assert followed.category_id == new_cat_id
    # The price typed on the variant is the one shown, without any cost.
    assert followed.sale_price_cached == Decimal("2900")
    own = await row(own_id)
    assert own.pricing_mode == PricingMode.IMPORT
    assert own.category_id == new_cat_id
    assert (await row(parent_id)).sale_price_cached == Decimal("2900")

    # « Realign » brings back what the variant form does not show (here a
    # category left behind), and keeps a pricing mode chosen in that form.
    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=own_id,
        payload=ProductUpdate(category_id=old_cat_id),
    )
    listing = await admin_realign_variants(
        session=db_session,
        _current_user=await _fresh(db_session, admin),
        product_id=parent_id,
    )
    assert {v.category_id for v in listing.variants} == {new_cat_id}
    assert (await row(own_id)).pricing_mode == PricingMode.IMPORT


@pytest.mark.asyncio
async def test_a_variant_keeps_its_computed_price_when_its_article_goes_fixed(
    db_session: AsyncSession,
) -> None:
    """Created under a computed price, a variant has a cost and no typed
    price: following its article to a fixed price, it keeps the price it was
    sold at instead of falling to 0 (« on quote »)."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Sweat",
            pricing_mode=PricingMode.DOMESTIC,
            cost_amount=Decimal("0"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Taille": "M"}, cost_amount=Decimal("1000")
        ),
    )
    variant_id = variant.id
    row = await db_session.get(Product, variant_id)
    assert row is not None
    await db_session.refresh(row)
    computed = row.sale_price_cached
    assert computed and computed > Decimal("1000")
    assert not row.base_price

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(pricing_mode=PricingMode.FIXED),
    )

    await db_session.refresh(row)
    assert row.pricing_mode == PricingMode.FIXED
    assert row.base_price == computed
    assert row.sale_price_cached == computed


@pytest.mark.asyncio
async def test_the_kept_price_is_the_variants_own_not_the_article_price_copied(
    db_session: AsyncSession,
) -> None:
    """A variant created without a typed price stores the article's price
    of the moment as ``base_price`` (ignored while its price is computed).
    Going fixed, it keeps the price it was sold at, not that copy."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Polo",
            pricing_mode=PricingMode.DOMESTIC,
            cost_amount=Decimal("1000"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Taille": "XL"}, cost_amount=Decimal("3000")
        ),
    )
    variant_id = variant.id
    row = await db_session.get(Product, variant_id)
    assert row is not None
    await db_session.refresh(row)
    computed = row.sale_price_cached
    assert computed and computed > Decimal("3000")
    assert row.base_price and row.base_price != computed  # The article's copy.

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(pricing_mode=PricingMode.FIXED),
    )

    await db_session.refresh(row)
    assert row.pricing_mode == PricingMode.FIXED
    assert row.base_price == computed
    assert row.sale_price_cached == computed


@pytest.mark.asyncio
async def test_retired_variants_follow_their_article_too(
    db_session: AsyncSession,
) -> None:
    """With every variant retired the article no longer « has variants »;
    a change made then still reaches them, so one put back on sale is not
    left on the old pricing mode."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Casquette",
            pricing_mode=PricingMode.DOMESTIC,
            cost_amount=Decimal("0"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Couleur": "Rouge"}, base_price=Decimal("1500")
        ),
    )
    variant_id = variant.id
    await admin_deactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=variant_id,
    )
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    await db_session.refresh(parent_row)
    assert not parent_row.has_variants

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(pricing_mode=PricingMode.FIXED),
    )

    row = await db_session.get(Product, variant_id)
    assert row is not None
    await db_session.refresh(row)
    assert row.pricing_mode == PricingMode.FIXED
    assert row.base_price == Decimal("1500")


@pytest.mark.asyncio
async def test_a_supplement_counts_again_when_the_article_goes_back_to_fixed(
    db_session: AsyncSession,
) -> None:
    """A supplement over the article's price is kept while the price is
    computed; back under a fixed article, the variant is article +
    supplement again."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Bonnet",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("1000"),
            variants_optional=True,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            # A cost: while computed, its price is not 1200.
            options={"Taille": "L"},
            price_extra=Decimal("200"),
            cost_amount=Decimal("500"),
        ),
    )
    variant_id = variant.id

    async def switch(mode: PricingMode) -> Product:
        await admin_update_product(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=parent_id,
            payload=ProductUpdate(pricing_mode=mode),
        )
        found = await db_session.get(Product, variant_id)
        assert found is not None
        await db_session.refresh(found)
        return found

    row = await switch(PricingMode.DOMESTIC)
    assert row.sale_price_cached not in (None, Decimal("0"), Decimal("1200"))
    # The article's price changed while it was computed (stored directly:
    # under a computed mode nothing re-derives the supplements).
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    parent_row.base_price = Decimal("1500")
    db_session.add(parent_row)
    await db_session.commit()

    row = await switch(PricingMode.FIXED)
    assert row.pricing_mode == PricingMode.FIXED
    assert row.price_extra == Decimal("200")
    assert row.base_price == Decimal("1700")
    assert row.sale_price_cached == Decimal("1700")


@pytest.mark.asyncio
async def test_a_supplement_needs_an_article_price_to_count(
    db_session: AsyncSession,
) -> None:
    """An article brought from a computed price to a fixed one without a
    price typed (API, AI apply) has 0 as reference: its variants with a
    supplement keep the price they were sold at, not the bare supplement."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Gants",
            pricing_mode=PricingMode.DOMESTIC,
            cost_amount=Decimal("1000"),
            variants_optional=True,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Taille": "S"},
            price_extra=Decimal("200"),
            cost_amount=Decimal("1000"),
        ),
    )
    variant_id = variant.id
    parent_row = await db_session.get(Product, parent_id)
    assert parent_row is not None
    parent_row.base_price = Decimal("0")
    db_session.add(parent_row)
    await db_session.commit()
    row = await db_session.get(Product, variant_id)
    assert row is not None
    await db_session.refresh(row)
    sold_at = row.sale_price_cached
    assert sold_at and sold_at > Decimal("1000")

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(pricing_mode=PricingMode.FIXED),
    )

    await db_session.refresh(row)
    assert row.pricing_mode == PricingMode.FIXED
    assert row.sale_price_cached == sold_at


@pytest.mark.asyncio
async def test_retired_variants_follow_a_switch_to_a_service(
    db_session: AsyncSession,
) -> None:
    """Every variant retired, the article becomes a service: a variant put
    back on sale must not be weighed, reserved or ordered from a supplier."""
    admin = await _admin(db_session)
    parent = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=ProductCreate(
            name="Installation",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("5000"),
            variants_optional=False,
        ),
    )
    parent_id = parent.id
    variant = await admin_create_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(
            options={"Durée": "1 h"}, base_price=Decimal("5000")
        ),
    )
    variant_id = variant.id
    await admin_deactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=variant_id,
    )

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        payload=ProductUpdate(is_service=True),
    )

    row = await db_session.get(Product, variant_id)
    assert row is not None
    await db_session.refresh(row)
    assert row.is_service
