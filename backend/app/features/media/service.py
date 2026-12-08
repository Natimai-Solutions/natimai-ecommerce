"""Upload, re-encode, store and describe public images.

Every upload goes through the same steps, all server side:

1. size cap, then antivirus scan of the raw bytes (same scanner as the
   payment attachments — mandatory outside local development);
2. decoding with Pillow, restricted to JPEG / PNG / WebP, with a pixel cap
   against decompression bombs;
3. orientation from EXIF applied, then every metadata dropped by the
   re-encoding;
4. a few WebP widths (never upscaled), stored under
   ``media/{asset_id}/{width}.webp``.
"""

from __future__ import annotations

import io
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import anyio
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlmodel import col, select

from app.core.config import settings
from app.core.content_i18n import (
    MEDIA_ASSET_FIELDS,
    InvalidTranslations,
    clean_translations,
    translated_values,
)
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.attachment.antivirus.factory import get_antivirus_scanner
from app.features.attachment.storage.factory import get_file_storage
from app.features.media.models import (
    MEDIA_KINDS,
    MediaAsset,
    MediaAssetPublic,
    MediaVariantPublic,
)

#: Formats accepted as input (Pillow format names).
#: MPO: a phone JPEG carrying extra frames (depth map, preview) — its first
#: frame is the photo.
#: AVIF: what some suppliers publish; decoded by Pillow's bundled libavif.
ACCEPTED_FORMATS: frozenset[str] = frozenset({"JPEG", "MPO", "PNG", "WEBP", "AVIF"})
#: Widths produced, in pixels; the original width stands in for larger ones.
VARIANT_WIDTHS: tuple[int, ...] = (480, 960, 1600)
#: Above this many pixels an image is refused before being decoded.
MAX_PIXELS = 40_000_000
WEBP_QUALITY = 82

MEDIA_PREFIX = "media"


@dataclass(slots=True)
class EncodedVariant:
    """One re-encoded size, ready to store."""

    width: int
    height: int
    data: bytes


def _invalid(message: str, code: str = "media.invalid") -> AppError:
    return AppError(code=code, status_code=400, message=message)


#: EXIF orientations that swap width and height (a quarter turn).
_QUARTER_TURNS = frozenset({5, 6, 7, 8})


def encode_variants(data: bytes) -> list[EncodedVariant]:
    """Decode an uploaded image and re-encode it as WebP at a few widths.

    Raises ``AppError`` (400) on an unreadable, unsupported or oversized
    image. Pure CPU work: call it from a worker thread.

    Memory: one decoded copy at a time. Until 12/2026 the decoded image, its
    EXIF-rotated copy, its colour-converted copy and a resize lived together
    (≈ 12 bytes a pixel, 460 MB for 40 MP): uploads OOM-killed API workers
    in production. A JPEG is now decoded straight at the largest size needed
    (``draft``), rotated in place, and each width is made from the previous.
    """
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            width, height = probe.size
            if fmt not in ACCEPTED_FORMATS:
                raise _invalid(
                    "Format not accepted: JPEG, PNG, WebP or AVIF only.",
                    "media.format",
                )
            if width * height > MAX_PIXELS:
                raise _invalid(
                    "Image too large (more than 40 million pixels).",
                    "media.too_many_pixels",
                )
            probe.verify()
        image: Image.Image = Image.open(io.BytesIO(data))
        turned = image.getexif().get(0x0112) in _QUARTER_TURNS
        if turned:
            width, height = height, width  # As displayed.
        if image.format in ("JPEG", "MPO"):
            # Decode at 1/2, 1/4 or 1/8 when that still leaves the largest
            # width produced; the side that ends up as the width depends on
            # the EXIF orientation.
            needed = min(width, VARIANT_WIDTHS[-1])
            image.draft(None, (1, needed) if turned else (needed, 1))
        image.load()
        ImageOps.exif_transpose(image, in_place=True)
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise _invalid("Unreadable file: this is not a valid image.") from None

    has_alpha = image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    )
    target_mode = "RGBA" if has_alpha else "RGB"
    if image.mode != target_mode:
        image = image.convert(target_mode)

    widths = sorted(
        {w for w in VARIANT_WIDTHS if w < width} | {min(width, VARIANT_WIDTHS[-1])},
        reverse=True,
    )
    variants: list[EncodedVariant] = []
    for target in widths:
        # Heights from the original size (a reduced decoding rounds up, and
        # rounding from the previous width would drift by a pixel).
        size = (target, max(1, round(height * target / width)))
        if image.size != size:
            # Each width from the previous one: the full-size image is
            # dropped after the first resize.
            image = image.resize(size, Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        # A fresh encode carries no EXIF / XMP / ICC from the upload.
        image.save(buffer, format="WEBP", quality=WEBP_QUALITY, method=6)
        variants.append(EncodedVariant(image.width, image.height, buffer.getvalue()))
    variants.reverse()
    return variants


def variant_key(asset_id: uuid.UUID, width: int) -> str:
    """Storage key of one variant."""
    return f"{MEDIA_PREFIX}/{asset_id}/{width}.webp"


def public_base_url(request_base_url: str | None = None) -> str:
    """Origin under which the API serves ``/media`` to browsers.

    ``MEDIA_PUBLIC_BASE_URL`` in production (the API's public origin, behind
    the reverse proxy); the request's own origin otherwise, which is right in
    development.
    """
    base = settings.MEDIA_PUBLIC_BASE_URL or request_base_url or "http://localhost:8000"
    return base.rstrip("/")


def variant_url(base_url: str, key: str) -> str:
    """Absolute URL of a stored variant."""
    return f"{base_url}{settings.API_V1_STR}/{key}"


_ASSET_ID_IN_URL = re.compile(
    r"/media/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/"
)


def asset_id_from_url(url: str | None) -> uuid.UUID | None:
    """The media asset an ``image_url`` points at, or None for an external
    URL (a category or product image typed by hand)."""
    if not url:
        return None
    match = _ASSET_ID_IN_URL.search(url)
    return uuid.UUID(match.group(1)) if match else None


def alt_in(
    alt: str | None, translations: dict[str, Any] | None, lang: str | None
) -> str | None:
    """The alternative text in ``lang``: its translation when there is one,
    else the shop's own (``None`` / the shop's language: the shop's own)."""
    if lang:
        own = translated_values(translations, MEDIA_ASSET_FIELDS, lang).get("alt")
        if own:
            return str(own)
    return alt


async def alts_for_urls(
    session: Any, urls: Iterable[str | None], lang: str | None = None
) -> dict[str, str | None]:
    """``{image_url: alt}`` for the URLs that point at a media asset: what
    the storefront puts on ``<img alt>`` for a category tile, editable in the
    media library after the upload (03/10/2026); in ``lang`` when the image
    has a translation of it (lot 6), else the shop's own."""
    by_id: dict[uuid.UUID, list[str]] = {}
    for url in urls:
        asset_id = asset_id_from_url(url)
        if asset_id is not None and url:
            by_id.setdefault(asset_id, []).append(url)
    if not by_id:
        return {}
    rows = (
        await session.exec(
            select(MediaAsset.id, MediaAsset.alt, MediaAsset.translations).where(
                col(MediaAsset.id).in_(by_id)
            )
        )
    ).all()
    alts: dict[str, str | None] = {}
    for asset_id, alt, translations in rows:
        for url in by_id.get(asset_id, []):
            alts[url] = alt_in(alt, translations, lang)
    return alts


def to_public(
    asset: MediaAsset, base_url: str, lang: str | None = None
) -> MediaAssetPublic:
    """Describe an asset with its URLs and ``srcset`` (``alt`` in ``lang``
    when given and translated, else the shop's own)."""
    variants = sorted(asset.variants or [], key=lambda v: int(v["width"]))
    public_variants = [
        MediaVariantPublic(
            width=int(v["width"]),
            height=int(v["height"]),
            url=variant_url(base_url, str(v["key"])),
        )
        for v in variants
    ]
    largest = public_variants[-1] if public_variants else None
    return MediaAssetPublic(
        id=asset.id,
        kind=asset.kind,
        alt=alt_in(asset.alt, asset.translations, lang),
        translations=asset.translations or None,
        original_filename=asset.original_filename,
        width=asset.width,
        height=asset.height,
        size_bytes=asset.size_bytes,
        url=largest.url if largest else "",
        srcset=", ".join(f"{v.url} {v.width}w" for v in public_variants),
        variants=public_variants,
    )


#: The alternative text's column limit (``MediaAssetBase.alt``).
ALT_MAX = 255
_UNSET: Any = object()


async def update_media_texts(
    session: Any,
    asset: MediaAsset,
    actor_id: uuid.UUID | None,
    *,
    alt: Any = _UNSET,
    kind: str | None = None,
    translations: dict[str, Any] | None = None,
) -> MediaAsset:
    """Change an image's alternative text, its translations or its kind:
    the one path of ``PATCH /admin/media/{id}`` and of an accepted AI draft
    (lot 6). The translations are cleaned and stamped against the French
    alt (``clean_translations``). Commits."""
    if kind is not None:
        asset.kind = validate_kind(kind)
    if alt is not _UNSET:
        asset.alt = (alt or "").strip() or None
    if translations is not None:
        for entry in translations.values():
            text = entry.get("alt") if isinstance(entry, dict) else None
            if isinstance(text, str) and len(text.strip()) > ALT_MAX:
                raise AppError(
                    code="content.translations.invalid",
                    status_code=400,
                    message="Invalid translations.",
                    details={"field": "translations", "problem": "alt too long"},
                )
        try:
            asset.translations = (
                clean_translations(
                    translations,
                    previous=asset.translations,
                    source_values={"alt": asset.alt},
                    fields=MEDIA_ASSET_FIELDS,
                )
                or None
            )
        except InvalidTranslations as exc:
            raise AppError(
                code="content.translations.invalid",
                status_code=400,
                message="Invalid translations.",
                details={"field": "translations", "problem": str(exc)},
            ) from exc
    asset.modify_at = utcnow()
    asset.modify_by_id = actor_id
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return asset


def validate_kind(kind: str) -> str:
    """Refuse an unknown kind rather than store a typo."""
    if kind not in MEDIA_KINDS:
        raise _invalid(
            f"Unknown use: {kind}. Allowed: {', '.join(MEDIA_KINDS)}.",
            "media.kind",
        )
    return kind


_ENCODE_LIMITER: anyio.CapacityLimiter | None = None


def _encode_limiter() -> anyio.CapacityLimiter:
    """One image decoded at a time per process: two large uploads at once
    would hold two decoded images side by side (the API containers have a
    memory limit). Created on first use, inside the worker's event loop."""
    global _ENCODE_LIMITER
    if _ENCODE_LIMITER is None:
        _ENCODE_LIMITER = anyio.CapacityLimiter(1)
    return _ENCODE_LIMITER


async def ingest_image(
    data: bytes,
    *,
    asset_id: uuid.UUID,
) -> tuple[list[dict[str, object]], int, int, int]:
    """Scan, re-encode and store an upload. Returns the variant rows, the
    largest width and height, and the total stored size."""
    if not data:
        raise _invalid("Empty file.")
    if len(data) > settings.MEDIA_MAX_UPLOAD_BYTES:
        raise AppError(
            code="media.too_large",
            status_code=413,
            message="The file is too large.",
        )

    scan = await get_antivirus_scanner().scan_bytes(data)
    if not scan.is_clean:
        raise AppError(
            code="media.infected",
            status_code=400,
            message="The file was rejected by the antivirus.",
            details={"signature": scan.signature},
        )

    variants = await anyio.to_thread.run_sync(
        encode_variants, data, limiter=_encode_limiter()
    )
    storage = get_file_storage()
    rows: list[dict[str, object]] = []
    stored: list[str] = []
    try:
        for variant in variants:
            key = variant_key(asset_id, variant.width)
            await storage.put_bytes(
                key=key, data=variant.data, content_type="image/webp"
            )
            stored.append(key)
            rows.append(
                {
                    "width": variant.width,
                    "height": variant.height,
                    "key": key,
                    "bytes": len(variant.data),
                }
            )
    except Exception:
        # Half-stored uploads leave no orphan files behind.
        for key in stored:
            try:
                await storage.delete(key=key)
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
        raise
    largest = variants[-1]
    return rows, largest.width, largest.height, sum(len(v.data) for v in variants)


async def delete_stored_variants(asset: MediaAsset) -> None:
    """Remove every stored variant of an asset (best effort per file)."""
    storage = get_file_storage()
    for variant in asset.variants or []:
        try:
            await storage.delete(key=str(variant["key"]))
        except Exception:  # noqa: BLE001 - a missing file is already gone
            continue
