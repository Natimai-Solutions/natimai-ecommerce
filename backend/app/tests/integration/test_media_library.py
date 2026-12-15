"""The media library's search, filters, pages and bulk delete (12/2026), on a
real database with local storage in a temp dir."""

from __future__ import annotations

import datetime
import io
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import UploadFile
from PIL import Image
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.requests import Request

from app.api.pagination import Pagination
from app.api.routes.media import (
    MediaBulkDelete,
    delete_many_media,
    get_media_uses,
    list_media,
    update_media,
    upload_media,
)
from app.core import runtime_settings
from app.core.config import settings
from app.features.attachment.storage.factory import reset_file_storage_cache
from app.features.content.models import HomepageBlock
from app.features.media.branding import ICON_SETTING, LOGO_SETTING
from app.features.media.models import MediaAsset, MediaAssetUpdate
from app.features.product.models.category import Category
from app.features.product.models.product import Product
from app.features.user.models.user import User
from app.tests.factories import make_admin


@pytest.fixture(autouse=True)
def local_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(settings, "FILE_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "FILE_STORAGE_LOCAL_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "MEDIA_PUBLIC_BASE_URL", "https://api.exemple.pf")
    reset_file_storage_cache()
    yield tmp_path
    reset_file_storage_cache()


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "/",
            "headers": [],
            "query_string": b"",
        }
    )


def _jpeg(name: str, size: tuple[int, int] = (640, 480)) -> UploadFile:
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 60, 90)).save(buffer, format="JPEG")
    buffer.seek(0)
    return UploadFile(file=buffer, filename=name)


async def _fresh(db_session: AsyncSession, user: User) -> User:
    await db_session.refresh(user)
    return user


async def _admin(db_session: AsyncSession) -> User:
    admin = await make_admin(db_session)
    await db_session.commit()
    await db_session.refresh(admin)  # expired by the commit
    return admin


async def _upload(
    db_session: AsyncSession,
    admin: User,
    name: str,
    *,
    kind: str = "product",
    alt: str | None = None,
    size: tuple[int, int] = (640, 480),
) -> uuid.UUID:
    asset = await upload_media(
        _request(),
        db_session,
        await _fresh(db_session, admin),
        file=_jpeg(name, size),
        kind=kind,
        alt=alt,
    )
    return asset.id


async def _ids(
    db_session: AsyncSession, admin: User, **params: object
) -> list[uuid.UUID]:
    page = await list_media(
        _request(),
        db_session,
        await _fresh(db_session, admin),
        Pagination(skip=0, limit=60),
        **params,  # type: ignore[arg-type]
    )
    return [a.id for a in page.data]


@pytest.mark.asyncio
async def test_search_matches_file_names_and_alt_texts_in_every_language(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    sofa = await _upload(db_session, admin, "canape_bleu.jpg")
    lamp = await _upload(db_session, admin, "IMG_0042.jpg", alt="Lampe de chevet")
    desk = await _upload(db_session, admin, "IMG_0043.jpg", alt="Bureau")
    await update_media(
        desk,
        MediaAssetUpdate(translations={"en": {"alt": "Standing desk"}}),
        _request(),
        db_session,
        await _fresh(db_session, admin),
    )

    assert await _ids(db_session, admin, q="CANAPE") == [sofa]
    assert await _ids(db_session, admin, q="  lampe   de ") == [lamp]
    assert await _ids(db_session, admin, q="standing") == [desk]
    assert set(await _ids(db_session, admin, q="img_004")) == {lamp, desk}
    # « % » and « _ » are letters, not wildcards.
    assert await _ids(db_session, admin, q="%") == []
    assert await _ids(db_session, admin, q="canape_") == [sofa]


@pytest.mark.asyncio
async def test_pages_sorts_and_dates(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    first = await _upload(db_session, admin, "b.jpg", size=(320, 240))
    second = await _upload(db_session, admin, "a.jpg", size=(1200, 900))
    third = await _upload(db_session, admin, "c.jpg", size=(640, 480))
    old = await db_session.get(MediaAsset, first)
    assert old is not None
    old.created_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=60)
    db_session.add(old)
    await db_session.commit()

    page = await list_media(
        _request(), db_session, await _fresh(db_session, admin), Pagination(0, 2)
    )
    assert page.count == 3
    assert [a.id for a in page.data] == [third, second]
    rest = await list_media(
        _request(), db_session, await _fresh(db_session, admin), Pagination(2, 2)
    )
    assert [a.id for a in rest.data] == [first] and rest.count == 3

    assert await _ids(db_session, admin, sort="oldest") == [first, second, third]
    assert await _ids(db_session, admin, sort="name") == [second, first, third]
    assert (await _ids(db_session, admin, sort="largest"))[0] == second
    since = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=30)
    assert set(await _ids(db_session, admin, since=since)) == {second, third}


@pytest.mark.asyncio
async def test_unused_images_and_where_an_image_is_used(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    on_category = await _upload(db_session, admin, "cat.jpg", kind="category")
    in_gallery = await _upload(db_session, admin, "gal.jpg")
    unused = await _upload(db_session, admin, "free.jpg")
    urls = {
        a.id: a.url
        for a in (
            await list_media(
                _request(),
                db_session,
                await _fresh(db_session, admin),
                Pagination(skip=0, limit=60),
            )
        ).data
    }
    category = Category(
        name=f"Écrans {uuid.uuid4().hex[:4]}", image_url=urls[on_category]
    )
    db_session.add_all(
        [
            category,
            Product(name="Galerie 1", gallery_urls=[urls[in_gallery]]),
            Product(name="Galerie 2", image_url=urls[in_gallery]),
        ]
    )
    category_name = category.name
    await db_session.commit()

    assert await _ids(db_session, admin, unused=True) == [unused]
    assert await _ids(db_session, admin, unused=True, kind="category") == []

    uses = await get_media_uses(in_gallery, db_session, await _fresh(db_session, admin))
    assert [(u.kind, u.count) for u in uses] == [("product", 2)]
    uses = await get_media_uses(
        on_category, db_session, await _fresh(db_session, admin)
    )
    assert [(u.kind, u.name) for u in uses] == [("category", category_name)]
    assert (
        await get_media_uses(unused, db_session, await _fresh(db_session, admin)) == []
    )


@pytest.mark.asyncio
async def test_bulk_delete_keeps_the_images_in_use(
    db_session: AsyncSession, local_storage: Path
) -> None:
    admin = await _admin(db_session)
    used = await _upload(db_session, admin, "used.jpg")
    free_1 = await _upload(db_session, admin, "free1.jpg")
    free_2 = await _upload(db_session, admin, "free2.jpg")
    url = next(
        a.url
        for a in (
            await list_media(
                _request(),
                db_session,
                await _fresh(db_session, admin),
                Pagination(skip=0, limit=60),
            )
        ).data
        if a.id == used
    )
    db_session.add(Product(name="Fiche", image_url=url))
    await db_session.commit()

    result = await delete_many_media(
        MediaBulkDelete(ids=[used, free_1, free_2, free_1, uuid.uuid4()]),
        db_session,
        await _fresh(db_session, admin),
    )
    assert result.deleted == [free_1, free_2]
    assert [(r.id, [u.kind for u in r.uses]) for r in result.in_use] == [
        (used, ["product"])
    ]
    assert await _ids(db_session, admin) == [used]
    # The deleted images' files are gone, the kept one's stay.
    stored = {p.parent.name for p in local_storage.rglob("*.webp")}
    assert stored == {str(used)}


@pytest.mark.asyncio
async def test_rich_texts_and_the_shop_logo_count_as_uses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await _admin(db_session)
    in_description = await _upload(db_session, admin, "desc.jpg")
    in_section = await _upload(db_session, admin, "section.jpg", kind="homepage")
    logo = await _upload(db_session, admin, "logo.jpg", kind="branding")
    unused = await _upload(db_session, admin, "free.jpg")
    urls = {
        a.id: a.url
        for a in (
            await list_media(
                _request(),
                db_session,
                await _fresh(db_session, admin),
                Pagination(skip=0, limit=60),
            )
        ).data
    }
    db_session.add_all(
        [
            Product(
                name="Fiche longue",
                translations={
                    "en": {"long_description": f'<img src="{urls[in_description]}">'}
                },
            ),
            HomepageBlock(
                kind="rich_text",
                title="Notre atelier",
                body_html=f'<p><img src="{urls[in_section]}"></p>',
            ),
        ]
    )
    await db_session.commit()
    settings_values = {LOGO_SETTING: str(logo), ICON_SETTING: None}

    async def fake_get(key: str, *_: object, **__: object) -> object:
        return settings_values.get(key)

    monkeypatch.setattr(runtime_settings, "get", fake_get)

    assert await _ids(db_session, admin, unused=True) == [unused]
    uses = await get_media_uses(
        in_description, db_session, await _fresh(db_session, admin)
    )
    assert [(u.kind, u.count) for u in uses] == [("product", 1)]
    uses = await get_media_uses(in_section, db_session, await _fresh(db_session, admin))
    assert [(u.kind, u.name) for u in uses] == [("homepage", "Notre atelier")]
    uses = await get_media_uses(logo, db_session, await _fresh(db_session, admin))
    assert [u.kind for u in uses] == ["logo"]
    result = await delete_many_media(
        MediaBulkDelete(ids=[logo, unused]),
        db_session,
        await _fresh(db_session, admin),
    )
    assert result.deleted == [unused]
