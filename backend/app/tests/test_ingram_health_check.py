"""The Ingram health probe says why it failed with a catalogued code."""

from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.features.integrations.suppliers.base import SupplierConfig
from app.features.integrations.suppliers.ingram_micro import IngramMicroAdapter


def _adapter(
    monkeypatch: pytest.MonkeyPatch, *, configured: bool
) -> IngramMicroAdapter:
    monkeypatch.setattr(
        IngramMicroAdapter, "credentials_present", classmethod(lambda cls: configured)
    )
    monkeypatch.setattr(settings, "INGRAM_SYNC_ENABLED", True)
    service = AsyncMock()
    return IngramMicroAdapter(
        SupplierConfig(
            code="ingram", display_name="Ingram", adapter_key="ingram_micro"
        ),
        service=service,
    )


@pytest.mark.asyncio
async def test_missing_credentials_are_coded(monkeypatch: pytest.MonkeyPatch) -> None:
    health = await _adapter(monkeypatch, configured=False).health_check()
    assert (health.healthy, health.configured) == (False, False)
    assert health.code == "supplier.credentials.not_configured"
    assert health.details == {"supplier_name": "ingram"}
    assert health.message == "This supplier's credentials are not configured."


@pytest.mark.asyncio
async def test_switched_off_sync_is_coded(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _adapter(monkeypatch, configured=True)
    monkeypatch.setattr(settings, "INGRAM_SYNC_ENABLED", False)
    health = await adapter.health_check()
    assert (health.healthy, health.configured) == (False, True)
    assert health.code == "supplier.sync.disabled"


@pytest.mark.asyncio
async def test_failed_probe_is_coded_with_its_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _adapter(monkeypatch, configured=True)
    adapter.service.get_product_catalog = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("timeout")
    )
    health = await adapter.health_check()
    assert (health.healthy, health.configured) == (False, True)
    assert health.code == "supplier.health.api_failed"
    assert health.details == {"supplier_name": "ingram", "error": "timeout"}
    assert health.message == "API connectivity test failed: timeout."


@pytest.mark.asyncio
async def test_answering_probe_has_no_code(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _adapter(monkeypatch, configured=True)
    adapter.service.get_product_catalog = AsyncMock(  # type: ignore[method-assign]
        return_value=[object()]
    )
    health = await adapter.health_check()
    assert health.healthy is True
    assert health.code is None
    assert health.details == {"test_products": 1}
