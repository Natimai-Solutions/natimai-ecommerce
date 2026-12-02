"""A media library image (lot 6, step 3): its alternative text, written
from the image itself in French and English, and the check before
publishing.

The alternative text is a draft (``image_alt``) accepted by a superuser,
saved through ``update_media_texts`` (the path of ``PATCH /admin/media``);
its English one is a ``translate`` draft into ``translations.en.alt``. The
editorial roles get, on the images of the blog and of the pages, the
alternative text as an advice to copy and the check before publishing —
never a draft, since editing an image stays with the superusers.

The facts: the image's use (its kind), where it is used (the entities'
names) and its current text. Never a file name (typed by anyone, it says
nothing reliable).
"""

from __future__ import annotations

from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import MEDIA_ASSET_FIELDS
from app.core.errors import AppError
from app.features.ai_writing.adapters._text import SheetBuilder, TextAdapter
from app.features.ai_writing.facts import FactSheet
from app.features.ai_writing.images import EntityImage
from app.features.ai_writing.registry import (
    IMAGE_ADVICE_TASK,
    IMAGE_ALT_TASK,
    FieldSpec,
    superuser,
)
from app.features.media.models import EDITORIAL_MEDIA_KINDS, MediaAsset
from app.features.media.service import update_media_texts
from app.features.user.models.user import User
from app.features.user.staff import EDITORIAL_ROLES

#: Places of use listed, at most.
USAGES_MAX = 8

MEDIA_ASSET_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("alt", 255, single_line=True),
)
#: How a kind of image reads.
KIND_LABELS: dict[str, str] = {
    "homepage": "Image de la page d'accueil",
    "product": "Photo de produit",
    "category": "Image de catégorie",
    "page": "Image d'une page du site",
    "blog": "Image d'un article du blog « Conseils »",
    "branding": "Logo ou image de marque",
    "other": "Image du site",
}


def _not_found(asset_id: Any) -> AppError:
    return AppError(
        code="media.not_found",
        status_code=404,
        message="Image not found.",
        details={"id": str(asset_id)},
    )


class MediaAssetAdapter(TextAdapter):
    entity_type = "media_asset"
    task = IMAGE_ALT_TASK
    advise_task = IMAGE_ADVICE_TASK
    modes = ("fill", "advise")
    advice_kinds = ("alt", "image_check")
    image_kinds = ("alt", "image_check")
    alt_field = "alt"
    fill_from_image = True
    fields = MEDIA_ASSET_FIELD_SPECS
    translation_fields = MEDIA_ASSET_FIELDS
    not_found_code = "media.not_found"
    not_found_message = "Image not found."
    model = MediaAsset
    subject = "an image of the shop's website"

    @property
    def prompt_version(self) -> str:
        from app.features.ai_writing import prompts

        return prompts.VERSION_BY_TASK[IMAGE_ALT_TASK]

    def can_request(self, user: Any, mode: str = "fill") -> bool:
        if superuser(user):
            return True
        return mode == "advise" and getattr(user, "staff_role", None) in (
            EDITORIAL_ROLES
        )

    def check_entity_access(self, user: Any, entity: Any) -> None:
        # An editorial role reaches the blog's and the pages' images only
        # (as in the media library: anything else reads as missing).
        if not superuser(user) and entity.kind not in EDITORIAL_MEDIA_KINDS:
            raise _not_found(entity.id)

    async def load(self, session: AsyncSession, entity_id: Any) -> Any | None:
        asset = await session.get(MediaAsset, entity_id)
        return asset if asset is not None and asset.is_active else None

    def images(self, entity: Any) -> list[EntityImage]:
        return [EntityImage(role="main", asset_id=entity.id)]

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        from app.api.routes.media import media_usages

        sheet = SheetBuilder("media_asset")
        kind = str(entity.kind)
        sheet.add("Usage de l'image", KIND_LABELS.get(kind, kind), identity=True)
        for usage in (await media_usages(session, entity.id))[:USAGES_MAX]:
            sheet.add("Utilisée sur", usage, source="admin")
        return sheet.build(self.current_texts(entity), human_facts=human_facts)

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_media_texts(session, entity, actor.id, alt=kept["alt"])

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_media_texts(session, entity, actor.id, translations=translations)

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        del session
        return str(entity.alt or entity.original_filename or entity.id)


__all__ = ["KIND_LABELS", "MEDIA_ASSET_FIELD_SPECS", "MediaAssetAdapter"]
