"""Public images: served to browsers, uploaded and managed from the admin.

``GET /media/{asset_id}/{width}.webp`` is public and cacheable forever (the
key never changes content: a new upload is a new asset). The admin routes
upload, list, relabel and delete assets; a delete is refused while a
homepage block, a product, a category, an editable page or a blog article
still uses it.

The blog's editorial roles (« Rédacteur », « Responsable éditorial ») read
and upload too, only the images of the blog and of the pages; relabelling
and deleting stay with the administrator.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from sqlalchemy import Text, cast, literal_column
from sqlmodel import Field, SQLModel, col, func, or_, select

from app.api.deps import CurrentEditorialStaff, CurrentSuperUser, SessionDep
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.attachment.storage.factory import get_file_storage
from app.features.media.models import (
    EDITORIAL_MEDIA_KINDS,
    MediaAsset,
    MediaAssetPublic,
    MediaAssetUpdate,
)
from app.features.media.service import (
    delete_stored_variants,
    ingest_image,
    public_base_url,
    to_public,
    update_media_texts,
    validate_kind,
)
from app.features.media.usage import (
    MediaUse,
    media_uses,
    use_labels,
    used_media_ids,
)

router = APIRouter(tags=["media"])

_VARIANT_NAME = re.compile(r"^(\d{2,5})\.webp$")
# The key never changes content: browsers and CDNs may keep it for a year.
_IMMUTABLE_CACHE = "public, max-age=31536000, immutable"


def request_origin(request: Request) -> str:
    """Scheme and host the request came in on (development fallback)."""
    return f"{request.url.scheme}://{request.url.netloc}"


def _kinds_for(user: object) -> tuple[str, ...] | None:
    """The kinds a back-office user reaches (``None``: every kind)."""
    if getattr(user, "is_superuser", False):
        return None
    return EDITORIAL_MEDIA_KINDS


def _not_found(asset_id: uuid.UUID) -> AppError:
    return AppError(
        code="media.not_found",
        status_code=404,
        message="Image not found.",
        details={"id": str(asset_id)},
    )


@router.get("/media/{asset_id}/{name}", include_in_schema=False)
async def serve_media(asset_id: uuid.UUID, name: str, session: SessionDep) -> Response:
    """One stored variant, as ``image/webp``. Only keys recorded on an active
    asset are served: the route is not a window onto the whole storage."""
    match = _VARIANT_NAME.match(name)
    asset = await session.get(MediaAsset, asset_id)
    if match is None or asset is None or not asset.is_active:
        raise _not_found(asset_id)
    key = next(
        (
            str(v["key"])
            for v in asset.variants or []
            if int(v["width"]) == int(match.group(1))
        ),
        None,
    )
    if key is None:
        raise _not_found(asset_id)
    data = await get_file_storage().get_bytes(key=key)
    return Response(
        content=data,
        media_type="image/webp",
        headers={
            "Cache-Control": _IMMUTABLE_CACHE,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/admin/media", response_model=MediaAssetPublic, status_code=201)
async def upload_media(
    request: Request,
    session: SessionDep,
    admin: CurrentEditorialStaff,
    file: Annotated[UploadFile, File()],
    kind: Annotated[str, Form()] = "other",
    alt: Annotated[str | None, Form()] = None,
) -> MediaAssetPublic:
    """Upload an image: scanned, re-encoded to WebP widths, then stored."""
    validate_kind(kind)
    allowed = _kinds_for(admin)
    if allowed is not None and kind not in allowed:
        raise AppError(
            code="media.kind.forbidden",
            status_code=403,
            message="You cannot add an image of this use.",
            details={"kind": kind, "allowed": list(allowed)},
        )
    data = await file.read()
    asset_id = uuid.uuid4()
    variants, width, height, size = await ingest_image(data, asset_id=asset_id)
    asset = MediaAsset(
        id=asset_id,
        kind=kind,
        original_filename=(file.filename or None),
        alt=(alt or "").strip() or None,
        width=width,
        height=height,
        size_bytes=size,
        variants=variants,
        created_at=utcnow(),
        created_by_id=admin.id,
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return to_public(asset, public_base_url(request_origin(request)))


class MediaAssetsPublic(SQLModel):
    """A page of the library and how many images match in all."""

    data: list[MediaAssetPublic]
    count: int


#: The library's orders: newest first (the default), oldest, heaviest, name.
MEDIA_SORTS: dict[str, tuple[Any, ...]] = {
    "newest": (col(MediaAsset.created_at).desc().nulls_last(),),
    "oldest": (col(MediaAsset.created_at).asc().nulls_last(),),
    "largest": (col(MediaAsset.size_bytes).desc(),),
    "name": (func.lower(func.coalesce(col(MediaAsset.original_filename), "")).asc(),),
}


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/admin/media", response_model=MediaAssetsPublic)
async def list_media(
    request: Request,
    session: SessionDep,
    admin: CurrentEditorialStaff,
    kind: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    unused: bool = False,
    since: datetime | None = None,
    sort: Annotated[Literal["newest", "oldest", "largest", "name"], Query()] = (
        "newest"
    ),
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MediaAssetsPublic:
    """A page of images (newest first by default), optionally of one kind,
    matching ``q`` in the file name or the alternative text (any language),
    uploaded since ``since``, or used nowhere (``unused``). An editorial role
    sees the blog and page images only."""
    conditions: list[Any] = [col(MediaAsset.is_active).is_(True)]
    if kind:
        conditions.append(col(MediaAsset.kind) == kind)
    allowed = _kinds_for(admin)
    if allowed is not None:
        conditions.append(col(MediaAsset.kind).in_(allowed))
    needle = " ".join((q or "").split())
    if needle:
        pattern = _like(needle)
        conditions.append(
            or_(
                col(MediaAsset.original_filename).ilike(pattern, escape="\\"),
                col(MediaAsset.alt).ilike(pattern, escape="\\"),
                # The alternative texts of the other languages only (not the
                # ``_source`` digests stored beside them).
                cast(
                    func.jsonb_path_query_array(
                        col(MediaAsset.translations), literal_column("'$.*.alt'")
                    ),
                    Text,
                ).ilike(pattern, escape="\\"),
            )
        )
    if since is not None:
        conditions.append(col(MediaAsset.created_at) >= since)
    if unused:
        used = await used_media_ids(session)
        if used:
            conditions.append(col(MediaAsset.id).not_in(used))
    total = (
        await session.exec(
            select(func.count()).select_from(MediaAsset).where(*conditions)
        )
    ).one()
    statement = (
        select(MediaAsset)
        .where(*conditions)
        .order_by(*MEDIA_SORTS[sort], col(MediaAsset.id))
        .offset(offset)
        .limit(limit)
    )
    base = public_base_url(request_origin(request))
    rows = (await session.exec(statement)).all()
    return MediaAssetsPublic(data=[to_public(a, base) for a in rows], count=total)


@router.get("/admin/media/{asset_id}", response_model=MediaAssetPublic)
async def get_media(
    asset_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    admin: CurrentEditorialStaff,
) -> MediaAssetPublic:
    """One image, by id (the admin forms read the alt text of an image_url)."""
    asset = await session.get(MediaAsset, asset_id)
    allowed = _kinds_for(admin)
    if (
        asset is None
        or not asset.is_active
        or (allowed is not None and asset.kind not in allowed)
    ):
        raise _not_found(asset_id)
    return to_public(asset, public_base_url(request_origin(request)))


@router.patch("/admin/media/{asset_id}", response_model=MediaAssetPublic)
async def update_media(
    asset_id: uuid.UUID,
    payload: MediaAssetUpdate,
    request: Request,
    session: SessionDep,
    admin: CurrentSuperUser,
) -> MediaAssetPublic:
    """Change the alternative text, its translations or the kind."""
    asset = await session.get(MediaAsset, asset_id)
    if asset is None or not asset.is_active:
        raise _not_found(asset_id)
    changes = payload.model_dump(exclude_unset=True)
    extra: dict[str, Any] = {}
    if "alt" in changes:
        extra["alt"] = changes["alt"]
    asset = await update_media_texts(
        session,
        asset,
        admin.id,
        kind=changes.get("kind"),
        translations=changes.get("translations"),
        **extra,
    )
    return to_public(asset, public_base_url(request_origin(request)))


async def media_usages(session: SessionDep, asset_id: uuid.UUID) -> list[str]:
    """Where an image is still in use, as French labels (the delete
    refusal's ``usages``; the back office reads the structured ``uses``)."""
    return use_labels(await media_uses(session, asset_id))


@router.get("/admin/media/{asset_id}/uses", response_model=list[MediaUse])
async def get_media_uses(
    asset_id: uuid.UUID, session: SessionDep, admin: CurrentEditorialStaff
) -> list[MediaUse]:
    """Where an image is used (the library's « utilisée par… »)."""
    asset = await session.get(MediaAsset, asset_id)
    allowed = _kinds_for(admin)
    if (
        asset is None
        or not asset.is_active
        or (allowed is not None and asset.kind not in allowed)
    ):
        raise _not_found(asset_id)
    return await media_uses(session, asset_id)


class MediaBulkDelete(SQLModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class MediaInUse(SQLModel):
    id: uuid.UUID
    uses: list[MediaUse]


class MediaBulkDeleteResult(SQLModel):
    """The images deleted, and those kept because something uses them."""

    deleted: list[uuid.UUID]
    in_use: list[MediaInUse]


@router.post("/admin/media/delete", response_model=MediaBulkDeleteResult)
async def delete_many_media(
    payload: MediaBulkDelete, session: SessionDep, _admin: CurrentSuperUser
) -> MediaBulkDeleteResult:
    """Delete several images at once; one still in use is kept and listed
    with where it is used (the others go)."""
    deleted: list[uuid.UUID] = []
    in_use: list[MediaInUse] = []
    stored: list[MediaAsset] = []
    for asset_id in dict.fromkeys(payload.ids):
        asset = await session.get(MediaAsset, asset_id)
        if asset is None:
            continue
        uses = await media_uses(session, asset_id)
        if uses:
            in_use.append(MediaInUse(id=asset_id, uses=uses))
            continue
        stored.append(asset)
        deleted.append(asset_id)
        await session.delete(asset)
    await session.commit()
    # The files once the rows are gone: a failed commit leaves both.
    for asset in stored:
        await delete_stored_variants(asset)
    return MediaBulkDeleteResult(deleted=deleted, in_use=in_use)


@router.delete("/admin/media/{asset_id}", status_code=204)
async def delete_media(
    asset_id: uuid.UUID, session: SessionDep, _admin: CurrentSuperUser
) -> None:
    """Delete an unused image and its stored files."""
    asset = await session.get(MediaAsset, asset_id)
    if asset is None:
        raise _not_found(asset_id)
    uses = await media_uses(session, asset_id)
    if uses:
        raise AppError(
            code="media.in_use",
            status_code=409,
            message="This image is still in use.",
            details={
                "usages": use_labels(uses),
                "uses": [u.model_dump() for u in uses],
            },
        )
    await delete_stored_variants(asset)
    await session.delete(asset)
    await session.commit()
