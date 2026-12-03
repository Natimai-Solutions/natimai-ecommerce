"""The shared base of lot 6 over the routes, on a real database: the
content types each user sees, the preview (facts and estimate, no call, no
journal), a fill limited to one field's button, the payload refusals."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import admin_ai
from app.core.config import settings
from app.core.errors import AppError
from app.features.ai_writing import client
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import run_generation
from app.features.ai_writing.schemas import GenerationCreate
from app.features.system.modules import invalidate_cache
from app.tests.integration.test_ai_writing_regression import (
    BRAND_ID,
    LAPTOP_ID,
    POST_ID,
    _product_copy,
    _seed,
)
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("arq_queue", "fake")]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAnthropic:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    stub = FakeAnthropic()
    monkeypatch.setattr(client, "get_client", lambda: stub)

    async def no_limit(*_args: Any, **_kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(admin_ai, "hit_rate_limit", no_limit)
    invalidate_cache()
    return stub


#: Values of the fixed data set that must never reach the model.
SECRETS = ("123457", "150000", "SKU-LAPTOP", "tahiti", "ingram")


async def _journal(session: AsyncSession) -> int:
    return int(
        (await session.exec(select(func.count()).select_from(AiGeneration))).one()
    )


async def test_content_types_per_user(db_session: AsyncSession) -> None:
    users = await _seed(db_session)
    admin = await admin_ai.content_types(users["admin"])
    assert [t.entity_type for t in admin][:4] == [
        "product",
        "brand",
        "brand_highlight",
        "blog_post",
    ]
    product = admin[0]
    assert product.modes == ["fill"] and product.can_accept
    assert {f.name: f.limit for f in product.fields}["seo_title"] == 70
    writer = await admin_ai.content_types(users["writer"])
    assert [(t.entity_type, t.modes, t.can_accept) for t in writer] == [
        ("blog_post", ["advise"], False),
        # Lot 6, step 3: the blog's and the pages' images, advice only.
        ("media_asset", [], False),
    ]
    assert writer[1].image_kinds == ["alt", "image_check"] and not writer[1].image_alt


async def test_preview_shows_the_whitelisted_facts_and_journals_nothing(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    preview = await admin_ai.preview(
        db_session,
        users["admin"],
        GenerationCreate(entity_id=LAPTOP_ID, human_facts="Garantie 2 ans"),
    )
    assert preview.task == "product_sheet" and preview.mode == "fill"
    shown = " ".join(f"{f.label} {f.value}" for f in preview.facts)
    assert "16" in shown
    for secret in SECRETS:
        assert secret not in shown, secret
    assert [f.value for f in preview.human_facts] == ["Garantie 2 ans"]
    assert preview.insufficient_data is False and preview.missing == []
    assert preview.estimated_usd is not None and preview.estimated_usd > 0
    assert preview.budget_left_usd == Decimal("50")
    assert preview.budget_reached is False

    brand = await admin_ai.preview(
        db_session,
        users["admin"],
        GenerationCreate(entity_type="brand", entity_id=BRAND_ID),
    )
    assert brand.task == "brand_sheet" and brand.facts

    # A writer: the blog advice, without amounts.
    advice = await admin_ai.preview(
        db_session,
        users["writer"],
        GenerationCreate(
            entity_type="blog_post",
            entity_id=POST_ID,
            mode="advise",
            advice_kind="summary",
            texts={"title": "Choisir", "body_html": "<p>16 Go suffisent.</p>"},
        ),
    )
    assert advice.task == "blog_assist" and advice.advice_kind == "summary"
    assert advice.estimated_usd is None and advice.budget_left_usd is None
    assert any("ASUS" in f.value for f in advice.facts)
    with pytest.raises(AppError) as refused:
        await admin_ai.preview(
            db_session, users["writer"], GenerationCreate(entity_id=LAPTOP_ID)
        )
    assert refused.value.code == "auth.superuser.required"
    with pytest.raises(AppError) as refused:
        await admin_ai.preview(
            db_session,
            users["other"],
            GenerationCreate(
                entity_type="blog_post",
                entity_id=POST_ID,
                mode="advise",
                advice_kind="summary",
            ),
        )
    assert refused.value.code == "blog.post.transition.forbidden"

    translation = await admin_ai.preview(
        db_session,
        users["admin"],
        GenerationCreate(task="translate", entity_type="product", entity_id=LAPTOP_ID),
    )
    assert translation.mode == "translate" and translation.missing == []
    assert await _journal(db_session) == 0
    assert fake.calls == []


async def test_a_field_button_keeps_only_its_field(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    fake.queue(fa.response(_product_copy()))
    created = await admin_ai.create_generation(
        db_session,
        users["admin"],
        GenerationCreate(entity_id=LAPTOP_ID, fields=["seo_title", "seo_description"]),
    )
    generation = await db_session.get(AiGeneration, created.id)
    assert generation is not None
    assert generation.options == {"fields": ["seo_title", "seo_description"]}
    done = await run_generation(db_session, generation)
    draft = (
        await db_session.exec(select(AiDraft).where(AiDraft.generation_id == done.id))
    ).one()
    assert set(draft.fields) == {"seo_title", "seo_description"}
    assert set(draft.base_values) == {"seo_title", "seo_description"}


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ({"entity_type": "spaceship"}, "ai.unknown_content_type"),
        ({"mode": "advise", "advice_kind": "summary"}, "ai.mode_not_allowed"),
        ({"fields": ["cost_amount"]}, "ai.field_not_allowed"),
    ],
)
async def test_refused_payloads_cost_nothing(
    db_session: AsyncSession, values: dict[str, Any], code: str
) -> None:
    users = await _seed(db_session)
    with pytest.raises(AppError) as refused:
        await admin_ai.create_generation(
            db_session, users["admin"], GenerationCreate(entity_id=LAPTOP_ID, **values)
        )
    assert refused.value.code == code
    assert await _journal(db_session) == 0


async def test_the_blog_advice_is_also_given_in_the_generic_shape(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    from app.features.ai_writing.schemas import BlogProofreadCopy, BlogSuggestionOut

    users = await _seed(db_session)
    fake.queue(
        fa.response(
            BlogProofreadCopy(
                suggestions=[
                    BlogSuggestionOut(
                        field="body_html",
                        original="suffisent largement",
                        replacement="suffisent",
                        reason="concision",
                    )
                ],
                notes=[],
            )
        )
    )
    created = await admin_ai.create_generation(
        db_session,
        users["writer"],
        GenerationCreate(
            entity_type="blog_post",
            entity_id=POST_ID,
            mode="advise",
            advice_kind="proofread",
            texts={
                "title": "Choisir",
                "body_html": "<p>16 Go suffisent largement.</p>",
            },
        ),
    )
    generation = await db_session.get(AiGeneration, created.id)
    assert generation is not None
    await run_generation(db_session, generation)
    read = await admin_ai.read_generation(db_session, users["writer"], created.id)
    assert read.assist is not None and read.advice is not None
    assert read.advice.kind == "proofread" and read.advice.mode == "advise"
    suggestion = read.advice.suggestions[0]
    assert (suggestion.text, suggestion.original, suggestion.field) == (
        "suffisent",
        "suffisent largement",
        "body_html",
    )
    assert suggestion.found is True
    assert read.cost_usd is None
