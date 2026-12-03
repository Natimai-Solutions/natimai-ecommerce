"""The homepage: a section's texts (title, subtitle, button, free text,
image alternative text, by kind of section) and the homepage's texts for
search engines (lot 6, step 2).

A section's facts: its kind, where its button leads (the category, brand,
configuration or product it names), the products, categories or brands it
lists, its dates. The SEO's: the shop's name, the titles of the published
sections, the main categories and brands. Never a price or a stock. Saved
through ``homepage_update`` (the admin's own save path).
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import HOMEPAGE_BLOCK_FIELDS
from app.features.ai_writing.adapters._text import SheetBuilder, TextAdapter
from app.features.ai_writing.facts import FactSheet
from app.features.ai_writing.images import EntityImage, from_media, from_url, gather
from app.features.ai_writing.registry import FieldSpec
from app.features.content.homepage_update import update_block_texts, update_seo_texts
from app.features.content.models import (
    HOMEPAGE_SEO_FIELDS,
    HomepageBlock,
    HomepageSeo,
)
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.pack import Pack
from app.features.product.models.product import Product
from app.features.user.models.user import User

#: Items of a section listed, at most.
ITEMS_MAX = 12
#: Categories, brands and section titles of the SEO sheet, at most.
SEO_LIST_MAX = 12

HOMEPAGE_BLOCK_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("title", 200, single_line=True),
    FieldSpec("subtitle", 500),
    FieldSpec("cta_label", 60, single_line=True),
    FieldSpec("body_html", 20000, html=True),
    FieldSpec("alt", 255, single_line=True),
)
HOMEPAGE_SEO_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("title", 70, single_line=True),
    FieldSpec("description", 170),
)
#: The fields each kind of section shows (the image's ``alt`` only when it
#: has an image).
KIND_FIELDS: dict[str, tuple[str, ...]] = {
    "hero": ("title", "subtitle", "cta_label", "alt"),
    "banner": ("title", "subtitle", "cta_label", "alt"),
    "announcement": ("title", "cta_label"),
    "rich_text": ("title", "body_html"),
}
OTHER_KIND_FIELDS: tuple[str, ...] = ("title", "subtitle")
#: How a kind of section reads.
KIND_LABELS: dict[str, str] = {
    "hero": "Grande bannière en tête de l'accueil",
    "banner": "Bannière",
    "announcement": "Annonce au-dessus de chaque page",
    "reassurance": "Bandeau de réassurance",
    "brand_strip": "Bande de marques",
    "rich_text": "Texte libre",
    "personal": "Section personnelle du client connecté",
    "categories": "Catégories",
    "featured": "Produits mis en avant",
    "popular": "Produits les plus vus",
    "collection": "Sélection de produits",
    "latest_articles": "Derniers articles du blog « Conseils »",
}


def block_fields(block: Any) -> tuple[str, ...]:
    fields = KIND_FIELDS.get(str(block.kind), OTHER_KIND_FIELDS)
    if "alt" in fields and not (block.media_id or block.image_url):
        fields = tuple(f for f in fields if f != "alt")
    return fields


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def _link_facts(session: AsyncSession, sheet: SheetBuilder, link: str) -> None:
    """Where the button leads, as names (never the address of another
    site: a domain would read as a contact)."""
    link = link.strip()
    if not link:
        return
    if not link.startswith("/"):
        sheet.add("Le bouton mène à", "un autre site")
        return
    parts = urlsplit(link)
    path = parts.path.rstrip("/")
    query = parse_qs(parts.query)
    cat = _uuid(next(iter(query.get("cat") or []), None))
    if path == "/catalogue" and cat is not None:
        category = await session.get(Category, cat)
        if category is not None:
            sheet.add(
                "Le bouton mène à la catégorie", category.display_name or category.name
            )
            return
    if path.startswith("/marque/"):
        slug = path.removeprefix("/marque/")
        brand = (
            await session.exec(select(Brand).where(col(Brand.slug) == slug))
        ).first()
        if brand is not None:
            sheet.add("Le bouton mène à la marque", brand.name)
            return
    if path.startswith("/configuration/"):
        slug = path.removeprefix("/configuration/")
        pack = (await session.exec(select(Pack).where(col(Pack.slug) == slug))).first()
        if pack is not None:
            sheet.add("Le bouton mène à la configuration", pack.name, source="admin")
            return
    if path.startswith("/produit/"):
        product_id = _uuid(path.removeprefix("/produit/").split("/")[0])
        product = await session.get(Product, product_id) if product_id else None
        if product is not None:
            sheet.add("Le bouton mène au produit", product.name)
            return
    sheet.add("Le bouton mène à la page du site", path or "/")


async def block_sheet(
    session: AsyncSession,
    block: HomepageBlock,
    current: dict[str, Any],
    *,
    human_facts: str | None = None,
) -> FactSheet:
    from app.features.content.homepage_collections import section_items

    sheet = SheetBuilder("homepage_block")
    kind = str(block.kind)
    sheet.add("Genre de section", KIND_LABELS.get(kind, kind), identity=True)
    await _link_facts(session, sheet, block.cta_link or "")
    brand_id = _uuid((block.config or {}).get("brand_id"))
    if brand_id is not None:
        brand = await session.get(Brand, brand_id)
        sheet.add("Marque de la section", brand.name if brand else None)
    for item in (await section_items(session, block.id))[:ITEMS_MAX]:
        if item.product_id is not None:
            product = await session.get(Product, item.product_id)
            if product is not None:
                sheet.add("Produit listé", product.name)
                sheet.linked.append(product.name)
        elif item.category_id is not None:
            category = await session.get(Category, item.category_id)
            if category is not None:
                sheet.add(
                    "Catégorie listée",
                    item.label or category.display_name or category.name,
                )
        elif item.brand_id is not None:
            brand = await session.get(Brand, item.brand_id)
            if brand is not None:
                sheet.add("Marque listée", brand.name)
    if block.starts_at is not None:
        sheet.add("Affichée à partir du", block.starts_at.strftime("%d/%m/%Y"))
    if block.ends_at is not None:
        sheet.add("Affichée jusqu'au", block.ends_at.strftime("%d/%m/%Y"))
    return sheet.build(current, human_facts=human_facts)


class HomepageBlockAdapter(TextAdapter):
    entity_type = "homepage_block"
    task = "homepage_copy"
    fields = HOMEPAGE_BLOCK_FIELD_SPECS
    translation_fields = HOMEPAGE_BLOCK_FIELDS
    translation_html = ("body_html",)
    not_found_code = "homepage.not_found"
    not_found_message = "Block not found."
    model = HomepageBlock
    subject = "a section of the shop's homepage"
    # Lot 6, step 3: the image's alternative text, from the image itself.
    alt_field = "alt"
    thin_code = "no_target"
    hints = {
        "title": "The section's title.",
        "subtitle": "One sentence under the title.",
        "cta_label": "The button's label, an action.",
        "body_html": "The text of a free-text section.",
        "alt": "The image's alternative text, from the facts only.",
    }

    async def load(self, session: AsyncSession, entity_id: Any) -> Any | None:
        block = await session.get(HomepageBlock, entity_id)
        return block if block is not None and block.is_active else None

    def entity_fields(self, entity: Any) -> tuple[str, ...]:
        return block_fields(entity)

    def images(self, entity: Any) -> list[EntityImage]:
        """The section's image (a media of the library, or a URL)."""
        return gather(
            from_media(entity.media_id, "hero"),
            None if entity.media_id else from_url(entity.image_url, "hero"),
        )

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await block_sheet(
            session, entity, self.current_texts(entity), human_facts=human_facts
        )

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_block_texts(session, entity, actor.id, kept)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_block_texts(session, entity, actor.id, translations=translations)

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        del session
        kind = str(entity.kind)
        return str(entity.title or KIND_LABELS.get(kind, kind))


async def seo_sheet(
    session: AsyncSession,
    current: dict[str, Any],
    *,
    human_facts: str | None = None,
) -> FactSheet:
    from app.features.product.crud.product import crud_product

    sheet = SheetBuilder("homepage_seo")
    sheet.add(
        "Nom de la boutique",
        await runtime_settings.get("shop_name", session),
        identity=True,
    )
    blocks = (
        await session.exec(
            select(HomepageBlock)
            .where(
                col(HomepageBlock.is_active).is_(True),
                col(HomepageBlock.is_published).is_(True),
            )
            .order_by(col(HomepageBlock.position))
        )
    ).all()
    titles = [b.title.strip() for b in blocks if (b.title or "").strip()]
    for title in titles[:SEO_LIST_MAX]:
        sheet.add("Section de l'accueil", title, source="admin")
    roots = (
        await session.exec(
            select(Category).where(
                col(Category.parent_id).is_(None),
                col(Category.is_active).is_(True),
                col(Category.merged_into_id).is_(None),
            )
        )
    ).all()
    names = sorted(c.display_name or c.name for c in roots)
    sheet.add("Rayons principaux", ", ".join(names[:SEO_LIST_MAX]))
    rows = (
        await session.exec(
            select(col(Product.brand_id)).where(
                col(Product.brand_id).is_not(None),
                *crud_product.storefront_conditions(),
            )
        )
    ).all()
    counts = Counter(rows)
    if counts:
        known = dict(
            (
                await session.exec(
                    select(col(Brand.id), col(Brand.name)).where(
                        col(Brand.id).in_(list(counts))
                    )
                )
            ).all()
        )
        top = [known[b] for b, _n in counts.most_common(SEO_LIST_MAX) if b in known]
        sheet.add("Marques principales", ", ".join(top))
    return sheet.build(current, human_facts=human_facts)


class HomepageSeoAdapter(TextAdapter):
    entity_type = "homepage_seo"
    task = "homepage_seo"
    fields = HOMEPAGE_SEO_FIELD_SPECS
    translation_fields = HOMEPAGE_SEO_FIELDS
    not_found_code = "homepage.seo_not_found"
    not_found_message = "Save the homepage's texts for search engines first."
    model = HomepageSeo
    subject = "the shop's homepage (its texts for search engines)"
    thin_code = "no_catalogue"
    hints = {
        "title": "The homepage's title in search results.",
        "description": "The homepage's description in search results.",
    }

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await seo_sheet(
            session, self.current_texts(entity), human_facts=human_facts
        )

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_seo_texts(session, entity, actor.id, kept)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_seo_texts(session, entity, actor.id, translations=translations)

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        del session
        return str(entity.title or "SEO")


__all__ = [
    "HOMEPAGE_BLOCK_FIELD_SPECS",
    "HOMEPAGE_SEO_FIELD_SPECS",
    "KIND_FIELDS",
    "HomepageBlockAdapter",
    "HomepageSeoAdapter",
    "block_fields",
    "block_sheet",
    "seo_sheet",
]
