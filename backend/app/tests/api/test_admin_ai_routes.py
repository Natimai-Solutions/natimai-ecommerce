"""The AI writing routes degrade cleanly without ``ANTHROPIC_API_KEY``: the
module gate closes, every route answers ``module.disabled`` (no crash, no
call), and the admin shows « blocked by ANTHROPIC_API_KEY »."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/v1/admin/ai/generations"),
        ("get", "/api/v1/admin/ai/estimate"),
        ("get", f"/api/v1/admin/ai/generations/{uuid.uuid4()}"),
        ("get", "/api/v1/admin/ai/drafts"),
        ("post", "/api/v1/admin/ai/batches"),
        ("get", "/api/v1/admin/ai/batches"),
        ("get", f"/api/v1/admin/ai/batches/{uuid.uuid4()}"),
        ("post", f"/api/v1/admin/ai/batches/{uuid.uuid4()}/cancel"),
        ("post", f"/api/v1/admin/ai/batches/{uuid.uuid4()}/resubmit-failed"),
        ("get", "/api/v1/admin/ai/usage"),
        ("get", "/api/v1/admin/ai/pending"),
        ("get", "/api/v1/admin/ai/translations"),
    ],
)
def test_without_a_key_every_route_is_switched_off(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
) -> None:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", None)
    body = (
        {"entity_id": str(uuid.uuid4()), "selection": {}} if method == "post" else None
    )
    response = client.request(method, path, headers=superuser_token_headers, json=body)
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "module.disabled"
    assert error["details"] == {"module": "ai_writing"}


def test_the_routes_are_for_administrators_only(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    response = client.get("/api/v1/admin/ai/drafts")
    assert response.status_code in (401, 403)
