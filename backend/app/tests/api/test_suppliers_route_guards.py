import uuid
from collections.abc import AsyncIterator, Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.routes import suppliers as suppliers_routes
from app.core.db import get_db
from app.core.errors import AppError
from app.features.integrations.suppliers.base import (
    NormalizedPricing,
    NormalizedProductData,
    SupplierAdapter,
    SupplierConfig,
    SupplierHealth,
)
from app.features.user.models.user import User
from app.main import app
from app.tests.utils.routes import example_path, methods


class FakeAdapter(SupplierAdapter):
    adapter_key = "demo"
    display_name = "Demo Supplier"

    def is_sync_enabled(self) -> bool:
        return True

    def is_configured(self) -> bool:
        return False

    async def fetch_catalog(
        self, category: str, **filters: Any
    ) -> AsyncIterator[list[NormalizedProductData]]:
        del category, filters
        if False:
            yield []

    async def fetch_price_and_availability(
        self, skus: list[str]
    ) -> dict[str, NormalizedPricing]:
        del skus
        return {}

    async def health_check(self) -> SupplierHealth:
        return SupplierHealth(
            healthy=False,
            configured=False,
            message="Not used in this test",
        )


@pytest.mark.anyio
async def test_trigger_inventory_sync_requires_configured_supplier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_user = User(
        email="admin@example.com",
        hashed_password="hashed-password",
        is_superuser=True,
    )

    trigger_inventory_refresh_mock = AsyncMock()
    monkeypatch.setattr(
        suppliers_routes,
        "trigger_inventory_refresh",
        trigger_inventory_refresh_mock,
    )
    adapter = FakeAdapter(
        SupplierConfig(
            code="demo_supplier", display_name="Demo Supplier", adapter_key="demo"
        )
    )

    with pytest.raises(AppError) as exc_info:
        await suppliers_routes.trigger_inventory_sync(
            adapter=adapter,
            request=suppliers_routes.InventoryRefreshRequest(skus=["SKU-1"]),
            _current_user=current_user,
        )

    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "supplier.credentials.not_configured"
    assert exc_info.value.message == "This supplier's credentials are not configured."
    assert exc_info.value.details == {"supplier_name": "demo_supplier"}
    trigger_inventory_refresh_mock.assert_not_awaited()


#: The routes that look the supplier of their path up (``SupplierDep``).
SUPPLIER_ROUTES = [
    (method, route.path)
    for route in suppliers_routes.router.routes
    if isinstance(route, APIRoute) and "{supplier_name}" in route.path
    for method in methods(route)
]


@pytest.fixture
def no_lookup(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """A database that fails the test if touched, and supplier lookups that
    fail it too: a refused caller is refused before either."""
    touched = AssertionError("the supplier was looked up before the guard")
    monkeypatch.setattr(
        suppliers_routes, "load_supplier", AsyncMock(side_effect=touched)
    )
    monkeypatch.setattr(
        suppliers_routes, "list_supplier_rows", AsyncMock(side_effect=touched)
    )
    session = MagicMock()
    for name in ("exec", "execute", "get", "scalar"):
        setattr(session, name, AsyncMock(side_effect=touched))

    async def _db() -> AsyncIterator[Any]:
        yield session

    app.dependency_overrides[get_db] = _db
    yield
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.usefixtures("no_lookup")
@pytest.mark.parametrize(("method", "path"), SUPPLIER_ROUTES)
def test_an_anonymous_caller_learns_nothing_of_the_suppliers(
    client: TestClient, method: str, path: str
) -> None:
    """Security review 2026-12: the supplier was looked up before the
    superuser check, and the 404 of an unknown code listed the registered
    ones to anyone."""
    response = client.request(method, "/api/v1" + example_path(path))

    assert response.status_code == 401
    assert "registered" not in response.text


@pytest.mark.usefixtures("no_lookup")
@pytest.mark.parametrize(("method", "path"), SUPPLIER_ROUTES)
def test_a_customer_learns_nothing_of_the_suppliers(
    client: TestClient, method: str, path: str
) -> None:
    customer = User(id=uuid.uuid4(), email="customer@example.com", hashed_password="x")

    async def _customer() -> User:
        return customer

    app.dependency_overrides[get_current_user] = _customer

    response = client.request(method, "/api/v1" + example_path(path))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "auth.superuser.required"
