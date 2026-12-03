"""The images the model may look at (lot 6, step 3): chosen, reduced, sent.

**Sources: the media library only.** An image is a stored WebP variant of
a ``media_assets`` row, read from the file storage
(``get_file_storage().get_bytes``), never over HTTP; a product image counts
when its URL is a media library URL (``asset_id_from_url``). Supplier,
Icecat and other external URLs are never sent: they are only counted
(« 3 images fournisseur non analysées »). The browser never names an
arbitrary image: each ``image_id`` asked for must be one of the entity's own
images (``adapter.images(entity)``), active, with a registered storage key
— or, for a placement plan only, an image of the library of the entity's
own kinds (``adapter.pickable_media_kinds``) that the person may read.

**Reduction** (Pillow, in a worker thread): the long side at most 768 px
for an alternative text, 1 024 px for an analysis, 1 568 px for the check
before publishing (text in the image must stay readable). A stored variant
that already fits is sent as is; otherwise the next larger one is reduced
(``thumbnail``) and encoded in WebP. At most 1.5 MB per image after
encoding, ``MAX_PIXELS`` applied before decoding.

**Sending** (checked in the installed SDK, anthropic 2.16.0): an
``ImageBlockParam`` ``{"type": "image", "source": {"type": "base64",
"media_type": "image/webp", "data": …}}`` (``Base64ImageSourceParam``;
jpeg, png, gif and webp accepted). The URL source is not used: the library
is on localhost in development and CI, and base64 keeps the size known, so
the estimate. Each image is preceded by a neutralised tag
``<image id="I1" role="main" alt_current="…">``; the facts come after.
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import anyio
from PIL import Image, UnidentifiedImageError

from app.core.errors import AppError
from app.features.ai_writing import costs
from app.features.ai_writing.facts import neutralise
from app.features.attachment.storage.factory import get_file_storage
from app.features.media.models import EDITORIAL_MEDIA_KINDS, MediaAsset
from app.features.media.service import MAX_PIXELS, asset_id_from_url, variant_key

#: What an image is looked at for, and the long side it is sent at.
PURPOSE_LONG_SIDE: dict[str, int] = {"alt": 768, "advice": 1024, "check": 1568}
#: Images sent at most, by purpose.
PURPOSE_MAX_IMAGES: dict[str, int] = {"alt": 1, "advice": 6, "check": 1}
#: Bytes of one image after encoding, at most.
IMAGE_MAX_BYTES = 1_500_000
#: A stored variant at least this share of the long side wanted is sent as
#: is (no re-encoding).
PASSTHROUGH_RATIO = 0.75
#: WebP qualities tried in turn until the image fits ``IMAGE_MAX_BYTES``.
WEBP_QUALITIES: tuple[int, ...] = (82, 68, 55)
#: Pillow formats the API accepts, and their media type.
MEDIA_TYPES: dict[str, str] = {
    "WEBP": "image/webp",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "GIF": "image/gif",
}
#: Below this width a product photo reads as small (computed by the
#: server, without the model).
SMALL_WIDTH = 800
#: Characters of an image's current alternative text shown in its tag.
ALT_TAG_MAX = 200

_IMG_SRC = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)


@dataclass(frozen=True)
class EntityImage:
    """One image of an entity: a media library asset, or an external URL
    (never sent, only counted)."""

    role: str
    asset_id: uuid.UUID | None
    url: str | None = None

    @property
    def external(self) -> bool:
        return self.asset_id is None


def from_url(url: str | None, role: str) -> EntityImage | None:
    """The image an ``image_url`` names (``None`` for an empty one)."""
    if not url or not str(url).strip():
        return None
    return EntityImage(role=role, asset_id=asset_id_from_url(url), url=str(url))


def from_media(media_id: uuid.UUID | None, role: str) -> EntityImage | None:
    return EntityImage(role=role, asset_id=media_id) if media_id else None


def html_images(html: str | None, role: str = "inline") -> list[EntityImage]:
    """The images of an HTML text, in order."""
    out: list[EntityImage] = []
    for match in _IMG_SRC.finditer(html or ""):
        image = from_url(match.group(1), role)
        if image is not None:
            out.append(image)
    return out


def gather(*groups: EntityImage | None | Sequence[EntityImage]) -> list[EntityImage]:
    """The images given, flattened, ``None`` dropped."""
    out: list[EntityImage] = []
    for group in groups:
        if group is None:
            continue
        if isinstance(group, EntityImage):
            out.append(group)
        else:
            out.extend(group)
    return out


# --------------------------------------------------------------------------
# Errors (codes of both catalogues)


def image_unavailable(image_id: Any) -> AppError:
    return AppError(
        code="ai.image_unavailable",
        status_code=400,
        message="This image cannot be sent to the AI.",
        details={"image_id": str(image_id)[:64]},
    )


def image_rejected(image_id: Any) -> AppError:
    return AppError(
        code="ai.image_rejected",
        status_code=400,
        message="This image could not be prepared for the AI.",
        details={"image_id": str(image_id)[:64]},
    )


def too_many_images(count: int, most: int) -> AppError:
    return AppError(
        code="ai.too_many_images",
        status_code=400,
        message="Too many images: at most {max} for this help.",
        details={"count": count, "max": most},
    )


def no_images(external: int) -> AppError:
    return AppError(
        code="ai.no_images",
        status_code=400,
        message="No image of the media library to look at.",
        details={"external": external},
    )


# --------------------------------------------------------------------------
# Choosing


def _long(variant: dict[str, Any]) -> int:
    return max(int(variant.get("width") or 0), int(variant.get("height") or 0))


def registered(asset: MediaAsset) -> list[dict[str, Any]]:
    """The asset's variants whose key is the one the upload stored (an
    edited row never points the model at another file)."""
    out = []
    for variant in asset.variants or []:
        try:
            width = int(variant["width"])
            int(variant["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if str(variant.get("key") or "") == variant_key(asset.id, width):
            out.append(variant)
    return out


def plan_variant(
    variants: Sequence[dict[str, Any]], limit: int
) -> tuple[dict[str, Any], int, int, bool] | None:
    """``(variant read, width sent, height sent, sent as is)`` for a long
    side of at most ``limit``; ``None`` without any variant."""
    ordered = sorted(variants, key=_long)
    if not ordered:
        return None
    fitting = [v for v in ordered if _long(v) <= limit]
    larger = [v for v in ordered if _long(v) > limit]
    if fitting and (not larger or _long(fitting[-1]) >= limit * PASSTHROUGH_RATIO):
        chosen = fitting[-1]
        return chosen, int(chosen["width"]), int(chosen["height"]), True
    source = larger[0]
    width, height = int(source["width"]), int(source["height"])
    ratio = limit / max(width, height)
    return (
        source,
        max(1, round(width * ratio)),
        max(1, round(height * ratio)),
        False,
    )


@dataclass
class Chosen:
    """An image retained for a request."""

    ref: str
    asset: MediaAsset
    role: str
    variant: dict[str, Any]
    width: int
    height: int
    passthrough: bool

    @property
    def tokens(self) -> int:
        return costs.image_tokens(self.width, self.height)

    def describe(self) -> dict[str, Any]:
        """What the journal keeps of it (never the bytes)."""
        return {
            "id": str(self.asset.id),
            "ref": self.ref,
            "role": self.role,
            "width": self.width,
            "height": self.height,
            "tokens": self.tokens,
        }


@dataclass
class Selection:
    chosen: list[Chosen]
    #: External images of the entity (supplier, Icecat…): never sent.
    external: int
    #: Every library image of the entity, in order (for the picker).
    candidates: list[EntityImage]


def _may_read(user: Any, asset: MediaAsset) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    return asset.kind in EDITORIAL_MEDIA_KINDS


async def choose(
    session: Any,
    adapter: Any,
    entity: Any,
    ids: Sequence[uuid.UUID],
    purpose: str,
    *,
    user: Any = None,
    pickable: bool = False,
) -> Selection:
    """The images of ``entity`` to send for ``purpose``: those asked for
    (each one the entity's, active, registered; 400
    ``ai.image_unavailable`` otherwise), else the first ones of the entity.
    400 ``ai.too_many_images`` beyond the purpose's maximum, 400
    ``ai.no_images`` when nothing is left."""
    most = PURPOSE_MAX_IMAGES[purpose]
    limit = PURPOSE_LONG_SIDE[purpose]
    images: list[EntityImage] = adapter.images(entity)
    roles: dict[uuid.UUID, str] = {}
    external: set[str] = set()
    candidates: list[EntityImage] = []
    for image in images:
        if image.asset_id is None:
            external.add(image.url or "")
        elif image.asset_id not in roles:
            roles[image.asset_id] = image.role
            candidates.append(image)
    wanted = list(dict.fromkeys(ids))
    if len(wanted) > most:
        raise too_many_images(len(wanted), most)
    if not wanted:
        wanted = [c.asset_id for c in candidates if c.asset_id is not None][:most]
    if not wanted:
        raise no_images(len(external))
    chosen: list[Chosen] = []
    picked_kinds = tuple(getattr(adapter, "pickable_media_kinds", ()) or ())
    for image_id in wanted:
        asset = await session.get(MediaAsset, image_id)
        role = roles.get(image_id)
        if (
            role is None
            and pickable
            and asset is not None
            and asset.kind in picked_kinds
            and _may_read(user, asset)
        ):
            role = "picked"
        if asset is None or role is None or not asset.is_active:
            raise image_unavailable(image_id)
        planned = plan_variant(registered(asset), limit)
        if planned is None:
            raise image_unavailable(image_id)
        variant, width, height, passthrough = planned
        chosen.append(
            Chosen(
                ref=f"I{len(chosen) + 1}",
                asset=asset,
                role=role,
                variant=variant,
                width=width,
                height=height,
                passthrough=passthrough,
            )
        )
    return Selection(chosen=chosen, external=len(external), candidates=candidates)


# --------------------------------------------------------------------------
# Preparing (bytes) and sending


@dataclass
class Prepared:
    chosen: Chosen
    data: bytes
    media_type: str
    width: int
    height: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def tokens(self) -> int:
        return costs.image_tokens(self.width, self.height)

    def describe(self) -> dict[str, Any]:
        return {
            **self.chosen.describe(),
            "width": self.width,
            "height": self.height,
            "tokens": self.tokens,
            "sha256": self.sha256,
            "bytes": len(self.data),
        }


class ImageRejected(ValueError):
    """The stored file cannot be decoded or made small enough."""


def encode(
    data: bytes, limit: int, *, passthrough: bool = False
) -> tuple[bytes, str, int, int]:
    """``(bytes, media type, width, height)`` of an image whose long side is
    at most ``limit`` and whose size is at most ``IMAGE_MAX_BYTES``. Pure
    CPU work: call it from a worker thread."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = str(probe.format or "")
            width, height = probe.size
            if width * height > MAX_PIXELS:
                raise ImageRejected("too many pixels")
        if (
            passthrough
            and fmt in MEDIA_TYPES
            and max(width, height) <= limit
            and len(data) <= IMAGE_MAX_BYTES
        ):
            return data, MEDIA_TYPES[fmt], width, height
        with Image.open(io.BytesIO(data)) as source:
            source.load()
            has_alpha = source.mode in ("RGBA", "LA") or (
                source.mode == "P" and "transparency" in source.info
            )
            image = source.convert("RGBA" if has_alpha else "RGB")
    except ImageRejected:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise ImageRejected("unreadable") from None
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    for quality in WEBP_QUALITIES:
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", quality=quality, method=4)
        encoded = buffer.getvalue()
        if len(encoded) <= IMAGE_MAX_BYTES:
            return encoded, "image/webp", image.width, image.height
    raise ImageRejected("too large")


async def prepare(chosen: Chosen, purpose: str) -> Prepared:
    """Read the chosen variant from the storage and reduce it (400
    ``ai.image_unavailable`` when the file is gone, ``ai.image_rejected``
    when it cannot be made fit)."""
    try:
        data = await get_file_storage().get_bytes(key=str(chosen.variant["key"]))
    except Exception as exc:  # noqa: BLE001 - a missing file, whatever the backend
        raise image_unavailable(chosen.asset.id) from exc
    try:
        encoded, media_type, width, height = await anyio.to_thread.run_sync(
            lambda: encode(
                data, PURPOSE_LONG_SIDE[purpose], passthrough=chosen.passthrough
            )
        )
    except ImageRejected as exc:
        raise image_rejected(chosen.asset.id) from exc
    return Prepared(chosen, encoded, media_type, width, height)


def _attr(value: str | None, limit: int = ALT_TAG_MAX) -> str:
    return neutralise(value, limit=limit).replace('"', "'")


def image_tag(chosen: Chosen) -> str:
    """The neutralised tag that introduces an image (its current alt is
    data, quotes and angle brackets defused)."""
    return (
        f'<image id="{chosen.ref}" role="{_attr(chosen.role, 20)}" '
        f'alt_current="{_attr(chosen.asset.alt)}">'
    )


def image_block(prepared: Prepared) -> dict[str, Any]:
    """An ``ImageBlockParam`` with a ``Base64ImageSourceParam``."""
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": prepared.media_type,
            "data": base64.b64encode(prepared.data).decode("ascii"),
        },
    }


def content_blocks(prepared: Sequence[Prepared], text: str) -> list[dict[str, Any]]:
    """The user turn: each image preceded by its tag, then the text (the
    facts and the task)."""
    blocks: list[dict[str, Any]] = []
    for item in prepared:
        blocks.append({"type": "text", "text": image_tag(item.chosen)})
        blocks.append(image_block(item))
    blocks.append({"type": "text", "text": text})
    return blocks


__all__ = [
    "IMAGE_MAX_BYTES",
    "MEDIA_TYPES",
    "PURPOSE_LONG_SIDE",
    "PURPOSE_MAX_IMAGES",
    "SMALL_WIDTH",
    "Chosen",
    "EntityImage",
    "ImageRejected",
    "Prepared",
    "Selection",
    "choose",
    "content_blocks",
    "encode",
    "from_media",
    "from_url",
    "gather",
    "html_images",
    "image_block",
    "image_rejected",
    "image_tag",
    "image_unavailable",
    "no_images",
    "plan_variant",
    "prepare",
    "registered",
    "too_many_images",
]
