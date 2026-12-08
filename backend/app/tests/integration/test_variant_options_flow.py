"""The variant options referential, on a real database (12/2026).

Variants are written in the referential's spelling, renaming or merging an
option rewrites the variants (and the names composed from them), and the
product page reads the referential's order, translations and swatches.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_product import (
    VariantCreateRequest,
    admin_create_product,
    admin_create_variant,
    admin_update_product,
)
from app.api.routes.admin_variant_options import (
    VariantOptionMergeBody,
    VariantOptionOrderBody,
    VariantOptionUpdate,
    VariantOptionValueUpdate,
    VariantOptionValueWrite,
    VariantOptionWrite,
    create_variant_option,
    create_variant_option_value,
    delete_variant_option,
    delete_variant_option_value,
    list_variant_options,
    merge_variant_option,
    merge_variant_option_value,
    order_variant_options,
    update_variant_option,
    update_variant_option_value,
)
from app.api.routes.product_catalog import get_product_variants
from app.core import i18n
from app.core.errors import AppError
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductCreate,
    ProductUpdate,
)
from app.features.product.models.variant_option import VariantOptionPublic
from app.features.user.models.user import User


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


async def _option(
    session: AsyncSession,
    admin: User,
    name: str,
    values: list[str],
    *,
    is_color: bool = False,
) -> VariantOptionPublic:
    option = await create_variant_option(
        payload=VariantOptionWrite(name=name, is_color=is_color),
        session=session,
        _current_user=await _fresh(session, admin),
    )
    for value in values:
        option = await create_variant_option_value(
            option_id=option.id,
            payload=VariantOptionValueWrite(value=value),
            session=session,
            _current_user=await _fresh(session, admin),
        )
    return option


async def _parent(session: AsyncSession, admin: User, name: str) -> uuid.UUID:
    parent = await admin_create_product(
        session=session,
        current_user=await _fresh(session, admin),
        payload=ProductCreate(
            name=name, pricing_mode=PricingMode.FIXED, base_price=Decimal("1000")
        ),
    )
    return parent.id


async def _variant(
    session: AsyncSession,
    admin: User,
    parent_id: uuid.UUID,
    options: dict[str, str],
    name: str | None = None,
) -> uuid.UUID:
    variant = await admin_create_variant(
        session=session,
        current_user=await _fresh(session, admin),
        product_id=parent_id,
        payload=VariantCreateRequest(options=options, name=name),
    )
    return variant.id


async def _product(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await session.get(Product, product_id)
    assert product is not None
    await session.refresh(product)
    return product


@pytest.mark.asyncio
async def test_a_variant_takes_the_referentials_spelling_and_order(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    await _option(db_session, admin, "Couleur", ["Noir", "Blanc"], is_color=True)
    await _option(db_session, admin, "Taille", ["S", "M"])
    parent_id = await _parent(db_session, admin, "Tee")

    variant_id = await _variant(
        db_session, admin, parent_id, {" taille ": "m", "COULEUR": "noir"}
    )
    variant = await _product(db_session, variant_id)
    assert variant.variant_options == {"Couleur": "Noir", "Taille": "M"}
    assert list(variant.variant_options) == ["Couleur", "Taille"]

    # Free text outside the referential is refused, with what to add.
    with pytest.raises(AppError) as unknown_option:
        await _variant(db_session, admin, parent_id, {"Matière": "Coton"})
    assert unknown_option.value.code == "product.variant.option_unknown"
    assert unknown_option.value.details == {"name": "Matière"}
    with pytest.raises(AppError) as unknown_value:
        await _variant(db_session, admin, parent_id, {"Couleur": "Vert"})
    assert unknown_value.value.code == "product.variant.value_unknown"
    assert unknown_value.value.details == {"name": "Couleur", "value": "Vert"}

    # Another spelling of the same options is the same variant.
    with pytest.raises(AppError) as duplicate:
        await _variant(db_session, admin, parent_id, {"taille": "M", "couleur": "NOIR"})
    assert duplicate.value.code == "product.variant.duplicate"


@pytest.mark.asyncio
async def test_editing_a_variants_options_recomposes_its_name(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    await _option(db_session, admin, "Taille", ["S", "M", "L"])
    parent_id = await _parent(db_session, admin, "Tee")
    small_id = await _variant(db_session, admin, parent_id, {"Taille": "S"})
    await _variant(db_session, admin, parent_id, {"Taille": "M"})
    composed = (await _product(db_session, small_id)).name

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=small_id,
        payload=ProductUpdate(variant_options={"taille": "l"}),
    )
    small = await _product(db_session, small_id)
    assert small.variant_options == {"Taille": "L"}
    assert small.name != composed and small.name.endswith("L")

    with pytest.raises(AppError) as duplicate:
        await admin_update_product(
            session=db_session,
            current_user=await _fresh(db_session, admin),
            product_id=small_id,
            payload=ProductUpdate(variant_options={"Taille": "M"}),
        )
    assert duplicate.value.code == "product.variant.duplicate"


@pytest.mark.asyncio
async def test_renaming_an_option_or_a_value_rewrites_the_variants(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    option = await _option(db_session, admin, "Couleur", ["Noir", "Blanc"])
    noir = next(v for v in option.values if v.value == "Noir")
    parent_id = await _parent(db_session, admin, "Tee")
    composed_id = await _variant(db_session, admin, parent_id, {"Couleur": "Noir"})
    named_id = await _variant(
        db_session, admin, parent_id, {"Couleur": "Blanc"}, name="Tee édition neige"
    )

    await update_variant_option_value(
        option_id=option.id,
        value_id=noir.id,
        payload=VariantOptionValueUpdate(value="Noir mat"),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    renamed = await update_variant_option(
        option_id=option.id,
        payload=VariantOptionUpdate(name="Coloris"),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    assert renamed.name == "Coloris"
    assert {v.value: v.usage for v in renamed.values} == {"Noir mat": 1, "Blanc": 1}

    composed = await _product(db_session, composed_id)
    assert composed.variant_options == {"Coloris": "Noir mat"}
    assert composed.name.endswith("Noir mat")
    named = await _product(db_session, named_id)
    assert named.variant_options == {"Coloris": "Blanc"}
    # A name the operator wrote is theirs.
    assert named.name == "Tee édition neige"

    with pytest.raises(AppError) as conflict:
        await create_variant_option(
            payload=VariantOptionWrite(name="coloris"),
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert conflict.value.code == "variant_option.name.conflict"


@pytest.mark.asyncio
async def test_merging_spellings_migrates_the_variants(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    target = await _option(db_session, admin, "Couleur", ["Noir"])
    source = await _option(db_session, admin, "Couleurs", ["noir ", "Rouge"])
    parent_id = await _parent(db_session, admin, "Tee")
    other_id = await _parent(db_session, admin, "Sweat")
    black_id = await _variant(db_session, admin, parent_id, {"Couleurs": "noir"})
    red_id = await _variant(db_session, admin, parent_id, {"Couleurs": "Rouge"})
    sweat_id = await _variant(db_session, admin, other_id, {"Couleur": "Noir"})

    result = await merge_variant_option(
        option_id=source.id,
        payload=VariantOptionMergeBody(target_id=target.id),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    assert result.rewritten_variants == 2
    assert [v.value for v in result.target.values] == ["Noir", "Rouge"]
    assert (await _product(db_session, black_id)).variant_options == {"Couleur": "Noir"}
    assert (await _product(db_session, red_id)).variant_options == {"Couleur": "Rouge"}
    assert (await _product(db_session, sweat_id)).variant_options == {"Couleur": "Noir"}
    listed = await list_variant_options(
        session=db_session, _current_user=await _fresh(db_session, admin)
    )
    assert [o.name for o in listed.data] == ["Couleur"]
    assert listed.data[0].usage == 3


@pytest.mark.asyncio
async def test_a_merge_that_would_make_two_variants_alike_changes_nothing(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    option = await _option(db_session, admin, "Couleur", ["Noir", "Anthracite"])
    by_value = {v.value: v.id for v in option.values}
    parent_id = await _parent(db_session, admin, "Tee")
    black_id = await _variant(db_session, admin, parent_id, {"Couleur": "Noir"})
    grey_id = await _variant(db_session, admin, parent_id, {"Couleur": "Anthracite"})

    with pytest.raises(AppError) as conflict:
        await merge_variant_option_value(
            option_id=option.id,
            value_id=by_value["Anthracite"],
            payload=VariantOptionMergeBody(target_id=by_value["Noir"]),
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert conflict.value.code == "variant_option.merge.conflict"
    await db_session.rollback()
    assert (await _product(db_session, grey_id)).variant_options == {
        "Couleur": "Anthracite"
    }
    assert (await _product(db_session, black_id)).variant_options == {"Couleur": "Noir"}

    with pytest.raises(AppError) as same:
        await merge_variant_option_value(
            option_id=option.id,
            value_id=by_value["Noir"],
            payload=VariantOptionMergeBody(target_id=by_value["Noir"]),
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert same.value.code == "variant_option.merge.same"


@pytest.mark.asyncio
async def test_an_option_or_a_value_in_use_cannot_be_deleted(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    option = await _option(db_session, admin, "Taille", ["S", "XXL"])
    by_value = {v.value: v.id for v in option.values}
    parent_id = await _parent(db_session, admin, "Tee")
    await _variant(db_session, admin, parent_id, {"Taille": "S"})

    with pytest.raises(AppError) as option_used:
        await delete_variant_option(
            option_id=option.id,
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert option_used.value.code == "variant_option.in_use"
    assert option_used.value.details == {"count": 1}
    with pytest.raises(AppError) as value_used:
        await delete_variant_option_value(
            option_id=option.id,
            value_id=by_value["S"],
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert value_used.value.code == "variant_option.value.in_use"

    await delete_variant_option_value(
        option_id=option.id,
        value_id=by_value["XXL"],
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    listed = await list_variant_options(
        session=db_session, _current_user=await _fresh(db_session, admin)
    )
    assert [v.value for v in listed.data[0].values] == ["S"]


@pytest.mark.asyncio
async def test_the_product_page_reads_the_referential(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    size = await _option(db_session, admin, "Taille", ["S", "M"])
    colour = await _option(db_session, admin, "Couleur", ["Noir"], is_color=True)
    await update_variant_option(
        option_id=colour.id,
        payload=VariantOptionUpdate(translations={"en": {"name": "Colour"}}),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    await update_variant_option_value(
        option_id=colour.id,
        value_id=colour.values[0].id,
        payload=VariantOptionValueUpdate(
            swatch="#1a1a1a", translations={"en": {"value": "Black"}}
        ),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    # Colour first, then size, whatever order the variants were typed in.
    await order_variant_options(
        payload=VariantOptionOrderBody(ids=[colour.id, size.id]),
        session=db_session,
        current_user=await _fresh(db_session, admin),
    )
    parent_id = await _parent(db_session, admin, "Tee")
    await _variant(db_session, admin, parent_id, {"Taille": "M", "Couleur": "Noir"})
    await _variant(db_session, admin, parent_id, {"Taille": "S", "Couleur": "Noir"})

    token = i18n.set_request_locale("en")
    try:
        response = await get_product_variants(
            session=db_session, product_id=parent_id, current_user=None
        )
    finally:
        i18n.reset_request_locale(token)
    assert response.axes == ["Couleur", "Taille"]
    first, second = response.options
    assert (first.key, first.label, first.is_color) == ("Couleur", "Colour", True)
    assert [(v.value, v.label, v.swatch) for v in first.values] == [
        ("Noir", "Black", "#1A1A1A")
    ]
    assert (second.key, second.label) == ("Taille", "Taille")
    # The referential's order (S before M), not the order of creation.
    assert [v.value for v in second.values] == ["S", "M"]
    assert all(v.swatch is None for v in second.values)


@pytest.mark.asyncio
async def test_the_name_sent_back_unchanged_still_follows_the_options(
    db_session: AsyncSession,
) -> None:
    """The variant form sends its name with every save: unchanged, it is no
    edit, and a composed name follows the new options."""
    admin = await _admin(db_session)
    await _option(db_session, admin, "Taille", ["M", "L"])
    parent_id = await _parent(db_session, admin, "Tee")
    variant_id = await _variant(db_session, admin, parent_id, {"Taille": "M"})
    shown = (await _product(db_session, variant_id)).name

    await admin_update_product(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=variant_id,
        payload=ProductUpdate(name=shown, variant_options={"Taille": "L"}),
    )
    assert (await _product(db_session, variant_id)).name == "Tee — L"


@pytest.mark.asyncio
async def test_a_duplicate_elsewhere_does_not_block_a_rename(
    db_session: AsyncSession,
) -> None:
    """Two alike variants left by older data on one product do not stop the
    referential's renames of the others; a clash the rename makes does."""
    admin = await _admin(db_session)
    option = await _option(db_session, admin, "Taille", ["S", "M", "L"])
    by_value = {v.value: v.id for v in option.values}
    old_id = await _parent(db_session, admin, "Ancien")
    for _ in range(2):
        db_session.add(
            Product(
                name="Ancien — S",
                parent_product_id=old_id,
                variant_options={"Taille": "S"},
                base_price=Decimal("1000"),
            )
        )
    await db_session.commit()
    parent_id = await _parent(db_session, admin, "Tee")
    medium_id = await _variant(db_session, admin, parent_id, {"Taille": "M"})
    await _variant(db_session, admin, parent_id, {"Taille": "L"})

    await update_variant_option_value(
        option_id=option.id,
        value_id=by_value["M"],
        payload=VariantOptionValueUpdate(value="Medium"),
        session=db_session,
        _current_user=await _fresh(db_session, admin),
    )
    assert (await _product(db_session, medium_id)).variant_options == {
        "Taille": "Medium"
    }

    with pytest.raises(AppError) as conflict:
        await merge_variant_option_value(
            option_id=option.id,
            value_id=by_value["L"],
            payload=VariantOptionMergeBody(target_id=by_value["M"]),
            session=db_session,
            _current_user=await _fresh(db_session, admin),
        )
    assert conflict.value.code == "variant_option.merge.conflict"
    assert conflict.value.details == {"product_id": str(parent_id)}
