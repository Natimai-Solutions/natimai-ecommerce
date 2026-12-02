"""Regression locks of lots 1-5, written before the shared base of lot 6.

Every kind of request the AI writing sent before the content-type registry
(product sheet, brand sheet, « Notre sélection » hook, translation of each
entity, each mode of the blog assist) is replayed on a fixed data set and
compared with a snapshot recorded with the code of lot 5
(``snapshots/ai_requests.json``): the exact arguments of the request
(system prompt, user turn, output schema, effort, model, fallback), what the
generation journals, and the draft or the blog answer it leaves. The lot 6
registry must give the same bytes, through the legacy ``task`` payload and
through the new generic one.

Also locked: accepting, conflicting (409), forcing and blocking (422) for a
product (``apply_product_update``: fields locked against the sync), a brand
and a selection line; the blog assist's role matrix.

Re-record (only on purpose, with a reason in the commit): run with
``AI_SNAPSHOT_UPDATE=1``.
"""

from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import deps
from app.api.routes import admin_ai
from app.core.config import settings
from app.core.errors import AppError
from app.features.ai_writing import batches, client
from app.features.ai_writing.apply import accept_draft
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import request_generation, run_generation
from app.features.ai_writing.schemas import (
    BlogAssistRequest,
    BlogAssistTexts,
    BlogOutlineCopy,
    BlogProofreadCopy,
    BlogSuggestionOut,
    BlogSummaryCopy,
    BrandCopy,
    GenerationCreate,
    HighlightCopy,
    ProductCopy,
    TranslatedField,
    TranslationCopy,
)
from app.features.ai_writing.selection import BatchSelection
from app.features.blog.models import BlogPost, BlogPostProduct
from app.features.product.models.brand import Brand, BrandHighlight
from app.features.product.models.product import PricingMode, Product
from app.features.system.modules import invalidate_cache, set_module
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("arq_queue")]

SNAPSHOT = Path(__file__).parent / "snapshots" / "ai_requests.json"
UPDATE = os.environ.get("AI_SNAPSHOT_UPDATE", "").strip() in {"1", "true", "yes"}

BRAND_ID = uuid.UUID(int=0xB1)
LAPTOP_ID = uuid.UUID(int=0xA1)
NAS_IDS = [uuid.UUID(int=0xC1), uuid.UUID(int=0xC2)]
LINE_ID = uuid.UUID(int=0xD1)
POST_ID = uuid.UUID(int=0xE1)
BODY = (
    "<h2>Combien de mémoire ?</h2><p>Pour la bureautique, 16 Go suffisent "
    "largement, avec un écran de 15,6 pouces.</p>"
)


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


# --------------------------------------------------------------------------
# A fixed data set (fixed ids: the schema is created afresh for each test)


async def _user(session: AsyncSession, key: str, **fields: Any) -> User:
    user = User(
        email=f"{key}@regression.local",
        full_name=key.capitalize(),
        hashed_password="x",
        is_active=True,
        is_verified=True,
        totp_enabled=True,
        **fields,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def _seed(session: AsyncSession) -> dict[str, User]:
    session.sync_session.expire_on_commit = False
    await set_module(session, "ai_writing", True)
    users = {
        "admin": await _user(session, "admin", is_superuser=True),
        "writer": await _user(session, "writer", staff_role="writer"),
        "other": await _user(session, "other", staff_role="writer"),
        "editor": await _user(session, "editor", staff_role="editor"),
    }
    brand = Brand(
        id=BRAND_ID,
        name="QNAP",
        slug="qnap",
        description="NAS et stockage réseau.",
        long_description="<p>Texte long existant.</p>",
        quote_title="Un devis NAS",
        quote_text="Dites-nous combien de postes.",
    )
    session.add(brand)
    await session.flush()
    for product_id, name in zip(NAS_IDS, ["QNAP TS-264", "QNAP TS-464"], strict=True):
        session.add(
            Product(
                id=product_id,
                name=name,
                description="NAS réseau 4 baies pour la sauvegarde.",
                brand_id=BRAND_ID,
                manufacturer="QNAP",
                vendor_part_number=f"MPN-{name[-6:]}",
                pricing_mode=PricingMode.FIXED,
                base_price=Decimal("123457"),
                supplier_name="tahiti",
                supplier_sku=f"SKU-{name[-6:]}",
                is_enriched=True,
            )
        )
    session.add(
        Product(
            id=LAPTOP_ID,
            name="ASUS EXPERTBOOK B1 I5 16GB",
            manufacturer="ASUS",
            vendor_part_number="B1502CVA-NJ1234X",
            description="Un portable professionnel de 15,6 pouces avec 16 Go.",
            long_description="<p>Un portable pour le travail.</p>",
            features=["Écran 15,6 pouces", "16 Go de mémoire"],
            is_enriched=True,
            is_supplier_managed=True,
            supplier_name="ingram_micro",
            supplier_sku="SKU-LAPTOP",
            base_price=Decimal("150000"),
            technical_specifications=[
                {"group": "Mémoire", "name": "RAM", "value": "16", "unit": "Go"},
                {
                    "group": "Écran",
                    "name": "Diagonale",
                    "value": "15,6",
                    "unit": "pouces",
                },
            ],
        )
    )
    await session.flush()
    session.add(
        BrandHighlight(
            id=LINE_ID,
            brand_id=BRAND_ID,
            product_id=NAS_IDS[1],
            position=0,
            label="PME",
            pitch="Ancien argument.",
        )
    )
    session.add(
        BrandHighlight(
            id=uuid.UUID(int=0xD2),
            brand_id=BRAND_ID,
            product_id=NAS_IDS[0],
            position=1,
            label="TPE",
        )
    )
    session.add(
        BlogPost(
            id=POST_ID,
            slug="choisir-un-portable",
            kind="guide",
            title="Choisir un portable pour le bureau",
            excerpt="Nos conseils.",
            body_html=BODY,
            status="draft",
            brand_id=BRAND_ID,
            author_id=users["writer"].id,
        )
    )
    await session.flush()
    session.add(
        BlogPostProduct(
            post_id=POST_ID, product_id=LAPTOP_ID, position=0, label="Pour 5 postes"
        )
    )
    await session.commit()
    await refresh_sale_prices(session)
    return users


def _admin(user: User) -> User:
    """The route's user is read before any commit: a plain value stands for
    it across the several calls of a test."""
    return cast(User, SimpleNamespace(id=user.id, email=user.email, is_superuser=True))


# --------------------------------------------------------------------------
# Scripted answers


def _product_copy() -> ProductCopy:
    return ProductCopy.model_validate(
        {
            "insufficient_data": False,
            "name": "ASUS ExpertBook B1 15,6 pouces 16 Go",
            "description": "Un portable professionnel avec 16 Go de mémoire.",
            "long_description_html": "<p>Un portable pour le travail.</p>",
            "features": ["Écran 15,6 pouces", "16 Go de mémoire", "Marque ASUS"],
            "seo_title": "ASUS ExpertBook B1 16 Go",
            "seo_description": "Portable ASUS ExpertBook B1, 16 Go de mémoire.",
            "facts_used": {
                "name": ["F1", "F2"],
                "description": ["F1"],
                "long_description": [],
                "features": [],
                "seo_title": [],
                "seo_description": ["F99"],
            },
            "missing_facts": ["autonomie"],
        }
    )


def _brand_copy() -> BrandCopy:
    return BrandCopy.model_validate(
        {
            "description": "QNAP chez nous : des NAS réseau, du 2 au 4 baies.",
            "long_description_html": (
                "<p>Des NAS pour la sauvegarde.</p><h2>Garantie</h2>"
                "<p>Garantie constructeur 3 ans.</p>"
            ),
            "quote_title": "Équiper votre bureau d'un NAS QNAP",
            "quote_text": "Indiquez le nombre de postes à sauvegarder.",
            "facts_used": {
                "description": ["F1"],
                "long_description": ["F1"],
                "quote_title": ["F1"],
                "quote_text": [],
            },
            "missing_facts": ["garantie constructeur"],
        }
    )


def _highlight_copy(pitch: str = "Quatre baies pour la sauvegarde.") -> HighlightCopy:
    return HighlightCopy.model_validate(
        {
            "label": "PME, 20 postes",
            "pitch": pitch,
            "facts_used": {"label": ["F1"], "pitch": ["F2"]},
            "missing_facts": [],
        }
    )


def _english(fields: dict[str, Any]) -> TranslationCopy:
    return TranslationCopy(
        fields=[
            TranslatedField(
                field=name,
                text="" if isinstance(value, list) else f"EN {value}",
                items=[f"EN {v}" for v in value] if isinstance(value, list) else [],
            )
            for name, value in fields.items()
        ],
        notes=["kept QNAP"],
    )


# --------------------------------------------------------------------------
# What is compared


def _jsonable(value: dict[str, Any]) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(json.dumps(value, default=str, sort_keys=True))
    return loaded


def _generation(generation: AiGeneration) -> dict[str, Any]:
    return {
        "task": generation.task,
        "entity_type": generation.entity_type,
        "lang": generation.lang,
        "effort": generation.effort,
        "model_requested": generation.model_requested,
        "prompt_version": generation.prompt_version,
        "facts_digest": generation.facts_digest,
        "estimated_usd": str(generation.estimated_usd),
        "status": generation.status,
        "error_code": generation.error_code,
        "forced": generation.forced,
        "options": generation.options,
        "result": generation.result,
    }


async def _drafts(session: AsyncSession, generation: AiGeneration) -> list[Any]:
    rows = (
        await session.exec(
            select(AiDraft).where(AiDraft.generation_id == generation.id)
        )
    ).all()
    return [
        {
            "kind": d.kind,
            "lang": d.lang,
            "status": d.status,
            "fields": d.fields,
            "facts_used": d.facts_used,
            "missing_facts": d.missing_facts,
            "warnings": d.warnings,
            "base_values": d.base_values,
            "facts_digest": d.facts_digest,
            "field_states": d.field_states,
        }
        for d in rows
    ]


async def _record(
    session: AsyncSession, fake: FakeAnthropic, generation: AiGeneration
) -> dict[str, Any]:
    done = await run_generation(session, generation)
    assert fake.calls, "no request sent"
    return _jsonable(
        {
            "request": fake.calls[-1],
            "generation": _generation(done),
            "drafts": await _drafts(session, done),
        }
    )


def _compare(case: str, got: dict[str, Any]) -> None:
    stored: dict[str, Any] = (
        json.loads(SNAPSHOT.read_text("utf-8")) if SNAPSHOT.exists() else {}
    )
    if UPDATE:
        stored[case] = got
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(
            json.dumps(stored, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            "utf-8",
        )
        return
    assert case in stored, f"no snapshot for {case}: run with AI_SNAPSHOT_UPDATE=1"
    want = stored[case]
    for part in ("request", "generation", "drafts"):
        assert got.get(part) == want.get(part), f"{case}: {part} changed"


# --------------------------------------------------------------------------
# The requests, payload by payload


def _blog(mode: str, **extra: Any) -> GenerationCreate:
    return GenerationCreate(
        task="blog_assist",
        entity_type="blog_post",
        entity_id=POST_ID,
        lang=extra.pop("lang", None),
        blog=BlogAssistRequest(
            mode=mode,  # type: ignore[arg-type]
            texts=BlogAssistTexts(
                title="Choisir un portable pour le bureau", body_html=BODY
            ),
            **extra,
        ),
    )


CASES: dict[str, tuple[GenerationCreate, Any]] = {
    "product_sheet": (
        GenerationCreate(
            task="product_sheet",
            entity_type="product",
            entity_id=LAPTOP_ID,
            instructions="Ton sobre.",
            human_facts="Garantie 2 ans",
        ),
        _product_copy(),
    ),
    "brand_sheet": (
        GenerationCreate(
            task="brand_sheet",
            entity_type="brand",
            entity_id=BRAND_ID,
            human_facts="Garantie constructeur 3 ans, SAV à Papeete",
        ),
        _brand_copy(),
    ),
    "brand_highlight": (
        GenerationCreate(
            task="brand_highlight", entity_type="brand_highlight", entity_id=LINE_ID
        ),
        _highlight_copy(),
    ),
    "translate:product": (
        GenerationCreate(task="translate", entity_type="product", entity_id=LAPTOP_ID),
        _english(
            {
                "name": "ASUS EXPERTBOOK B1 I5 16GB",
                "description": "Un portable professionnel de 15,6 pouces avec 16 Go.",
                "long_description": "<p>Un portable pour le travail.</p>",
                "features": ["Écran 15,6 pouces", "16 Go de mémoire"],
            }
        ),
    ),
    "translate:brand": (
        GenerationCreate(task="translate", entity_type="brand", entity_id=BRAND_ID),
        _english({"description": "NAS et stockage réseau.", "quote_title": "x"}),
    ),
    "translate:brand_highlight": (
        GenerationCreate(
            task="translate", entity_type="brand_highlight", entity_id=LINE_ID
        ),
        _english({"label": "PME", "pitch": "Ancien argument."}),
    ),
    "translate:blog_post": (
        GenerationCreate(task="translate", entity_type="blog_post", entity_id=POST_ID),
        _english(
            {
                "title": "Choisir un portable pour le bureau",
                f"product_label:{LAPTOP_ID}": "Pour 5 postes",
            }
        ),
    ),
    "blog_assist:outline": (
        _blog("outline", brief="Un guide <b>simple</b>.", audience="TPE"),
        BlogOutlineCopy(
            title="Choisir un portable",
            outline_html="<h2>Mémoire</h2><p><em>16 Go</em></p>",
            facts_used=["F3"],
            missing_facts=["autonomie"],
        ),
    ),
    "blog_assist:summary": (
        _blog("summary"),
        BlogSummaryCopy(
            excerpt="Combien de mémoire pour le bureau ? 16 Go suffisent.",
            seo_title="Choisir un portable de bureau",
            seo_description="16 Go de mémoire suffisent pour la bureautique.",
            facts_used=["F3"],
        ),
    ),
    "blog_assist:proofread": (
        _blog("proofread"),
        BlogProofreadCopy(
            suggestions=[
                BlogSuggestionOut(
                    field="body_html",
                    original="suffisent largement",
                    replacement="suffisent",
                    reason="concision",
                ),
                BlogSuggestionOut(
                    field="title",
                    original="absent",
                    replacement="présent 12 000 F",
                    reason="test",
                ),
            ],
            notes=["Clair."],
        ),
    ),
    "blog_assist:translate": (
        _blog("translate", lang="en"),
        _english({"title": "Choisir un portable pour le bureau", "body_html": BODY}),
    ),
}


def generic(payload: GenerationCreate) -> GenerationCreate:
    """The same request in the generic payload of lot 6: no ``task`` (the
    content type's own), ``mode`` + ``advice_kind`` + ``texts`` + brief in
    ``instructions`` + ``context`` instead of ``blog``."""
    if payload.task == "translate":
        return payload
    values = payload.model_dump(exclude={"task", "blog"})
    if payload.blog is not None:
        blog = payload.blog
        values.update(
            mode="advise",
            advice_kind=blog.mode,
            texts=blog.texts.model_dump(),
            instructions=blog.brief,
            context={
                k: v
                for k, v in {"audience": blog.audience, "kind": blog.kind}.items()
                if v
            },
        )
    return GenerationCreate.model_validate(values)


@pytest.mark.parametrize("path", ["legacy", "generic"])
@pytest.mark.parametrize("case", list(CASES))
async def test_request_and_outcome_are_unchanged(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    case: str,
    path: str,
) -> None:
    users = await _seed(db_session)
    payload, answer = CASES[case]
    actor = users["writer"] if payload.task == "blog_assist" else users["admin"]
    if path == "generic":
        payload = generic(payload)
        assert payload.task in (None, "translate")
    fake.queue(fa.response(answer))
    created = await admin_ai.create_generation(db_session, actor, payload)
    generation = await db_session.get(AiGeneration, created.id)
    assert generation is not None
    _compare(case, await _record(db_session, fake, generation))


async def test_thin_product_is_not_sent_and_costs_nothing(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    thin = Product(
        name="NB THIN",
        supplier_name="ingram_micro",
        supplier_sku="SKU-THIN",
        base_price=Decimal("1000"),
    )
    db_session.add(thin)
    await db_session.commit()
    created = await admin_ai.create_generation(
        db_session,
        users["admin"],
        GenerationCreate(task="product_sheet", entity_id=thin.id),
    )
    assert (created.status, created.error_code) == (
        "insufficient_data",
        "ai.insufficient_data",
    )
    assert created.cost_usd == Decimal(0)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("task", "selection"),
    [
        ("product_sheet", BatchSelection(product_ids=[LAPTOP_ID])),
        ("translate", BatchSelection(entity_type="brand", entity_ids=[BRAND_ID])),
    ],
)
async def test_batch_requests_are_unchanged(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    task: str,
    selection: BatchSelection,
) -> None:
    users = await _seed(db_session)
    _plan, batch = await batches.create_batch(
        db_session, selection, _admin(users["admin"]), task=task
    )
    sent = await batches.submit_batch(db_session, batch)
    assert sent.anthropic_batch_id
    requests = fake.requests_of(sent.anthropic_batch_id)
    assert len(requests) == 1
    _compare(
        f"batch:{task}",
        _jsonable({"request": requests[0]["params"], "generation": None, "drafts": []}),
    )


# --------------------------------------------------------------------------
# Accept, conflict, force, blocking


async def _write(
    session: AsyncSession, fake: FakeAnthropic, case: str, actor: User
) -> AiDraft:
    payload, answer = CASES[case]
    fake.queue(fa.response(answer))
    generation = await request_generation(session, payload, actor)
    done = await run_generation(session, generation)
    return (
        await session.exec(select(AiDraft).where(AiDraft.generation_id == done.id))
    ).one()


async def test_product_accept_blocks_conflicts_forces_and_locks(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    admin = _admin(users["admin"])
    draft = await _write(db_session, fake, "product_sheet", admin)

    with pytest.raises(AppError) as blocked:
        await accept_draft(
            db_session, draft, {"name": "Seulement 12 000 F"}, force=True, actor=admin
        )
    assert (blocked.value.code, blocked.value.status_code) == (
        "ai.draft.field_blocked",
        422,
    )

    product = await db_session.get(Product, LAPTOP_ID)
    assert product is not None
    product.description = "Changé à la main."
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(draft)
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session,
            draft,
            {"description": draft.fields["description"]},
            force=False,
            actor=admin,
        )
    assert (conflict.value.code, conflict.value.status_code) == (
        "ai.draft.conflict",
        409,
    )
    assert conflict.value.details == {"field": "description"}

    done = await accept_draft(
        db_session,
        draft,
        {
            "name": draft.fields["name"],
            "description": draft.fields["description"],
            "features": draft.fields["features"],
        },
        force=True,
        actor=admin,
    )
    assert done.status == "partially_accepted"
    assert done.field_states["name"] == "accepted"
    assert done.field_states["seo_title"] == "ignored"
    saved = await db_session.get(Product, LAPTOP_ID, populate_existing=True)
    assert saved is not None
    assert saved.name == "ASUS ExpertBook B1 15,6 pouces 16 Go"
    assert saved.features == ["Écran 15,6 pouces", "16 Go de mémoire", "Marque ASUS"]
    # Locked against the supplier sync and Icecat, like a manual edit.
    assert {"name", "description", "features"} <= set(saved.overridden_fields or [])

    with pytest.raises(AppError) as closed:
        await accept_draft(db_session, done, {"name": "x"}, force=True, actor=admin)
    assert closed.value.code == "ai.draft.closed"


async def test_brand_accept_blocks_conflicts_and_forces(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    admin = _admin(users["admin"])
    draft = await _write(db_session, fake, "brand_sheet", admin)

    with pytest.raises(AppError) as blocked:
        await accept_draft(
            db_session,
            draft,
            {"quote_text": "Écrivez à vente@exemple.com"},
            force=True,
            actor=admin,
        )
    assert blocked.value.code == "ai.draft.field_blocked"

    brand = await db_session.get(Brand, BRAND_ID)
    assert brand is not None
    brand.quote_title = "Changé à la main."
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(draft)
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session,
            draft,
            {"quote_title": draft.fields["quote_title"]},
            force=False,
            actor=admin,
        )
    assert (conflict.value.code, conflict.value.status_code) == (
        "ai.draft.conflict",
        409,
    )
    # A field nobody touched is accepted without force.
    await accept_draft(
        db_session,
        draft,
        {"description": draft.fields["description"]},
        force=False,
        actor=admin,
    )
    saved = await db_session.get(Brand, BRAND_ID, populate_existing=True)
    assert saved is not None
    assert saved.description == "QNAP chez nous : des NAS réseau, du 2 au 4 baies."
    assert saved.quote_title == "Changé à la main."


async def test_highlight_accept_blocks_conflicts_and_forces(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    admin = _admin(users["admin"])
    draft = await _write(db_session, fake, "brand_highlight", admin)

    with pytest.raises(AppError) as blocked:
        await accept_draft(
            db_session,
            draft,
            {"pitch": "À partir de 90 000 F seulement."},
            force=True,
            actor=admin,
        )
    assert blocked.value.code == "ai.draft.field_blocked"

    line = await db_session.get(BrandHighlight, LINE_ID)
    assert line is not None
    line.pitch = "Changé à la main."
    db_session.add(line)
    await db_session.commit()
    await db_session.refresh(draft)
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session,
            draft,
            {"pitch": draft.fields["pitch"]},
            force=False,
            actor=admin,
        )
    assert conflict.value.code == "ai.draft.conflict"
    await accept_draft(
        db_session,
        draft,
        {"label": None, "pitch": draft.fields["pitch"]},
        force=True,
        actor=admin,
    )
    saved = await db_session.get(BrandHighlight, LINE_ID, populate_existing=True)
    assert saved is not None
    assert (saved.label, saved.pitch) == ("PME", "Quatre baies pour la sauvegarde.")


# --------------------------------------------------------------------------
# The blog assist's roles


async def test_blog_assist_role_matrix(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    users = await _seed(db_session)
    theirs = BlogPost(
        slug="autre-article",
        kind="guide",
        title="Un autre article",
        body_html=BODY,
        status="draft",
        author_id=users["other"].id,
    )
    db_session.add(theirs)
    await db_session.commit()
    own = _blog("summary")
    other = own.model_copy(update={"entity_id": theirs.id})

    expected: dict[tuple[str, str], str | None] = {
        ("writer", "own"): None,
        ("writer", "other"): "blog.post.transition.forbidden",
        ("editor", "own"): None,
        ("editor", "other"): None,
        ("admin", "own"): None,
    }
    for (who, which), code in expected.items():
        payload = own if which == "own" else other
        if code is None:
            created = await admin_ai.create_generation(db_session, users[who], payload)
            assert created.status == "queued", (who, which)
            if who != "admin":
                assert created.estimated_usd is None
            else:
                assert created.estimated_usd is not None
        else:
            with pytest.raises(AppError) as refused:
                await admin_ai.create_generation(db_session, users[who], payload)
            assert refused.value.code == code, (who, which)

    for task, entity_type, entity_id in (
        ("product_sheet", "product", LAPTOP_ID),
        ("brand_sheet", "brand", BRAND_ID),
        ("brand_highlight", "brand_highlight", LINE_ID),
        ("translate", "blog_post", POST_ID),
    ):
        for who in ("writer", "editor"):
            with pytest.raises(AppError) as refused:
                await admin_ai.create_generation(
                    db_session,
                    users[who],
                    GenerationCreate(
                        task=task,
                        entity_type=entity_type,
                        entity_id=entity_id,
                    ),
                )
            assert (refused.value.code, refused.value.status_code) == (
                "auth.superuser.required",
                403,
            ), (task, who)

    customer = await _user(db_session, "customer")
    with pytest.raises(AppError) as refused:
        await deps.get_current_ai_requester(customer)
    assert refused.value.status_code == 403
    assert fake.calls == []
