"""Integration tests (real DB): the HTML written in the back-office is cleaned
at save time (lot 0 of the blog) — content pages, brand sheets,
configurations and homepage rich text blocks, translations included. A
script, an event handler and a ``javascript:`` link go; media images stay."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import brand_pages
from app.api.routes import packs as pack_routes
from app.api.routes.content_pages import upsert_page
from app.api.routes.homepage import create_block, replace_block
from app.core.errors import AppError
from app.features.content.crud import crud_content_page
from app.features.content.models import (
    ContentPageWrite,
    HomepageBlock,
    HomepageBlockWrite,
)
from app.features.product.models.brand import Brand
from app.features.product.models.pack import Pack
from app.features.user.models.user import User
from app.tests.integration.test_media_and_homepage import _admin, _fresh, _request

pytestmark = pytest.mark.asyncio

IMAGE = (
    '<img src="http://testserver/media/0f1e2d3c/1280.webp" '
    'srcset="http://testserver/media/0f1e2d3c/320.webp 320w, '
    'http://testserver/media/0f1e2d3c/640.webp 640w" '
    'sizes="(max-width: 767px) 100vw, 720px" width="1280" height="960" '
    'alt="Baie" loading="lazy">'
)
DIRTY = (
    '<p onclick="steal()">Bonjour<script>alert(1)</script> '
    '<a href="javascript:alert(1)">piège</a> '
    '<a href="https://a.test" target="_blank">ailleurs</a></p>' + IMAGE
)
CLEAN = (
    "<p>Bonjour "
    "<a>piège</a> "
    '<a href="https://a.test" target="_blank" rel="noopener noreferrer">ailleurs</a>'
    "</p>" + IMAGE
)
DIRTY_EN = '<p onmouseover="x()">Hello<script>x()</script></p>' + IMAGE
CLEAN_EN = "<p>Hello</p>" + IMAGE


class _Request:
    headers: dict[str, str] = {}
    client = SimpleNamespace(host="10.0.0.4")

    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


async def test_a_content_page_is_cleaned(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    await upsert_page(
        "comment-ca-marche",
        ContentPageWrite(
            title="Comment ça marche",
            body_html=DIRTY,
            translations={"en": {"title": "How it works", "body_html": DIRTY_EN}},
        ),
        db_session,
        cast(User, SimpleNamespace(id=admin.id)),
    )
    page = await crud_content_page.get_by_slug(db_session, "comment-ca-marche")
    assert page is not None
    assert page.body_html == CLEAN
    assert page.translations["en"]["body_html"] == CLEAN_EN
    assert page.translations["en"]["title"] == "How it works"


async def test_a_brand_long_text_is_cleaned(db_session: AsyncSession) -> None:
    created = await brand_pages.admin_create_brand(
        brand_pages.BrandWrite(
            name="Synology",
            long_description=DIRTY,
            translations={"en": {"long_description": DIRTY_EN}},
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    brand = await db_session.get(Brand, created.id)
    assert brand is not None
    await db_session.refresh(brand)
    assert brand.long_description == CLEAN
    assert brand.translations["en"]["long_description"] == CLEAN_EN


async def test_a_configuration_description_is_cleaned(db_session: AsyncSession) -> None:
    created = await pack_routes.admin_create_pack(
        pack_routes.PackWrite(
            name="Poste de travail",
            description=DIRTY,
            translations={"en": {"name": "Workstation", "description": DIRTY_EN}},
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    pack = await db_session.get(Pack, created.id)
    assert pack is not None
    await db_session.refresh(pack)
    assert pack.description == CLEAN
    assert pack.translations["en"]["description"] == CLEAN_EN
    assert pack.translations["en"]["name"] == "Workstation"


async def test_a_homepage_rich_text_is_cleaned(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    body: dict[str, Any] = {
        "kind": "rich_text",
        "title": "À propos",
        "body_html": DIRTY,
        "translations": {"en": {"body_html": DIRTY_EN}},
    }
    created = await create_block(
        HomepageBlockWrite.model_validate(body),
        _request(),
        db_session,
        await _fresh(db_session, admin),
    )
    block = await db_session.get(HomepageBlock, created.id)
    assert block is not None
    await db_session.refresh(block)
    assert block.body_html == CLEAN
    assert block.translations["en"]["body_html"] == CLEAN_EN

    # The update path cleans too.
    await replace_block(
        created.id,
        HomepageBlockWrite.model_validate(
            {**body, "body_html": '<p>v2</p><a href="javascript:x">y</a>'}
        ),
        _request(),
        db_session,
        await _fresh(db_session, admin),
    )
    await db_session.refresh(block)
    assert block.body_html == "<p>v2</p><a>y</a>"

    # Nothing left once cleaned: the text is required.
    with pytest.raises(AppError) as empty:
        await create_block(
            HomepageBlockWrite.model_validate(
                {**body, "body_html": "<script>alert(1)</script>"}
            ),
            _request(),
            db_session,
            await _fresh(db_session, admin),
        )
    assert empty.value.code == "homepage.body"


LEGACY_EN = '<p>Hi <span style="color:red">old</span></p>'


async def test_cleaning_a_stale_translation_does_not_mark_it_up_to_date(
    db_session: AsyncSession,
) -> None:
    """A translation stored before the cleaning, with markup it now removes,
    and stale (its ``_source`` is old): saving the page without touching it
    cleans its text but keeps it stale; only an edit refreshes it."""
    admin = await _admin(db_session)
    user = cast(User, SimpleNamespace(id=admin.id))
    await upsert_page(
        "livraison",
        ContentPageWrite(title="Livraison", body_html="<p>Texte</p>"),
        db_session,
        user,
    )
    page = await crud_content_page.get_by_slug(db_session, "livraison")
    assert page is not None
    page.translations = {
        "en": {"title": "Delivery", "body_html": LEGACY_EN, "_source": "old"}
    }
    db_session.add(page)
    await db_session.commit()

    body = ContentPageWrite(
        title="Livraison",
        body_html="<p>Texte revu</p>",
        translations={"en": {"title": "Delivery", "body_html": LEGACY_EN}},
    )
    await upsert_page("livraison", body, db_session, user)
    await db_session.refresh(page)
    assert page.translations["en"]["body_html"] == "<p>Hi old</p>"
    assert page.translations["en"]["_source"] == "old"

    # A real edit of the English text refreshes it.
    await upsert_page(
        "livraison",
        ContentPageWrite(
            title="Livraison",
            body_html="<p>Texte revu</p>",
            translations={"en": {"title": "Delivery", "body_html": "<p>New</p>"}},
        ),
        db_session,
        user,
    )
    await db_session.refresh(page)
    assert page.translations["en"]["_source"] != "old"


async def test_cleaning_a_stale_configuration_translation_keeps_it_stale(
    db_session: AsyncSession,
) -> None:
    created = await pack_routes.admin_create_pack(
        pack_routes.PackWrite(name="Poste", description="<p>FR</p>"),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    pack = await db_session.get(Pack, created.id)
    assert pack is not None
    pack.translations = {
        "en": {"name": "Desk", "description": LEGACY_EN, "_source": "old"}
    }
    db_session.add(pack)
    await db_session.commit()
    await pack_routes.admin_update_pack(
        created.id,
        pack_routes.PackWrite(
            name="Poste",
            description="<p>FR revu</p>",
            translations={"en": {"name": "Desk", "description": LEGACY_EN}},
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    await db_session.refresh(pack)
    assert pack.translations["en"]["description"] == "<p>Hi old</p>"
    assert pack.translations["en"]["_source"] == "old"


async def test_cleaning_a_stale_brand_translation_keeps_it_stale(
    db_session: AsyncSession,
) -> None:
    created = await brand_pages.admin_create_brand(
        brand_pages.BrandWrite(name="QNAP", long_description="<p>FR</p>"),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    brand = await db_session.get(Brand, created.id)
    assert brand is not None
    brand.translations = {"en": {"long_description": LEGACY_EN, "_source": "old"}}
    db_session.add(brand)
    await db_session.commit()
    await brand_pages.admin_update_brand(
        created.id,
        brand_pages.BrandWrite(
            name="QNAP",
            long_description="<p>FR revu</p>",
            translations={"en": {"long_description": LEGACY_EN}},
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        None,  # type: ignore[arg-type]
    )
    await db_session.refresh(brand)
    assert brand.translations["en"]["long_description"] == "<p>Hi old</p>"
    assert brand.translations["en"]["_source"] == "old"
