import uuid
from collections.abc import AsyncGenerator, Generator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_active_superuser
from app.api.routes import suppliers as suppliers_routes
from app.core.config import settings
from app.core.db import get_db
from app.features.base.crud import RecordNotFoundError
from app.features.integrations.crud.supplier_sync import supplier_sync_log_crud
from app.features.integrations.models.supplier import SupplierKind
from app.features.integrations.models.supplier_sync import SyncStatus
from app.features.integrations.services.supplier_sync_orchestrator import (
    SupplierSyncOrchestrator,
)
from app.main import app


class DummySupplierAdapter:
    def __init__(
        self,
        *,
        name: str,
        display_name: str,
        sync_enabled: bool,
        configured: bool,
        default_categories: list[str] | None = None,
    ) -> None:
        self.name = name
        self.supplier_display_name = display_name
        self._sync_enabled = sync_enabled
        self._configured = configured
        self.default_categories = default_categories or []

    def is_sync_enabled(self) -> bool:
        return self._sync_enabled

    def is_configured(self) -> bool:
        return self._configured


def _supplier_row(code: str = "demo_supplier", **overrides: object) -> SimpleNamespace:
    fields: dict[str, object] = {
        "code": code,
        "name": "Demo Supplier",
        "kind": SupplierKind.API,
        "adapter_key": "demo",
        "is_active": True,
        "sync_enabled": True,
        "is_domestic": False,
        "default_categories": [],
        "column_mapping": None,
        "price_currency": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _install_api_supplier(
    monkeypatch: pytest.MonkeyPatch, adapter: DummySupplierAdapter
) -> None:
    monkeypatch.setattr(
        suppliers_routes, "load_supplier", AsyncMock(return_value=_supplier_row())
    )
    monkeypatch.setattr(suppliers_routes, "has_adapter", lambda _key: True)
    monkeypatch.setattr(suppliers_routes, "adapter_for_supplier", lambda _row: adapter)


@pytest.fixture
def current_superuser() -> SimpleNamespace:
    return SimpleNamespace(id="admin", is_superuser=True, is_active=True)


@pytest.fixture
def db_session() -> SimpleNamespace:
    return SimpleNamespace()


@pytest.fixture(autouse=True)
def override_dependencies(
    current_superuser: SimpleNamespace,
    db_session: SimpleNamespace,
) -> Generator[None, None, None]:
    async def _override_current_superuser() -> SimpleNamespace:
        return current_superuser

    async def _override_get_db() -> AsyncGenerator[SimpleNamespace, None]:
        yield db_session

    app.dependency_overrides[get_current_active_superuser] = _override_current_superuser
    app.dependency_overrides[get_db] = _override_get_db
    yield
    app.dependency_overrides.clear()


def test_get_supplier_unknown_returns_error_payload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(suppliers_routes, "load_supplier", AsyncMock(return_value=None))
    monkeypatch.setattr(
        suppliers_routes,
        "list_supplier_rows",
        AsyncMock(
            return_value=[
                SimpleNamespace(code="ingram_micro"),
                SimpleNamespace(code="demo_supplier"),
            ]
        ),
    )

    response = client.get("/api/v1/suppliers/unknown/config")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "supplier.not_found",
            "message": "Unknown supplier.",
            "details": {
                "supplier_name": "unknown",
                "registered": ["ingram_micro", "demo_supplier"],
            },
        }
    }


def test_sync_on_a_manual_supplier_returns_not_api(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A generic (manual) supplier has nothing to synchronize."""
    monkeypatch.setattr(
        suppliers_routes,
        "load_supplier",
        AsyncMock(
            return_value=_supplier_row(
                "generic_fr", kind=SupplierKind.MANUAL, adapter_key=None
            )
        ),
    )

    response = client.post("/api/v1/suppliers/generic_fr/sync/products", json={})

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "supplier.not_api"
    assert body["error"]["details"] == {
        "supplier_name": "generic_fr",
        "kind": "manual",
        "adapter_key": None,
    }


def test_trigger_product_sync_disabled_returns_error_payload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = DummySupplierAdapter(
        name="demo_supplier",
        display_name="Demo Supplier",
        sync_enabled=False,
        configured=True,
    )
    _install_api_supplier(monkeypatch, adapter)

    response = client.post("/api/v1/suppliers/demo/sync/products", json={})

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "supplier.sync.disabled",
            "message": "This supplier's synchronisation is switched off.",
            "details": {"supplier_name": "demo_supplier"},
        }
    }


def test_trigger_inventory_sync_not_configured_returns_error_payload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = DummySupplierAdapter(
        name="demo_supplier",
        display_name="Demo Supplier",
        sync_enabled=True,
        configured=False,
    )
    _install_api_supplier(monkeypatch, adapter)

    response = client.post("/api/v1/suppliers/demo/sync/inventory", json={})

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "supplier.credentials.not_configured",
            "message": "This supplier's credentials are not configured.",
            "details": {"supplier_name": "demo_supplier"},
        }
    }


def test_trigger_inventory_sync_queue_failure_returns_error_payload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = DummySupplierAdapter(
        name="demo_supplier",
        display_name="Demo Supplier",
        sync_enabled=True,
        configured=True,
    )
    _install_api_supplier(monkeypatch, adapter)
    monkeypatch.setattr(
        suppliers_routes,
        "trigger_inventory_refresh",
        AsyncMock(side_effect=RuntimeError("queue down")),
    )

    response = client.post(
        "/api/v1/suppliers/demo/sync/inventory",
        json={"skus": ["SKU-1"]},
    )

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "supplier.sync.queue_failed",
            "message": "The synchronisation could not be queued (see the server log).",
            "details": {
                "supplier_name": "demo_supplier",
                "sync_type": "inventory",
            },
        }
    }


def test_import_file_rejects_missing_mapping(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        suppliers_routes,
        "load_supplier",
        AsyncMock(
            return_value=_supplier_row(
                "generic_fr", kind=SupplierKind.FILE, adapter_key=None
            )
        ),
    )

    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file",
        files={"file": ("catalogue.csv", b"ref;nom\nA1;Produit A\n", "text/csv")},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "supplier.import.mapping_invalid"
    assert body["error"]["details"]["headers"] == ["ref", "nom"]


def test_import_file_dry_run_reports_parsed_rows(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        suppliers_routes,
        "load_supplier",
        AsyncMock(
            return_value=_supplier_row(
                "generic_fr",
                kind=SupplierKind.FILE,
                adapter_key=None,
                price_currency="EUR",
                column_mapping={
                    "supplier_sku": "ref",
                    "name": "nom",
                    "price": "prix",
                    "quantity": "stock",
                },
            )
        ),
    )
    content = b"ref;nom;prix;stock\nA1;Produit A;1 234,50;3\nA2;;10;1\n"
    # The resolution step reads the catalog: stubbed, the DB is a namespace here.
    preview = AsyncMock(
        return_value=(
            {"new": 1, "updated": 0, "adopted": 0, "ambiguous": 0, "skipped": 0},
            [
                {
                    "supplier_sku": "A1",
                    "name": "Produit A",
                    "action": "new",
                    "match_key": None,
                    "product_id": None,
                    "product_name": None,
                    "message": None,
                }
            ],
        )
    )
    monkeypatch.setattr(SupplierSyncOrchestrator, "preview_items", preview)
    # Category rules and the file's category table read the DB: stubbed too.
    monkeypatch.setattr(
        SupplierSyncOrchestrator, "load_category_rules", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(suppliers_routes, "describe_pairs", AsyncMock(return_value=[]))

    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file?dry_run=true",
        files={"file": ("catalogue.csv", content, "text/csv")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dry_run"] is True
    assert body["resolution"]["new"] == 1
    assert body["sample_resolutions"][0]["action"] == "new"
    assert body["parsed_products"] == 1
    assert body["rejected_rows"] == 1
    assert body["row_errors"][0]["row_number"] == 3
    assert body["sample"][0] == {
        "supplier_sku": "A1",
        "name": "Produit A",
        "manufacturer": None,
        "price": "1234.50",
        "currency": "EUR",
        "quantity": "3",
        "category": None,
        "subcategory": None,
    }


def _file_supplier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        suppliers_routes,
        "load_supplier",
        AsyncMock(
            return_value=_supplier_row(
                "generic_fr",
                kind=SupplierKind.FILE,
                adapter_key=None,
                price_currency="EUR",
                column_mapping={"supplier_sku": "ref", "name": "nom"},
            )
        ),
    )


def test_import_file_above_the_row_cap_returns_413(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file_supplier(monkeypatch)
    monkeypatch.setattr(settings, "SUPPLIER_FILE_IMPORT_MAX_ROWS", 1)

    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file",
        files={"file": ("catalogue.csv", b"ref;nom\nA1;X\nA2;Y\n", "text/csv")},
    )

    assert response.status_code == 413
    assert response.json()["error"] == {
        "code": "supplier.import.too_many_rows",
        "message": "The file has too many rows (2; at most 1).",
        "details": {"total_rows": 2, "limit": 1},
    }


def test_import_file_unreadable_returns_400(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file_supplier(monkeypatch)

    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file",
        files={"file": ("catalogue.xls", b"ref;nom\nA1;X\n", "text/plain")},
    )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "supplier.import.unreadable"
    assert error["details"] == {"filename": "catalogue.xls"}


def test_import_file_above_the_inline_limit_is_queued(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A large file is stored, logged and handed to the worker — not imported here."""
    _file_supplier(monkeypatch)
    monkeypatch.setattr(settings, "SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS", 1)
    log_id = uuid.uuid4()
    crud = supplier_sync_log_crud
    monkeypatch.setattr(
        crud, "create_sync_log", AsyncMock(return_value=SimpleNamespace(id=log_id))
    )
    monkeypatch.setattr(crud, "update", AsyncMock())
    complete = AsyncMock()
    monkeypatch.setattr(crud, "complete_sync", complete)
    storage = SimpleNamespace(put_bytes=AsyncMock(), delete=AsyncMock())
    monkeypatch.setattr(suppliers_routes, "get_file_storage", lambda: storage)
    trigger = AsyncMock(return_value="file_import_generic_fr_1")
    monkeypatch.setattr(suppliers_routes, "trigger_file_import", trigger)
    imported = AsyncMock()
    monkeypatch.setattr(suppliers_routes, "run_file_import", imported)

    content = b"ref;nom\nA1;Produit A\nA2;Produit B\n"
    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file",
        files={"file": ("catalogue.csv", content, "text/csv")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["queued"] is True
    assert body["job_id"] == "file_import_generic_fr_1"
    assert body["sync_log_id"] == str(log_id)
    assert body["total_rows"] == 2
    assert body["statistics"] == {}
    imported.assert_not_awaited()
    complete.assert_not_awaited()
    storage.put_bytes.assert_awaited_once()
    key = storage.put_bytes.await_args.kwargs["key"]
    assert key == f"supplier-imports/generic_fr/{log_id}/catalogue.csv"
    assert trigger.await_args is not None
    assert trigger.await_args.kwargs["mapping"] == {
        "supplier_sku": "ref",
        "name": "nom",
    }
    assert trigger.await_args.kwargs["publish_new"] is True


def test_import_file_queue_failure_returns_503_and_closes_the_log(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file_supplier(monkeypatch)
    monkeypatch.setattr(settings, "SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS", 1)
    log_id = uuid.uuid4()
    crud = supplier_sync_log_crud
    monkeypatch.setattr(
        crud, "create_sync_log", AsyncMock(return_value=SimpleNamespace(id=log_id))
    )
    complete = AsyncMock()
    monkeypatch.setattr(crud, "complete_sync", complete)
    storage = SimpleNamespace(put_bytes=AsyncMock(), delete=AsyncMock())
    monkeypatch.setattr(suppliers_routes, "get_file_storage", lambda: storage)
    monkeypatch.setattr(
        suppliers_routes,
        "trigger_file_import",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    response = client.post(
        "/api/v1/suppliers/generic_fr/import-file",
        files={"file": ("catalogue.csv", b"ref;nom\nA1;A\nA2;B\n", "text/csv")},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "supplier.import.queue_unavailable"
    assert complete.await_args is not None
    assert complete.await_args.kwargs["status"] is SyncStatus.FAILED
    storage.delete.assert_awaited_once()


def test_import_status_maps_the_sync_log(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file_supplier(monkeypatch)
    log_id = uuid.uuid4()
    log = SimpleNamespace(
        id=log_id,
        supplier_name="generic_fr",
        status=SyncStatus.PARTIAL,
        statistics={
            "new_products": 3,
            "updated_products": 0,
            "errors": 1,
            "rejected_rows": 2,
            "published_without_enrichment": 1,
            "source": "file",
            "filename": "gros.csv",
            "total_rows": 6,
            "parsed_products": 4,
            "row_errors": [{"row_number": 5, "message": "prix illisible"}],
            "sync_errors": [{"sku": "X", "error": "boom"}],
        },
        error_message=None,
        started_at=None,
        completed_at=None,
    )
    monkeypatch.setattr(supplier_sync_log_crud, "read", AsyncMock(return_value=log))

    response = client.get(f"/api/v1/suppliers/generic_fr/import-file/{log_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial"
    assert body["filename"] == "gros.csv"
    assert body["total_rows"] == 6
    assert body["parsed_products"] == 4
    assert body["rejected_rows"] == 2
    assert body["published_new"] is True
    assert body["row_errors"] == [{"row_number": 5, "message": "prix illisible"}]
    assert body["sync_errors"] == [{"sku": "X", "error": "boom"}]
    assert body["statistics"]["new_products"] == 3
    assert "row_errors" not in body["statistics"]
    assert "filename" not in body["statistics"]


def test_import_status_unknown_or_foreign_log_is_404(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file_supplier(monkeypatch)
    crud = supplier_sync_log_crud
    monkeypatch.setattr(crud, "read", AsyncMock(side_effect=RecordNotFoundError()))
    missing = client.get(f"/api/v1/suppliers/generic_fr/import-file/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "supplier.import.not_found"

    other = SimpleNamespace(
        id=uuid.uuid4(), supplier_name="someone_else", status=SyncStatus.SUCCESS
    )
    monkeypatch.setattr(crud, "read", AsyncMock(return_value=other))
    foreign = client.get(f"/api/v1/suppliers/generic_fr/import-file/{other.id}")
    assert foreign.status_code == 404
