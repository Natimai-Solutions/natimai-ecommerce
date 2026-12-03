"""AI writing, lot 4 (translations fr → en), on a real database (Claude
replaced by FakeAnthropic).

A translation is written from the accepted French only; its draft keeps the
French it translates, and accepting it is refused once that French changed
(even forced). Accepted, it lands in ``translations.en`` through the normal
save path, stamped with a fresh digest: the language reads « ok ». The lot's
migration re-stamps the translations that were up to date before
``features`` joined the translated fields.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import content_i18n
from app.core.config import settings
from app.core.content_i18n import (
    BLOG_POST_FIELDS,
    BLOG_POST_PRODUCT_FIELDS,
    BRAND_FIELDS,
    PRODUCT_FIELDS,
    translation_status,
)
from app.core.errors import AppError
from app.features.ai_writing import batches, client, translate
from app.features.ai_writing.apply import accept_draft
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import request_generation, run_generation
from app.features.ai_writing.schemas import (
    GenerationCreate,
    ProductCopy,
    TranslatedField,
    TranslationCopy,
)
from app.features.ai_writing.selection import BatchSelection
from app.features.blog.models import BlogPost, BlogPostProduct
from app.features.product.models.brand import Brand
from app.features.product.models.product import Product, ProductUpdate
from app.features.product.services.product_update import apply_product_update
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic
from app.tests.utils.fake_arq import FakeArqRedis

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("arq_queue")]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAnthropic:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    stub = FakeAnthropic()
    monkeypatch.setattr(client, "get_client", lambda: stub)
    return stub


async def _admin(session: AsyncSession) -> User:
    await set_module(session, "ai_writing", True)
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add(admin)
    await session.commit()
    await session.refresh(admin)
    return cast(
        User, SimpleNamespace(id=admin.id, email=admin.email, is_superuser=True)
    )


async def _laptop(session: AsyncSession, **overrides: Any) -> Product:
    values: dict[str, Any] = {
        "name": "ASUS ExpertBook B1 15,6 pouces 16 Go",
        "manufacturer": "ASUS",
        "vendor_part_number": f"B1502CVA-{uuid.uuid4().hex[:6].upper()}",
        "description": "Un portable professionnel de 15,6 pouces avec 16 Go.",
        "long_description": "<p>Un portable pour le travail.</p>",
        "features": ["Écran 15,6 pouces", "16 Go de mémoire"],
        "is_enriched": True,
        "is_supplier_managed": True,
        "supplier_name": "ingram_micro",
        "supplier_sku": f"SKU-{uuid.uuid4().hex[:6]}",
        "base_price": Decimal("150000"),
    }
    values.update(overrides)
    product = Product(**values)
    session.add(product)
    await session.commit()
    await session.refresh(product)
    return product


def _english(**overrides: Any) -> TranslationCopy:
    values: dict[str, Any] = {
        "name": "ASUS ExpertBook B1 15.6-inch 16 GB",
        "description": "A 15.6-inch business laptop with 16 GB.",
        "long_description": "<p>A laptop for work.</p>",
        "features": ["15.6-inch screen", "16 GB of memory"],
    }
    values.update(overrides)
    return TranslationCopy(
        fields=[
            TranslatedField(
                field=name,
                text="" if isinstance(value, list) else value,
                items=value if isinstance(value, list) else [],
            )
            for name, value in values.items()
        ],
        notes=[],
    )


async def _draft_of(session: AsyncSession, generation: AiGeneration) -> AiDraft:
    return (
        await session.exec(
            select(AiDraft).where(AiDraft.generation_id == generation.id)
        )
    ).one()


async def _translated(
    session: AsyncSession, product_id: uuid.UUID, admin: User
) -> AiDraft:
    generation = await translate.request_translation(
        session, "product", product_id, admin
    )
    done = await run_generation(session, generation)
    assert done.status == "succeeded", done.error_code
    return await _draft_of(session, done)


def _product_status(product: Product) -> str | None:
    return translation_status(
        product.translations,
        {f: getattr(product, f) for f in PRODUCT_FIELDS},
        PRODUCT_FIELDS,
        locales=["en"],
    ).get("en")


# --------------------------------------------------------------------------
# The migration


async def test_migration_restamp_keeps_up_to_date_translations_ok(
    db_session: AsyncSession,
) -> None:
    path = next(
        Path(__file__).resolve().parents[2].glob("alembic/versions/e7b3c9d1f5a2_*.py")
    )
    spec = importlib.util.spec_from_file_location("translated_features", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    values: dict[str, Any] = {
        "name": "Souris",
        "description": "Sans fil",
        "features": ["2,4 GHz", "Pile AA"],
    }
    old_digest = migration._digest(values, migration.OLD_FIELDS)
    up_to_date = Product(
        **values,
        translations={"en": {"name": "Mouse", "_source": old_digest}},
    )
    stale = Product(
        name="Clavier",
        features=["Azerty"],
        translations={"en": {"name": "Keyboard", "_source": "0123456789abcdef"}},
    )
    db_session.add_all([up_to_date, stale])
    await db_session.commit()

    conn = await db_session.connection()
    changed = await conn.run_sync(
        lambda sync: migration.restamp(
            sync, old=migration.OLD_FIELDS, new=migration.NEW_FIELDS
        )
    )
    await db_session.commit()
    assert changed >= 1
    for product, expected in ((up_to_date, "ok"), (stale, "stale")):
        await db_session.refresh(product)
        assert _product_status(product) == expected
    # The frozen digest is the application's one of today.
    assert migration._digest(values, migration.NEW_FIELDS) == (
        content_i18n.source_digest(values, PRODUCT_FIELDS)
    )

    # Downgrade: back to the former digest, the translated highlights gone.
    up_to_date.translations = {
        "en": {**up_to_date.translations["en"], "features": ["2.4 GHz", "AA"]}
    }
    db_session.add(up_to_date)
    await db_session.commit()
    conn = await db_session.connection()
    await conn.run_sync(
        lambda sync: migration.restamp(
            sync, old=migration.NEW_FIELDS, new=migration.OLD_FIELDS
        )
    )
    await conn.run_sync(migration._drop_translated_features)
    await db_session.commit()
    await db_session.refresh(up_to_date)
    assert up_to_date.translations == {"en": {"name": "Mouse", "_source": old_digest}}


# --------------------------------------------------------------------------
# A product, one by one


async def test_product_translation_accepted_reads_ok(
    db_session: AsyncSession, fake: FakeAnthropic, arq_queue: FakeArqRedis
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    product_id = product.id
    assert _product_status(product) == "missing"

    generation = await translate.request_translation(
        db_session, "product", product_id, admin
    )
    assert generation.task == "translate" and generation.lang == "en"
    assert generation.effort == "low"
    assert [j["job_id"] for j in arq_queue.jobs_for("ai_generate_task")] == [
        f"ai_gen_{generation.id}"
    ]
    # « 32 Go » for « 16 Go »: a warning, not a block.
    fake.queue(fa.response(_english(description="A 15.6-inch laptop with 32 GB.")))
    done = await run_generation(db_session, generation)
    assert done.status == "succeeded"
    call = fake.calls[0]
    assert call["output_config"]["format"] == client.output_format(TranslationCopy)
    assert call["output_config"]["effort"] == "low"
    turn = call["messages"][0]["content"]
    assert "<texte_source>" in turn and "<glossaire>" in turn
    assert "ASUS" in turn and "Écran 15,6 pouces" in turn
    assert "150000" not in turn

    draft = await _draft_of(db_session, done)
    assert (draft.kind, draft.lang) == ("translate", "en")
    assert draft.base_values["features"] == ["Écran 15,6 pouces", "16 Go de mémoire"]
    assert draft.fields["features"] == ["15.6-inch screen", "16 GB of memory"]
    codes = {(w["field"], w["code"], w["blocking"]) for w in draft.warnings}
    assert ("description", "number_mismatch", False) in codes

    accepted = await accept_draft(
        db_session,
        draft,
        {
            "name": draft.fields["name"],
            "description": "A 15.6-inch business laptop with 16 GB.",
            "long_description": draft.fields["long_description"],
            "features": draft.fields["features"],
        },
        force=False,
        actor=admin,
    )
    assert accepted.status in {"accepted", "partially_accepted"}
    saved = await db_session.get(Product, product_id)
    assert saved is not None
    await db_session.refresh(saved)
    entry = saved.translations["en"]
    assert entry["features"] == ["15.6-inch screen", "16 GB of memory"]
    assert entry["description"] == "A 15.6-inch business laptop with 16 GB."
    # The French columns are untouched.
    assert saved.description == "Un portable professionnel de 15,6 pouces avec 16 Go."
    assert _product_status(saved) == "ok"


async def test_translation_refused_once_the_french_changed(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    product_id = product.id
    fake.queue(fa.response(_english()))
    draft = await _translated(db_session, product_id, admin)
    english_name = draft.fields["name"]

    saved = await db_session.get(Product, product_id)
    assert saved is not None
    await apply_product_update(
        db_session,
        saved,
        ProductUpdate(features=["Écran 15,6 pouces", "16 Go", "Wi-Fi 6"]),
        admin,
    )
    await db_session.commit()

    for force in (False, True):
        await db_session.refresh(draft)
        with pytest.raises(AppError) as refused:
            await accept_draft(
                db_session,
                draft,
                {"name": english_name},
                force=force,
                actor=admin,
            )
        assert refused.value.code == "ai.draft.conflict"
        assert refused.value.status_code == 409
        assert refused.value.details["source_changed"] is True
    await db_session.refresh(saved)
    assert saved.translations.get("en") is None


async def test_a_partial_accept_keeps_a_stale_translation_stale(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    """The fields left out keep an English that may translate an older
    French: the entry is not stamped « up to date »."""
    admin = await _admin(db_session)
    product = await _laptop(
        db_session,
        translations={
            "en": {
                "name": "Old English name",
                "description": "Old English summary.",
                "long_description": "<p>Old English text.</p>",
                "features": ["Old screen", "Old memory"],
                "_source": "0123456789abcdef",
            }
        },
    )
    product_id = product.id
    assert _product_status(product) == "stale"
    fake.queue(fa.response(_english()))
    draft = await _translated(db_session, product_id, admin)

    # Only the name is kept: the long text's translation is poor.
    await accept_draft(
        db_session,
        draft,
        {"name": draft.fields["name"]},
        force=False,
        actor=admin,
    )
    saved = await db_session.get(Product, product_id)
    assert saved is not None
    await db_session.refresh(saved)
    entry = saved.translations["en"]
    assert entry["name"] == "ASUS ExpertBook B1 15.6-inch 16 GB"
    assert entry["long_description"] == "<p>Old English text.</p>"
    assert _product_status(saved) == "stale"
    todos = await translate.translation_todos(db_session, "en", "product")
    assert product_id in {t.entity_id for t in todos}

    # Every French text reviewed: up to date.
    fake.queue(fa.response(_english()))
    draft = await _translated(db_session, product_id, admin)
    await accept_draft(
        db_session,
        draft,
        dict(draft.fields),
        force=False,
        actor=admin,
    )
    await db_session.refresh(saved)
    assert _product_status(saved) == "ok"


async def test_a_partial_first_translation_is_not_up_to_date(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    product_id = product.id
    fake.queue(fa.response(_english()))
    draft = await _translated(db_session, product_id, admin)
    await accept_draft(
        db_session, draft, {"name": draft.fields["name"]}, force=False, actor=admin
    )
    saved = await db_session.get(Product, product_id)
    assert saved is not None
    await db_session.refresh(saved)
    assert saved.translations["en"]["name"] == "ASUS ExpertBook B1 15.6-inch 16 GB"
    assert _product_status(saved) == "stale"


async def test_a_failed_translation_keeps_the_draft_awaiting_review(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    product_id = product.id
    fake.queue(fa.response(_english()))
    draft = await _translated(db_session, product_id, admin)
    draft_id = draft.id

    fake.queue(
        fa.api_error(__import__("anthropic").InternalServerError, 500),
        fa.response(None, stop_reason="refusal", refusal_category="other"),
        fa.response(TranslationCopy(fields=[], notes=[])),
    )
    for expected in ("failed", "refused", "failed"):
        generation = await translate.request_translation(
            db_session, "product", product_id, admin
        )
        done = await run_generation(db_session, generation)
        assert done.status == expected
        kept = await db_session.get(AiDraft, draft_id)
        assert kept is not None
        await db_session.refresh(kept)
        assert kept.status == "proposed"

    # A new draft does replace it.
    fake.queue(fa.response(_english(name="ASUS ExpertBook B1")))
    newer = await _translated(db_session, product_id, admin)
    assert kept is not None
    await db_session.refresh(kept)
    assert (kept.status, newer.status) == ("superseded", "proposed")


async def test_nothing_to_translate_is_refused(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand = Brand(name="Vide", slug=f"vide-{uuid.uuid4().hex[:6]}")
    brand_id = brand.id
    db_session.add(brand)
    await db_session.commit()
    with pytest.raises(AppError) as empty:
        await translate.request_translation(db_session, "brand", brand_id, admin)
    assert empty.value.code == "ai.translation.empty"
    with pytest.raises(AppError) as unsupported:
        await translate.request_translation(
            db_session, "brand", brand_id, admin, lang="fr"
        )
    assert unsupported.value.code == "ai.task.unsupported"
    assert fake.calls == []


# --------------------------------------------------------------------------
# After a French text is accepted


async def test_accepting_french_can_queue_the_english(
    db_session: AsyncSession, fake: FakeAnthropic, arq_queue: FakeArqRedis
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    product_id = product.id
    generation = await request_generation(
        db_session,
        GenerationCreate(
            task="product_sheet", entity_type="product", entity_id=product_id
        ),
        admin,
    )
    fake.queue(
        fa.response(
            ProductCopy.model_validate(
                {
                    "insufficient_data": False,
                    "name": "ASUS ExpertBook B1 15,6 pouces 16 Go",
                    "description": "Un portable de 15,6 pouces avec 16 Go.",
                    "long_description_html": "<p>Pour le travail.</p>",
                    "features": ["Écran 15,6 pouces", "16 Go de mémoire"],
                    "seo_title": "ASUS ExpertBook B1 16 Go",
                    "seo_description": "Portable ASUS de 15,6 pouces.",
                    "facts_used": dict.fromkeys(
                        (
                            "name",
                            "description",
                            "long_description",
                            "features",
                            "seo_title",
                            "seo_description",
                        ),
                        [],
                    ),
                    "missing_facts": [],
                }
            )
        )
    )
    written = await _draft_of(db_session, await run_generation(db_session, generation))
    await accept_draft(
        db_session,
        written,
        {"description": written.fields["description"]},
        force=True,
        actor=admin,
    )
    queued_id, error = await translate.queue_after_accept(db_session, written, admin)
    assert error is None and queued_id is not None
    queued = await db_session.get(AiGeneration, queued_id)
    assert queued is not None
    assert (queued.task, queued.lang, queued.effort) == ("translate", "en", "low")
    assert f"ai_gen_{queued_id}" in [
        j["job_id"] for j in arq_queue.jobs_for("ai_generate_task")
    ]
    # A translate draft never chains another translation.
    fake.queue(fa.response(_english()))
    translated = await _draft_of(db_session, await run_generation(db_session, queued))
    assert translated.base_values["description"] == (
        "Un portable de 15,6 pouces avec 16 Go."
    )
    assert await translate.queue_after_accept(db_session, translated, admin) == (
        None,
        None,
    )


# --------------------------------------------------------------------------
# A brand, a blog article and its product labels


async def test_brand_translation_accepted_reads_ok(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand = Brand(
        name="QNAP",
        slug=f"qnap-{uuid.uuid4().hex[:6]}",
        description="NAS et stockage réseau, de 2 à 8 baies.",
        quote_title="Un devis NAS",
    )
    brand_id = brand.id
    db_session.add(brand)
    await db_session.commit()
    generation = await translate.request_translation(
        db_session, "brand", brand_id, admin
    )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[
                    TranslatedField(
                        field="description",
                        text="QNAP NAS and network storage, 2 to 8 bays.",
                        items=[],
                    ),
                    TranslatedField(field="quote_title", text="A NAS quote", items=[]),
                ],
                notes=["« baies » rendered as bays"],
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    assert draft.missing_facts == ["« baies » rendered as bays"]
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    saved = await db_session.get(Brand, brand_id)
    assert saved is not None
    await db_session.refresh(saved)
    assert saved.translations["en"]["quote_title"] == "A NAS quote"
    status = translation_status(
        saved.translations,
        {f: getattr(saved, f) for f in BRAND_FIELDS},
        BRAND_FIELDS,
        locales=["en"],
    )
    assert status == {"en": "ok"}


async def test_blog_post_and_its_product_labels(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    product = await _laptop(db_session)
    post = BlogPost(
        slug=f"choisir-{uuid.uuid4().hex[:6]}",
        kind="guide",
        title="Choisir un portable",
        excerpt="Nos conseils.",
        body_html="<p>Pour 10 postes, prenez 16 Go.</p>",
    )
    post_id, product_id = post.id, product.id
    db_session.add(post)
    await db_session.flush()
    db_session.add(
        BlogPostProduct(post_id=post_id, product_id=product_id, label="Pour 10 postes")
    )
    await db_session.commit()
    key = f"product_label:{product_id}"

    todos = await translate.translation_todos(db_session, "en", "blog_post")
    assert any(t.entity_id == post_id and t.status == "missing" for t in todos)

    generation = await translate.request_translation(
        db_session, "blog_post", post_id, admin
    )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[
                    TranslatedField(field="title", text="Choosing a laptop", items=[]),
                    TranslatedField(field="excerpt", text="Our advice.", items=[]),
                    TranslatedField(
                        field="body_html",
                        text="<p>For 10 seats, take 16 GB.</p>",
                        items=[],
                    ),
                    TranslatedField(field=key, text="For 10 seats", items=[]),
                ],
                notes=[],
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    assert draft.base_values[key] == "Pour 10 postes"
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    saved = await db_session.get(BlogPost, post_id)
    assert saved is not None
    await db_session.refresh(saved)
    assert saved.translations["en"]["title"] == "Choosing a laptop"
    assert translation_status(
        saved.translations,
        {f: getattr(saved, f) for f in BLOG_POST_FIELDS},
        BLOG_POST_FIELDS,
        locales=["en"],
    ) == {"en": "ok"}
    row = (
        await db_session.exec(
            select(BlogPostProduct).where(BlogPostProduct.post_id == post_id)
        )
    ).one()
    await db_session.refresh(row)
    assert row.translations["en"]["label"] == "For 10 seats"
    assert translation_status(
        row.translations,
        {"label": row.label},
        BLOG_POST_PRODUCT_FIELDS,
        locales=["en"],
    ) == {"en": "ok"}
    todos = await translate.translation_todos(db_session, "en", "blog_post")
    assert post_id not in {t.entity_id for t in todos}


# --------------------------------------------------------------------------
# A translation batch


async def test_translation_batch_plans_submits_and_collects(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    first_id = (await _laptop(db_session)).id
    second_id = (await _laptop(db_session, name="ASUS ExpertBook B1 8 Go")).id
    empty_id = (
        await _laptop(
            db_session,
            name="",
            description=None,
            long_description=None,
            features=[],
        )
    ).id
    selection = BatchSelection(
        entity_type="product", entity_ids=[first_id, second_id, empty_id]
    )
    plan = await batches.plan_batch(db_session, selection, task="translate")
    assert [entity.id for entity, _ in plan.items] == [first_id, second_id]
    assert plan.skipped["nothing_to_translate"] == 1
    assert plan.translation_usd == 0

    _plan, batch = await batches.create_batch(
        db_session, selection, admin, task="translate"
    )
    batch = await batches.submit_batch(db_session, batch)
    assert batch.status == "submitted"
    items = {
        g.entity_id: g
        for g in (
            await db_session.exec(
                select(AiGeneration).where(AiGeneration.batch_id == batch.id)
            )
        ).all()
    }
    assert {g.task for g in items.values()} == {"translate"}
    assert {g.lang for g in items.values()} == {"en"}
    remote_id = batch.anthropic_batch_id
    assert remote_id is not None
    requests = fake.requests_of(remote_id)
    assert all(r["params"]["output_config"]["effort"] == "low" for r in requests)

    fake.end(
        remote_id,
        [
            fa.line(
                str(items[first_id].id),
                "succeeded",
                fa.batch_message(_english()),
            ),
            fa.line(str(items[second_id].id), "errored"),
        ],
    )
    await batches.poll_open_batches(db_session)
    drafts = (
        await db_session.exec(select(AiDraft).where(AiDraft.entity_id == first_id))
    ).all()
    assert [(d.kind, d.lang, d.status) for d in drafts] == [
        ("translate", "en", "proposed")
    ]
    # Asked again: the waiting draft is left out.
    again = await batches.plan_batch(
        db_session,
        BatchSelection(entity_type="product", entity_ids=[first_id]),
        task="translate",
    )
    assert again.items == [] and again.skipped["pending_draft"] == 1
