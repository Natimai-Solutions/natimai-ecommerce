"""S3-backed FileStorage. boto3 is imported lazily so non-S3 deployments
(and tests with mocked storage) do not require the dependency at import time.
"""

from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.features.attachment.storage.base import (
    FileStorage,
    PresignedDownload,
    PresignedUpload,
    StorageError,
)


def _build_s3_client() -> Any:
    """Build s3 client."""
    try:
        import boto3  # type: ignore[import-untyped]
    except ImportError as e:
        raise StorageError(
            "boto3 is required for the S3 storage backend. "
            "Add it to your dependencies (already in pyproject.toml — run `uv sync`)."
        ) from e

    from botocore.config import Config  # type: ignore[import-untyped]

    return boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY_ID,
        aws_secret_access_key=settings.S3_SECRET_KEY_ID,
        region_name=settings.S3_REGION,
        config=s3_client_config(Config),
    )


def s3_client_config(config_cls: Any) -> Any:
    """Client options that work on AWS S3 and on S3-compatible stores.

    Cloudflare R2 (and MinIO, Scaleway...) speak SigV4 only and are reached
    through ``S3_ENDPOINT_URL``: path-style addressing keeps every URL on that
    one host (the origin the CSP and the bucket's CORS rules name), and
    checksums are sent only when an operation requires them — recent botocore
    adds CRC32 trailers by default, which not every compatible store accepts.
    """
    return config_cls(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        retries={"max_attempts": 5, "mode": "standard"},
        connect_timeout=10,
        read_timeout=60,
    )


class S3FileStorage(FileStorage):
    """Represents s3 file storage."""

    def __init__(
        self,
        *,
        bucket: str | None = None,
        client: Any | None = None,
    ) -> None:
        """Initialize the s3 file storage instance."""
        resolved_bucket = bucket or settings.S3_BUCKET_NAME
        if not resolved_bucket:
            raise StorageError("S3_BUCKET_NAME is required for the S3 backend")

        self.bucket = resolved_bucket
        self.client = client or _build_s3_client()

    def generate_upload_url(
        self,
        *,
        key: str,
        content_type: str,
        max_bytes: int,
        ttl_seconds: int,
    ) -> PresignedUpload:
        """Generate upload url."""
        url = self.client.generate_presigned_url(
            ClientMethod="put_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ContentType": content_type,
            },
            ExpiresIn=ttl_seconds,
        )
        return PresignedUpload(
            url=url,
            method="PUT",
            headers={"Content-Type": content_type},
            expires_in=ttl_seconds,
        )

    def generate_download_url(
        self,
        *,
        key: str,
        ttl_seconds: int,
        filename: str | None = None,
    ) -> PresignedDownload:
        """Generate download url."""
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'

        url = self.client.generate_presigned_url(
            ClientMethod="get_object",
            Params=params,
            ExpiresIn=ttl_seconds,
        )
        return PresignedDownload(url=url, expires_in=ttl_seconds)

    async def head(self, *, key: str) -> dict[str, Any] | None:
        """Execute head."""
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except Exception:
            return None
        return {
            "size": response.get("ContentLength"),
            "content_type": response.get("ContentType"),
        }

    async def get_bytes(self, *, key: str) -> bytes:
        """Get bytes."""
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except Exception as e:
            raise StorageError(f"Failed to fetch S3 object {key}: {e}") from e
        body = response["Body"]
        data = body.read()
        if isinstance(data, bytes):
            return data
        if isinstance(data, bytearray):
            return bytes(data)
        raise StorageError(f"Unexpected S3 payload type for {key}: {type(data)!r}")

    async def put_bytes(
        self, *, key: str, data: bytes, content_type: str | None = None
    ) -> None:
        """Store ``data`` under ``key``."""
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key, "Body": data}
        if content_type:
            params["ContentType"] = content_type
        try:
            self.client.put_object(**params)
        except Exception as e:
            raise StorageError(f"Failed to store S3 object {key}: {e}") from e

    async def delete(self, *, key: str) -> None:
        """Execute delete."""
        self.client.delete_object(Bucket=self.bucket, Key=key)
