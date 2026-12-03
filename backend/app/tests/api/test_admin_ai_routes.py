"""The AI writing routes degrade cleanly without ``ANTHROPIC_API_KEY``: the
module gate closes, every route answers ``module.disabled`` (no crash, no
call), and the admin shows « blocked by ANTHROPIC_API_KEY ». Over HTTP, the
editorial roles reach the blog assist only."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash
from app.features.system.modules import set_module, stored_switches
from app.features.user.models.user import User
from app.tests.utils.user import TEST_USER_PASSWORD, authentication_token_from_email

# A fixed id in the parametrized paths: the test ids must be the same in every
# pytest-xdist worker (a random one per collection breaks the distribution).
_ANY_ID = uuid.UUID(int=1)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/v1/admin/ai/generations"),
        ("get", "/api/v1/admin/ai/estimate"),
        ("get", f"/api/v1/admin/ai/generations/{_ANY_ID}"),
        ("get", "/api/v1/admin/ai/drafts"),
        ("post", "/api/v1/admin/ai/batches"),
        ("get", "/api/v1/admin/ai/batches"),
        ("get", f"/api/v1/admin/ai/batches/{_ANY_ID}"),
        ("post", f"/api/v1/admin/ai/batches/{_ANY_ID}/cancel"),
        ("post", f"/api/v1/admin/ai/batches/{_ANY_ID}/resubmit-failed"),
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


def test_an_anonymous_request_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    response = client.get("/api/v1/admin/ai/drafts")
    assert response.status_code in (401, 403)


#: The routes the editorial roles never reach: drafts and their review,
#: batches, costs, translations (only the blog assist is theirs).
SUPERUSER_ONLY = [
    ("get", "/api/v1/admin/ai/estimate"),
    ("get", "/api/v1/admin/ai/drafts"),
    ("get", "/api/v1/admin/ai/pending"),
    ("get", f"/api/v1/admin/ai/drafts/{_ANY_ID}"),
    ("post", f"/api/v1/admin/ai/drafts/{_ANY_ID}/accept"),
    ("post", f"/api/v1/admin/ai/drafts/{_ANY_ID}/reject"),
    ("post", "/api/v1/admin/ai/batches"),
    ("get", "/api/v1/admin/ai/batches"),
    ("get", f"/api/v1/admin/ai/batches/{_ANY_ID}"),
    ("post", f"/api/v1/admin/ai/batches/{_ANY_ID}/cancel"),
    ("post", f"/api/v1/admin/ai/batches/{_ANY_ID}/resubmit-failed"),
    ("get", "/api/v1/admin/ai/usage"),
    ("get", "/api/v1/admin/ai/translations"),
]


@pytest_asyncio.fixture
async def editorial_headers(
    client: TestClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[dict[str, dict[str, str]], None]:
    """Tokens of a « Rédacteur » and a « Responsable éditorial », the AI
    module switched on (key present) for the time of the test."""
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    before = (await stored_switches(db)).get("ai_writing", False)
    await set_module(db, "ai_writing", True)
    await db.commit()
    headers: dict[str, dict[str, str]] = {}
    for role in ("writer", "editor"):
        email = f"ai-{role}-{uuid.uuid4().hex[:8]}@test.local"
        db.add(
            User(
                email=email,
                hashed_password=get_password_hash(TEST_USER_PASSWORD),
                full_name=f"AI {role}",
                is_verified=True,
                staff_role=role,
            )
        )
        await db.commit()
        headers[role] = await authentication_token_from_email(
            client=client, email=email, db=db
        )
    yield headers
    await set_module(db, "ai_writing", before)
    await db.commit()


@pytest.mark.parametrize("role", ["writer", "editor"])
@pytest.mark.parametrize(("method", "path"), SUPERUSER_ONLY)
def test_the_editorial_roles_are_refused_outside_the_blog_assist(
    client: TestClient,
    editorial_headers: dict[str, dict[str, str]],
    role: str,
    method: str,
    path: str,
) -> None:
    response = client.request(method, path, headers=editorial_headers[role], json={})
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "auth.superuser.required"


@pytest.mark.parametrize("role", ["writer", "editor"])
def test_the_editorial_roles_may_ask_for_the_blog_assist_only(
    client: TestClient, editorial_headers: dict[str, dict[str, str]], role: str
) -> None:
    headers = editorial_headers[role]
    product = client.post(
        "/api/v1/admin/ai/generations",
        headers=headers,
        json={"task": "product_sheet", "entity_id": str(uuid.uuid4())},
    )
    assert product.status_code == 403
    assert product.json()["error"]["code"] == "auth.superuser.required"

    # The blog assist passes the door: refused further on, for the article.
    blog = client.post(
        "/api/v1/admin/ai/generations",
        headers=headers,
        json={
            "task": "blog_assist",
            "entity_type": "blog_post",
            "entity_id": str(uuid.uuid4()),
            "blog": {
                "mode": "summary",
                "texts": {"title": "Choisir un portable", "body_html": "<p>x</p>"},
            },
        },
    )
    assert blog.json()["error"]["code"] != "auth.superuser.required", blog.text
    assert blog.status_code == 404
