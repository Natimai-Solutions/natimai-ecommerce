"""Catalogue files fetched from a supplier URL (R4 / S3)."""

from __future__ import annotations

import socket
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import httpx2
import pytest
from cryptography.fernet import Fernet

from app.core import secrets_box
from app.core.config import settings
from app.core.errors import AppError
from app.features.integrations.suppliers import file_feed
from app.features.integrations.suppliers.base import SupplierConfig
from app.features.integrations.suppliers.file_feed import FeedError, FileFeedAdapter

CSV = "ref;nom;prix;stock\nF-1;Téléphone A;150,00;4\nF-2;Téléphone B;200;0\n"
MAPPING = {"supplier_sku": "ref", "name": "nom", "price": "prix", "quantity": "stock"}


def _adapter(
    handler: Any,
    *,
    auth_mode: str = "none",
    credentials: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
    mapping: dict[str, str] | None = None,
) -> FileFeedAdapter:
    config = SupplierConfig(
        code="foxway",
        display_name="Foxway",
        adapter_key="file_feed",
        column_mapping=MAPPING if mapping is None else mapping,
        price_currency="EUR",
        settings={
            "feed_url": "https://feed.example/stock.csv",
            "auth_mode": auth_mode,
            **(extra or {}),
        },
        credentials=credentials or {},
    )
    adapter = FileFeedAdapter(config)
    adapter.transport = httpx2.MockTransport(handler)
    return adapter


@pytest.fixture(autouse=True)
def _public_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test host names do not resolve: the SSRF guard is tested apart."""
    monkeypatch.setattr(file_feed, "check_public_https_url", AsyncMock())


# -- encrypted credentials ------------------------------------------------


def test_credentials_round_trip_and_key_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", old)
    token = secrets_box.encrypt_json({"username": "u", "password": "s3cr3t-Pw"})
    assert "s3cr3t" not in token
    assert secrets_box.decrypt_json(token) == {"username": "u", "password": "s3cr3t-Pw"}

    # New key first, old one kept for reading: stored values still decrypt.
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", f"{new},{old}")
    assert secrets_box.decrypt_json(token)["password"] == "s3cr3t-Pw"
    # Old key gone: unreadable reads as absent, never raises.
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", new)
    assert secrets_box.decrypt_json(token) == {}


def test_no_key_refuses_to_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", None)
    assert secrets_box.secrets_key_configured() is False
    with pytest.raises(AppError) as refused:
        secrets_box.encrypt_json({"username": "u", "password": "p"})
    assert refused.value.code == "secrets.no_key"
    assert secrets_box.decrypt_json("anything") == {}


# -- SSRF guard -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "resolved", "code"),
    [
        ("http://feed.example/x.csv", "93.184.216.34", "address_not_https"),
        ("https://localhost/x.csv", "127.0.0.1", "address_private"),
        ("https://intranet.example/x.csv", "10.0.0.5", "address_private"),
        ("https://meta.example/x.csv", "169.254.169.254", "address_private"),
        ("https://v6.example/x.csv", "::1", "address_private"),
    ],
)
async def test_guard_refuses_plain_http_and_private_networks(
    monkeypatch: pytest.MonkeyPatch, url: str, resolved: str, code: str
) -> None:
    async def fake_resolve(*_args: Any, **_kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (resolved, 443))]

    loop = __import__("asyncio").get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_resolve)
    with pytest.raises(FeedError) as refused:
        await _real_guard(url)
    assert refused.value.code == f"supplier.feed.{code}"


@pytest.mark.asyncio
async def test_guard_refuses_a_host_that_does_not_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror("Name or service not known")

    loop = __import__("asyncio").get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_resolve)
    with pytest.raises(FeedError) as refused:
        await _real_guard("https://nowhere.example/x.csv")
    assert refused.value.code == "supplier.feed.host_not_found"
    assert refused.value.details == {"host": "nowhere.example"}
    assert str(refused.value) == "Host not found: nowhere.example."


@pytest.mark.asyncio
async def test_guard_accepts_a_public_https_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(*_args: Any, **_kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))]

    loop = __import__("asyncio").get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_resolve)
    await _real_guard("https://feed.example/x.csv")


_GUARD = file_feed.check_public_https_url


async def _real_guard(url: str) -> None:
    await _GUARD(url)


# -- download and parsing -------------------------------------------------


@pytest.mark.asyncio
async def test_catalogue_is_read_through_the_mapping() -> None:
    adapter = _adapter(lambda request: httpx2.Response(200, text=CSV))
    pages = [page async for page in adapter.fetch_catalog("feed")]
    (products,) = pages
    assert [p.supplier_sku for p in products] == ["F-1", "F-2"]
    assert products[0].price == Decimal("150.00")
    assert products[0].currency == "EUR"
    assert adapter.is_configured() is True
    assert adapter.supports_live_availability is False
    assert await adapter.fetch_price_and_availability(["F-1"]) == {}


@pytest.mark.asyncio
async def test_basic_auth_is_sent() -> None:
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx2.Response(200, text=CSV)

    adapter = _adapter(
        handler, auth_mode="basic", credentials={"username": "u", "password": "p"}
    )
    await adapter.download()
    assert seen[0].startswith("Basic ")


@pytest.mark.asyncio
async def test_form_login_then_download_with_its_cookie() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/login":
            assert b"email=u" in request.content
            return httpx2.Response(
                302,
                headers={"location": "/home", "set-cookie": "session=ok; Path=/"},
            )
        if request.url.path == "/home":
            return httpx2.Response(200, text="welcome")
        if request.headers.get("cookie") != "session=ok":
            return httpx2.Response(403)
        return httpx2.Response(302, headers={"location": "/files/stock.csv"})

    def final(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/files/stock.csv":
            return httpx2.Response(200, text=CSV)
        return handler(request)

    adapter = _adapter(
        final,
        auth_mode="form",
        credentials={"username": "u", "password": "p"},
        extra={
            "login_url": "https://feed.example/login",
            "username_field": "email",
            "password_field": "pwd",
        },
    )
    content, name = await adapter.download()
    assert content.decode() == CSV
    assert name == "feed.csv"


@pytest.mark.asyncio
async def test_errors_are_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    denied = _adapter(lambda request: httpx2.Response(401))
    with pytest.raises(FeedError) as refused:
        await denied.download()
    assert refused.value.code == "supplier.feed.http_error"
    assert refused.value.details == {"status": 401}
    assert str(refused.value) == "The server answered HTTP 401."
    assert refused.value.status_code == 502

    monkeypatch.setattr(settings, "SUPPLIER_FEED_MAX_BYTES", 10)
    big = _adapter(lambda request: httpx2.Response(200, text=CSV))
    with pytest.raises(FeedError) as refused:
        await big.download()
    assert refused.value.code == "supplier.feed.too_large"
    assert refused.value.details == {"max_mb": 0}

    no_login = _adapter(lambda request: httpx2.Response(200), auth_mode="basic")
    assert "credentials missing" in no_login.configuration_problems()
    with pytest.raises(FeedError) as refused:
        await no_login.download()
    assert refused.value.code == "supplier.feed.misconfigured"
    assert refused.value.details == {"problems": "credentials missing"}
    assert str(refused.value) == "Feed misconfigured: credentials missing."


@pytest.mark.asyncio
async def test_xls_is_refused_with_a_clear_message() -> None:
    adapter = _adapter(
        lambda request: httpx2.Response(200, content=b"\xd0\xcf\x11\xe0"),
        extra={"feed_url": "https://feed.example/stock.xls"},
    )
    with pytest.raises(FeedError) as refused:
        [page async for page in adapter.fetch_catalog("feed")]
    # The reader's own code, for the admin to say why in its language.
    assert refused.value.code == "supplier.import.xls_unsupported"
    assert ".xls" in str(refused.value)


@pytest.mark.asyncio
async def test_an_incomplete_mapping_does_not_stop_the_download() -> None:
    """The file is still read for its headers (to fix the mapping); only the
    import refuses it, with the mapping's problems."""
    adapter = _adapter(
        lambda request: httpx2.Response(200, text=CSV),
        mapping={"supplier_sku": "ref", "price": "prix"},
    )
    assert adapter.configuration_problems() == ["Required field “name” is not mapped"]
    assert adapter.is_configured() is False

    headers, _rows, total = await adapter.inspect()
    assert headers == ["ref", "nom", "prix", "stock"]
    assert total == 2

    with pytest.raises(FeedError) as refused:
        [page async for page in adapter.fetch_catalog("feed")]
    assert refused.value.code == "supplier.feed.mapping_mismatch"
    assert refused.value.details == {"problems": "Required field “name” is not mapped"}
    assert refused.value.status_code == 502

    health = await adapter.health_check()
    assert health.healthy is False
    assert health.configured is False
    # Coded, for the admin to say it in its own language.
    assert health.code == "supplier.feed.misconfigured"
    assert health.details == {"problems": "Required field “name” is not mapped"}
    assert health.message == "Feed misconfigured: Required field “name” is not mapped."


@pytest.mark.asyncio
async def test_health_probe_reads_only_the_start() -> None:
    adapter = _adapter(lambda request: httpx2.Response(200, text=CSV * 5000))
    health = await adapter.health_check()
    assert health.healthy is True
    assert health.code is None
    assert health.details["probe_bytes"] <= file_feed.HEALTH_PROBE_BYTES


@pytest.mark.asyncio
async def test_failed_health_probe_keeps_the_feed_error_code() -> None:
    adapter = _adapter(lambda request: httpx2.Response(503))
    health = await adapter.health_check()
    assert health.healthy is False
    assert health.configured is True
    assert health.code == "supplier.feed.http_error"
    assert health.details == {"status": 503}
    assert health.message == "The server answered HTTP 503."
