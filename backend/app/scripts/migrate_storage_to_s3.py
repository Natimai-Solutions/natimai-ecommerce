"""Copy the local file storage into the S3 bucket (Cloudflare R2, AWS...).

Moving from ``FILE_STORAGE_BACKEND=local`` to ``s3`` keeps every storage key:
a payment document stored at ``payments/<id>/<file>`` on the volume is read at
the same key in the bucket. This script copies the volume's files to those
keys, then checks that every file the database points at is in the bucket.

    # 1. dry run: what would be copied, what is missing (changes nothing)
    docker compose exec -T api python -m app.scripts.migrate_storage_to_s3
    # 2. copy
    docker compose exec -T api python -m app.scripts.migrate_storage_to_s3 --apply

The ``S3_*`` settings must be set; ``FILE_STORAGE_BACKEND`` may still be
``local`` (copy first, switch after). Re-running is safe: an object already in
the bucket with the same size is skipped. Nothing is deleted, locally or in the
bucket. Exits non-zero when a copy failed or when a file the database
references is in neither place.
"""

from __future__ import annotations

import argparse
import asyncio
import mimetypes
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.db import engine
from app.features.attachment.storage.s3 import S3FileStorage
from app.features.media.models import MediaAsset
from app.features.messaging.models import ConversationAttachment
from app.features.payment.models.payment_attachment import PaymentAttachment

DEFAULT_CONTENT_TYPE = "application/octet-stream"


@dataclass
class Report:
    """What the run found and did."""

    copied: list[str] = field(default_factory=list)
    present: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    #: Referenced by the database, neither on the volume nor in the bucket.
    missing: list[str] = field(default_factory=list)
    #: On the volume, referenced by nothing (temporary imports, leftovers).
    unreferenced: list[str] = field(default_factory=list)
    copied_bytes: int = 0

    @property
    def ok(self) -> bool:
        """True when nothing failed and nothing is missing."""
        return not self.failed and not self.missing


async def referenced_keys(session: AsyncSession) -> dict[str, str]:
    """Every storage key the database points at, with its content type."""
    keys: dict[str, str] = {}
    for key, mime in await session.exec(
        select(PaymentAttachment.file_key, PaymentAttachment.mimetype)
    ):
        keys[key] = mime or DEFAULT_CONTENT_TYPE
    for key, mime in await session.exec(
        select(ConversationAttachment.object_key, ConversationAttachment.mime)
    ):
        keys[key] = mime or DEFAULT_CONTENT_TYPE
    for variants in await session.exec(select(col(MediaAsset.variants))):
        for variant in variants or []:
            if variant.get("key"):
                keys[str(variant["key"])] = "image/webp"
    return keys


def local_files(root: Path) -> dict[str, Path]:
    """Files under the local storage root, by storage key."""
    if not root.is_dir():
        return {}
    return {
        path.relative_to(root).as_posix(): path
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def object_size(client: Any, bucket: str, key: str) -> int | None:
    """Size of ``key`` in the bucket, None when absent."""
    try:
        response = client.head_object(Bucket=bucket, Key=key)
    except Exception:
        return None
    size = response.get("ContentLength")
    return int(size) if size is not None else None


def migrate(
    *,
    client: Any,
    bucket: str,
    files: dict[str, Path],
    referenced: dict[str, str],
    apply: bool,
) -> Report:
    """Copy ``files`` to the bucket (``apply``) and check ``referenced``."""
    report = Report()
    for key, path in files.items():
        size = path.stat().st_size
        if object_size(client, bucket, key) == size:
            report.present.append(key)
            continue
        if key not in referenced:
            report.unreferenced.append(key)
        content_type = (
            referenced.get(key)
            or mimetypes.guess_type(path.name)[0]
            or DEFAULT_CONTENT_TYPE
        )
        if not apply:
            report.copied.append(key)
            report.copied_bytes += size
            continue
        try:
            client.upload_file(
                str(path), bucket, key, ExtraArgs={"ContentType": content_type}
            )
        except Exception as e:
            report.failed.append((key, str(e)))
            continue
        stored = object_size(client, bucket, key)
        if stored != size:
            report.failed.append((key, f"size {stored} in the bucket, {size} locally"))
            continue
        report.copied.append(key)
        report.copied_bytes += size
    for key in sorted(referenced):
        if key in files:
            continue
        if object_size(client, bucket, key) is None:
            report.missing.append(key)
    return report


def print_report(report: Report, *, apply: bool) -> None:
    """Human-readable summary."""
    verb = "copied" if apply else "to copy"
    megabytes = report.copied_bytes / (1024 * 1024)
    print(f"{len(report.copied)} file(s) {verb} ({megabytes:.1f} MB)")
    print(f"{len(report.present)} file(s) already in the bucket")
    if report.unreferenced:
        print(
            f"{len(report.unreferenced)} local file(s) referenced by no row "
            "(copied anyway):"
        )
        for key in report.unreferenced[:20]:
            print(f"  {key}")
    if report.failed:
        print(f"{len(report.failed)} copy failure(s):")
        for key, error in report.failed:
            print(f"  {key}: {error}")
    if report.missing:
        print(
            f"{len(report.missing)} file(s) referenced by the database, "
            "found neither locally nor in the bucket:"
        )
        for key in report.missing:
            print(f"  {key}")
    if not apply and report.copied:
        print("Dry run: nothing was written. Re-run with --apply to copy.")


async def main(argv: list[str] | None = None) -> int:
    """Run the copy; return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--source",
        default=settings.FILE_STORAGE_LOCAL_ROOT,
        help="local storage root (default: FILE_STORAGE_LOCAL_ROOT)",
    )
    parser.add_argument("--apply", action="store_true", help="copy (default: dry run)")
    args = parser.parse_args(argv)

    storage = S3FileStorage()
    async with AsyncSession(engine) as session:
        referenced = await referenced_keys(session)
    report = migrate(
        client=storage.client,
        bucket=storage.bucket,
        files=local_files(Path(args.source)),
        referenced=referenced,
        apply=args.apply,
    )
    print(f"Bucket: {storage.bucket} ({settings.S3_ENDPOINT_URL or 'AWS'})")
    print_report(report, apply=args.apply)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
