"""Where the media-library images are used.

One list of places, read two ways: :func:`media_uses` tells where one image
is used (the library's « utilisée par… » panel, the delete guard), and
:func:`used_media_ids` every image in use at all (the « non utilisées »
filter). An image is used by an id column (``media_id``…) or by its URL
(``…/media/{id}/960.webp``) in a field or a rich text, in any language.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Text, cast
from sqlmodel import SQLModel, col, func, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.features.blog.models import BlogPost
from app.features.content.models import ContentPage, HomepageBlock, HomepageBlockItem
from app.features.media.branding import ICON_SETTING, LOGO_SETTING
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.pack import Pack
from app.features.product.models.product import Product

#: ``…/media/<uuid>/<width>.webp`` in a URL or a rich text.
_MEDIA_URL = re.compile(r"/media/([0-9a-fA-F-]{36})/")
_ANY_MEDIA = "%/media/%"
#: The shop's logo and icon, kept as system settings (``media/branding``).
_BRANDING = (("logo", LOGO_SETTING), ("icon", ICON_SETTING))


class MediaUse(SQLModel):
    """One place an image is used. ``kind`` is a code the back office
    translates (homepage, brand, pack, product, category, page, blog, logo,
    icon);
    ``name`` the record's own name, ``count`` how many records (products)."""

    kind: str
    name: str | None = None
    count: int = 1


async def _branding_id(session: AsyncSession, setting: str) -> uuid.UUID | None:
    raw = await runtime_settings.get(setting, session)
    try:
        return uuid.UUID(str(raw)) if raw else None
    except (TypeError, ValueError):
        return None


async def media_uses(session: AsyncSession, asset_id: uuid.UUID) -> list[MediaUse]:
    """Where one image is still used."""
    pattern = f"%/media/{asset_id}/%"
    uses: list[MediaUse] = []
    blocks = (
        await session.exec(
            select(HomepageBlock.title).where(
                or_(
                    col(HomepageBlock.media_id) == asset_id,
                    col(HomepageBlock.image_url).like(pattern),
                    col(HomepageBlock.body_html).like(pattern),
                    cast(col(HomepageBlock.translations), Text).like(pattern),
                )
            )
        )
    ).all()
    uses += [MediaUse(kind="homepage", name=title) for title in blocks]
    # The tiles of a homepage section (reassurance, brand strip, free block).
    tiles = (
        await session.exec(
            select(HomepageBlock.title)
            .join(
                HomepageBlockItem, col(HomepageBlockItem.block_id) == HomepageBlock.id
            )
            .where(col(HomepageBlockItem.media_id) == asset_id)
            .distinct()
        )
    ).all()
    uses += [
        MediaUse(kind="homepage", name=title) for title in tiles if title not in blocks
    ]
    brands = (
        await session.exec(
            select(Brand.name).where(
                or_(
                    col(Brand.media_id) == asset_id,
                    col(Brand.hero_media_id) == asset_id,
                    col(Brand.long_description).like(pattern),
                    cast(col(Brand.translations), Text).like(pattern),
                )
            )
        )
    ).all()
    uses += [MediaUse(kind="brand", name=name) for name in brands]
    packs = (
        await session.exec(
            select(Pack.name).where(
                or_(
                    col(Pack.media_id) == asset_id,
                    col(Pack.description).like(pattern),
                    cast(col(Pack.translations), Text).like(pattern),
                )
            )
        )
    ).all()
    uses += [MediaUse(kind="pack", name=name) for name in packs]
    products = (
        await session.exec(
            select(func.count())
            .select_from(Product)
            .where(
                or_(
                    col(Product.image_url).like(pattern),
                    cast(col(Product.gallery_urls), Text).like(pattern),
                    col(Product.long_description).like(pattern),
                    cast(col(Product.translations), Text).like(pattern),
                )
            )
        )
    ).one()
    if products:
        uses.append(MediaUse(kind="product", count=products))
    categories = (
        await session.exec(
            select(Category.name).where(col(Category.image_url).like(pattern))
        )
    ).all()
    uses += [MediaUse(kind="category", name=name) for name in categories]
    pages = (
        await session.exec(
            select(ContentPage.slug).where(
                or_(
                    col(ContentPage.body_html).like(pattern),
                    cast(col(ContentPage.translations), Text).like(pattern),
                )
            )
        )
    ).all()
    uses += [MediaUse(kind="page", name=slug) for slug in pages]
    posts = (
        await session.exec(
            select(BlogPost.title).where(
                or_(
                    col(BlogPost.cover_media_id) == asset_id,
                    col(BlogPost.body_html).like(pattern),
                    cast(col(BlogPost.translations), Text).like(pattern),
                )
            )
        )
    ).all()
    uses += [MediaUse(kind="blog", name=title) for title in posts]
    for kind, setting in _BRANDING:
        if await _branding_id(session, setting) == asset_id:
            uses.append(MediaUse(kind=kind))
    return uses


#: The French labels of the delete refusal's ``usages`` (kept for the API's
#: existing clients; the back office reads ``uses``).
_LABELS = {
    "homepage": "Accueil : {name}",
    "brand": "Marque : {name}",
    "pack": "Configuration : {name}",
    "product": "{count} produit(s)",
    "category": "Catégorie : {name}",
    "page": "Page : {name}",
    "blog": "Article : {name}",
    "logo": "Logo de la boutique",
    "icon": "Icône de la boutique",
}


def use_labels(uses: Iterable[MediaUse]) -> list[str]:
    return [_LABELS[u.kind].format(name=u.name, count=u.count) for u in uses]


def _ids_in(values: Iterable[Any]) -> set[uuid.UUID]:
    found: set[uuid.UUID] = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, uuid.UUID):
            found.add(value)
            continue
        for match in _MEDIA_URL.finditer(str(value)):
            try:
                found.add(uuid.UUID(match.group(1)))
            except ValueError:
                continue
    return found


async def used_media_ids(session: AsyncSession) -> set[uuid.UUID]:
    """Every image some record uses (the places :func:`media_uses` reads)."""
    columns: list[Any] = [
        select(HomepageBlock.media_id),
        select(HomepageBlock.image_url).where(
            col(HomepageBlock.image_url).like(_ANY_MEDIA)
        ),
        select(HomepageBlock.body_html).where(
            col(HomepageBlock.body_html).like(_ANY_MEDIA)
        ),
        select(cast(col(HomepageBlock.translations), Text)).where(
            cast(col(HomepageBlock.translations), Text).like(_ANY_MEDIA)
        ),
        select(HomepageBlockItem.media_id),
        select(Brand.media_id),
        select(Brand.hero_media_id),
        select(Brand.long_description).where(
            col(Brand.long_description).like(_ANY_MEDIA)
        ),
        select(cast(col(Brand.translations), Text)).where(
            cast(col(Brand.translations), Text).like(_ANY_MEDIA)
        ),
        select(Pack.media_id),
        select(Pack.description).where(col(Pack.description).like(_ANY_MEDIA)),
        select(cast(col(Pack.translations), Text)).where(
            cast(col(Pack.translations), Text).like(_ANY_MEDIA)
        ),
        select(Product.image_url).where(col(Product.image_url).like(_ANY_MEDIA)),
        select(cast(col(Product.gallery_urls), Text)).where(
            cast(col(Product.gallery_urls), Text).like(_ANY_MEDIA)
        ),
        select(Product.long_description).where(
            col(Product.long_description).like(_ANY_MEDIA)
        ),
        select(cast(col(Product.translations), Text)).where(
            cast(col(Product.translations), Text).like(_ANY_MEDIA)
        ),
        select(Category.image_url).where(col(Category.image_url).like(_ANY_MEDIA)),
        select(ContentPage.body_html).where(
            col(ContentPage.body_html).like(_ANY_MEDIA)
        ),
        select(cast(col(ContentPage.translations), Text)).where(
            cast(col(ContentPage.translations), Text).like(_ANY_MEDIA)
        ),
        select(BlogPost.cover_media_id),
        select(BlogPost.body_html).where(col(BlogPost.body_html).like(_ANY_MEDIA)),
        select(cast(col(BlogPost.translations), Text)).where(
            cast(col(BlogPost.translations), Text).like(_ANY_MEDIA)
        ),
    ]
    used: set[uuid.UUID] = set()
    for statement in columns:
        used |= _ids_in((await session.exec(statement)).all())
    for _kind, setting in _BRANDING:
        if (branding_id := await _branding_id(session, setting)) is not None:
            used.add(branding_id)
    return used


__all__ = ["MediaUse", "media_uses", "use_labels", "used_media_ids"]
