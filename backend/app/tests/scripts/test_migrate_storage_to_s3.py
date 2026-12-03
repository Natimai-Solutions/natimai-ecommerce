"""Copy of the local file storage into an S3-compatible bucket (R2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import boto3  # type: ignore[import-untyped]
import pytest
from botocore.config import Config  # type: ignore[import-untyped]

from app.features.attachment.storage.s3 import s3_client_config
from app.scripts.migrate_storage_to_s3 import local_files, migrate


class FakeBucketClient:
    """The few S3 client calls the script makes, over a dict."""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects: dict[str, bytes] = dict(objects or {})
        self.content_types: dict[str, str] = {}
        self.fail_on: set[str] = set()

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        if Key not in self.objects:
            raise KeyError(Key)
        return {"ContentLength": len(self.objects[Key])}

    def upload_file(
        self,
        filename: str,
        bucket: str,
        key: str,
        ExtraArgs: dict[str, str],  # noqa: N803
    ) -> None:
        if key in self.fail_on:
            raise RuntimeError("network down")
        self.objects[key] = Path(filename).read_bytes()
        self.content_types[key] = ExtraArgs["ContentType"]


@pytest.fixture
def volume(tmp_path: Path) -> Path:
    files = {
        "payments/p1/order.pdf": b"%PDF-1.7 order",
        "media/a1/640.webp": b"RIFF webp",
        "supplier-imports/tmp.csv": b"sku;price",
    }
    for key, data in files.items():
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return tmp_path


REFERENCED = {
    "payments/p1/order.pdf": "application/pdf",
    "media/a1/640.webp": "image/webp",
}


def test_local_files_are_keyed_like_the_storage(volume: Path) -> None:
    assert sorted(local_files(volume)) == [
        "media/a1/640.webp",
        "payments/p1/order.pdf",
        "supplier-imports/tmp.csv",
    ]
    assert local_files(volume / "absent") == {}


def test_dry_run_writes_nothing(volume: Path) -> None:
    client = FakeBucketClient()
    report = migrate(
        client=client,
        bucket="b",
        files=local_files(volume),
        referenced=REFERENCED,
        apply=False,
    )
    assert client.objects == {}
    assert len(report.copied) == 3
    assert report.unreferenced == ["supplier-imports/tmp.csv"]
    assert report.ok


def test_apply_copies_with_the_recorded_content_type(volume: Path) -> None:
    client = FakeBucketClient()
    report = migrate(
        client=client,
        bucket="b",
        files=local_files(volume),
        referenced=REFERENCED,
        apply=True,
    )
    assert report.ok
    assert client.objects["payments/p1/order.pdf"] == b"%PDF-1.7 order"
    assert client.content_types == {
        "media/a1/640.webp": "image/webp",
        "payments/p1/order.pdf": "application/pdf",
        "supplier-imports/tmp.csv": "text/csv",
    }


def test_rerun_skips_what_is_already_there(volume: Path) -> None:
    client = FakeBucketClient()
    files = local_files(volume)
    migrate(client=client, bucket="b", files=files, referenced=REFERENCED, apply=True)
    report = migrate(
        client=client, bucket="b", files=files, referenced=REFERENCED, apply=True
    )
    assert report.copied == []
    assert len(report.present) == 3


def test_a_truncated_object_is_copied_again(volume: Path) -> None:
    client = FakeBucketClient({"payments/p1/order.pdf": b"%PDF"})
    report = migrate(
        client=client,
        bucket="b",
        files=local_files(volume),
        referenced=REFERENCED,
        apply=True,
    )
    assert "payments/p1/order.pdf" in report.copied
    assert client.objects["payments/p1/order.pdf"] == b"%PDF-1.7 order"


def test_failures_and_missing_files_fail_the_run(volume: Path) -> None:
    client = FakeBucketClient({"media/gone-but-in-bucket/640.webp": b"x"})
    client.fail_on.add("payments/p1/order.pdf")
    referenced = {
        **REFERENCED,
        "media/gone-but-in-bucket/640.webp": "image/webp",
        "payments/lost/scan.pdf": "application/pdf",
    }
    report = migrate(
        client=client,
        bucket="b",
        files=local_files(volume),
        referenced=referenced,
        apply=True,
    )
    assert [key for key, _ in report.failed] == ["payments/p1/order.pdf"]
    assert report.missing == ["payments/lost/scan.pdf"]
    assert not report.ok


def test_client_config_presigns_r2_urls_on_the_endpoint_host() -> None:
    """Path-style SigV4, no checksum parameter: the URL the browser PUTs to
    stays on the endpoint origin the CSP and the bucket CORS allow."""
    client = boto3.client(
        "s3",
        endpoint_url="https://acct.r2.cloudflarestorage.com",
        aws_access_key_id="key",
        aws_secret_access_key="secret",
        region_name="auto",
        config=s3_client_config(Config),
    )
    url = client.generate_presigned_url(
        ClientMethod="put_object",
        Params={"Bucket": "files", "Key": "payments/p/a.pdf", "ContentType": "x/y"},
        ExpiresIn=300,
    )
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.netloc == "acct.r2.cloudflarestorage.com"
    assert parts.path == "/files/payments/p/a.pdf"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert "/auto/s3/" in query["X-Amz-Credential"][0]
    assert not any(name.lower().startswith("x-amz-checksum") for name in query)
    assert not any("checksum" in name.lower() for name in query)
