"""Unit: reading a catalog file for an import (request and worker alike).

``read_catalog_file`` is the one path both the inline import and the queued
one take: antivirus, row cap, column mapping. No database: the row cap
setting and the scanner are stubbed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.features.integrations.services import file_import_run
from app.features.integrations.services.file_import_run import (
    CatalogMappingError,
    CatalogTooLargeError,
    read_catalog_file,
)
from app.features.integrations.suppliers.file_import import FileImportError

_CONTENT = b"ref;nom;prix\nA1;Produit A;12,50\nA2;Produit B;3\n"
_MAPPING = {"supplier_sku": "ref", "name": "nom", "price": "prix"}
#: Only the row cap setting reads the session, and it is stubbed.
_NO_DB: Any = None


class _CleanScanner:
    async def scan_bytes(self, _data: bytes) -> SimpleNamespace:
        return SimpleNamespace(is_clean=True, signature=None)


@pytest.fixture(autouse=True)
def _clean_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.features.attachment.antivirus.factory.get_antivirus_scanner",
        lambda: _CleanScanner(),
    )


def _row_cap(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    monkeypatch.setattr(
        file_import_run, "max_rows_setting", AsyncMock(return_value=limit)
    )


@pytest.mark.asyncio
async def test_a_catalog_file_is_read_then_mapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _row_cap(monkeypatch, 10)

    catalog = await read_catalog_file(_NO_DB, _CONTENT, "catalogue.csv", _MAPPING)

    assert catalog.total_rows == 2
    assert catalog.mapping == _MAPPING
    result = catalog.to_products(default_currency="eur")
    assert [p.supplier_sku for p in result.products] == ["A1", "A2"]
    assert {p.currency for p in result.products} == {"EUR"}
    assert result.errors == []


@pytest.mark.asyncio
async def test_a_file_over_the_row_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _row_cap(monkeypatch, 1)

    with pytest.raises(CatalogTooLargeError) as refused:
        await read_catalog_file(_NO_DB, _CONTENT, "catalogue.csv", _MAPPING)

    assert (refused.value.total_rows, refused.value.limit) == (2, 1)
    # The API answers it as is; the worker records it on the sync log.
    assert refused.value.code == "supplier.import.too_many_rows"
    assert refused.value.status_code == 413
    assert refused.value.details == {"total_rows": 2, "limit": 1}
    assert str(refused.value) == "The file has too many rows (2; at most 1)."


@pytest.mark.asyncio
async def test_the_mapping_is_checked_before_the_row_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _row_cap(monkeypatch, 1)

    with pytest.raises(CatalogMappingError) as refused:
        await read_catalog_file(
            _NO_DB, _CONTENT, "catalogue.csv", {**_MAPPING, "price": "Prix HT"}
        )

    assert refused.value.headers == ["ref", "nom", "prix"]
    assert len(refused.value.problems) == 1
    assert "Prix HT" in refused.value.problems[0]
    assert refused.value.code == "supplier.import.mapping_invalid"
    assert refused.value.status_code == 400
    assert refused.value.details == {
        "problems": refused.value.problems,
        "headers": ["ref", "nom", "prix"],
    }
    assert str(refused.value) == "Invalid column mapping."


@pytest.mark.asyncio
async def test_no_mapping_is_a_mapping_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _row_cap(monkeypatch, 10)

    with pytest.raises(CatalogMappingError) as refused:
        await read_catalog_file(_NO_DB, _CONTENT, "catalogue.csv", None)

    assert refused.value.problems


@pytest.mark.asyncio
async def test_an_unreadable_file_is_a_plain_file_import_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _row_cap(monkeypatch, 10)

    with pytest.raises(FileImportError) as refused:
        await read_catalog_file(_NO_DB, b"", "catalogue.csv", _MAPPING)

    assert not isinstance(refused.value, CatalogMappingError | CatalogTooLargeError)
    assert refused.value.code == "supplier.import.empty_file"
    assert str(refused.value) == "The file is empty."
