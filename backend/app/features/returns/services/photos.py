"""Photos of a return (a defect, a delivery error).

The messaging pipeline does the checks (``app.features.messaging.attachments
.prepare``: size cap, type read from the bytes, synchronous antivirus, images
re-encoded without their metadata, HEIC turned into JPEG); here only the
rules of a return: its reason takes photos, it is still being studied
(``requested``), at most :data:`MAX_PHOTOS` files. Stored under
``returns/{return_id}/{photo_id}``.
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import uuid

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.attachment.storage.factory import get_file_storage
from app.features.messaging.attachments import Prepared, safe_filename
from app.features.returns.models import (
    ReturnRequest,
    ReturnRequestPhoto,
    ReturnStatus,
)
from app.features.returns.services.requests import MAX_PHOTOS, PHOTO_REASONS

KEY_PREFIX = "returns"

logger = logging.getLogger(__name__)


async def lock_return(
    session: AsyncSession, return_id: uuid.UUID
) -> ReturnRequest | None:
    """The return, its row locked until the transaction ends: two uploads
    (or an upload and a decision) on the same return run one after the
    other, so the photo cap and the status check hold."""
    return (
        await session.exec(
            select(ReturnRequest)
            .where(col(ReturnRequest.id) == return_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()


def check_photo_allowed(request: ReturnRequest) -> None:
    """``return.photo_refused`` (409) unless the return takes photos now."""
    if request.reason not in PHOTO_REASONS:
        raise AppError(
            code="return.photo_refused",
            status_code=409,
            message="Photos can only be added to an open return for a defect or a delivery error.",
            details={"reason": "reason"},
        )
    if request.status != ReturnStatus.REQUESTED.value:
        raise AppError(
            code="return.photo_refused",
            status_code=409,
            message="Photos can only be added to an open return for a defect or a delivery error.",
            details={"reason": "status"},
        )


async def store_photo(
    session: AsyncSession,
    request: ReturnRequest,
    *,
    filename: str | None,
    prepared: Prepared,
    now: datetime.datetime,
) -> ReturnRequestPhoto:
    """Store a prepared file and record it (no commit). Call it with the
    return locked (:func:`lock_return`). If the commit then fails, delete
    ``photo.object_key`` (:func:`delete_photo_files`)."""
    count = (
        await session.execute(
            select(func.count())
            .select_from(ReturnRequestPhoto)
            .where(col(ReturnRequestPhoto.return_request_id) == request.id)
        )
    ).scalar_one()
    if int(count) >= MAX_PHOTOS:
        raise AppError(
            code="return.photo_too_many",
            status_code=409,
            message="A return holds at most {max} photos.",
            details={"max": MAX_PHOTOS},
        )
    photo_id = uuid.uuid4()
    key = f"{KEY_PREFIX}/{request.id}/{photo_id}"
    await get_file_storage().put_bytes(
        key=key, data=prepared.data, content_type=prepared.mime
    )
    photo = ReturnRequestPhoto(
        id=photo_id,
        return_request_id=request.id,
        filename=safe_filename(filename, prepared.mime),
        mime=prepared.mime,
        size=len(prepared.data),
        sha256=hashlib.sha256(prepared.data).hexdigest(),
        object_key=key,
        created_at=now,
    )
    session.add(photo)
    return photo


async def read_photo(photo: ReturnRequestPhoto) -> bytes:
    return await get_file_storage().get_bytes(key=photo.object_key)


async def drop_photo_rows(
    session: AsyncSession, return_ids: list[uuid.UUID]
) -> list[str]:
    """Mark these returns' photo rows for deletion (no commit) and give the
    keys of their files, to remove with :func:`delete_photo_files` once the
    transaction is committed (a rollback then keeps rows and files together)."""
    if not return_ids:
        return []
    photos = (
        await session.exec(
            select(ReturnRequestPhoto).where(
                col(ReturnRequestPhoto.return_request_id).in_(return_ids)
            )
        )
    ).all()
    keys: list[str] = []
    for photo in photos:
        keys.append(photo.object_key)
        await session.delete(photo)
    return keys


async def delete_photo_files(keys: list[str]) -> None:
    """Best effort: remove stored files (a file already gone is skipped)."""
    storage = get_file_storage()
    for key in keys:
        try:
            await storage.delete(key=key)
        except Exception:  # noqa: BLE001 - a missing file is already gone
            logger.warning("return photo file not deleted: %s", key, exc_info=True)


__all__ = [
    "KEY_PREFIX",
    "check_photo_allowed",
    "delete_photo_files",
    "drop_photo_rows",
    "lock_return",
    "read_photo",
    "store_photo",
]
