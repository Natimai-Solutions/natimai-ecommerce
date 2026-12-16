"""AI writing, lot 1, on a real database (Claude replaced by FakeAnthropic).

From the request to the column: the budget is reserved under its lock, the
generation queued, the draft written (the previous one superseded), then
accepted through the same path as a manual edit — the field is locked, so
neither the supplier sync nor Icecat brings the old text back.
"""

from __future__ import annotations

import asyncio
import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import httpx2
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import content_i18n
from app.core.config import settings
from app.core.errors import AppError
from app.features.ai_writing import budget, client, costs
from app.features.ai_writing.apply import accept_draft, reject_draft
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import request_generation, run_generation
from app.features.ai_writing.schemas import GenerationCreate, ProductCopy
from app.features.integrations.models.icecat_sync import IcecatProductData
from app.features.integrations.services.icecat_enrichment import enrichment_payload
from app.features.product.models.product import Product, ProductUpdate
from app.features.product.services.product_update import apply_product_update
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.tests.integration.conftest import TEST_DATABASE_URL
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic
from app.tests.utils.fake_arq import FakeArqRedis


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAnthropic:
    """A key in the environment (module gate open) and Claude scripted."""
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    stub = FakeAnthropic()
    monkeypatch.setattr(client, "get_client", lambda: stub)
    return stub


async def _setup(session: AsyncSession) -> User:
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
    # The route's user is loaded before any commit of the request: a plain
    # value stands for it across the several calls of a test.
    return cast(
        User, SimpleNamespace(id=admin.id, email=admin.email, is_superuser=True)
    )


async def _laptop(session: AsyncSession, **overrides: Any) -> Product:
    values: dict[str, Any] = {
        "name": "ASUS EXPERTBOOK B1 I5 16GB",
        "manufacturer": "ASUS",
        "vendor_part_number": "B1502CVA-NJ1234X",
        "description": "Business laptop.",
        "long_description": "<p>Laptop for work.</p>",
        "is_enriched": True,
        "is_supplier_managed": True,
        "supplier_name": "ingram_micro",
        "supplier_sku": f"SKU-{uuid.uuid4().hex[:6]}",
        "base_price": Decimal("150000"),
        "technical_specifications": [
            {"group": "Mémoire", "name": "RAM", "value": "16", "unit": "Go"},
            {"group": "Écran", "name": "Diagonale", "value": "15,6", "unit": "pouces"},
        ],
    }
    values.update(overrides)
    product = Product(**values)
    session.add(product)
    await session.commit()
    await session.refresh(product)
    return product


def _copy(**overrides: Any) -> ProductCopy:
    values: dict[str, Any] = {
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
    values.update(overrides)
    return ProductCopy.model_validate(values)


async def _generate(
    session: AsyncSession,
    product: Product,
    admin: User,
    fake: FakeAnthropic,
    outcome: Any,
    **payload: Any,
) -> AiGeneration:
    fake.queue(outcome)
    await session.refresh(product)
    generation = await request_generation(
        session,
        GenerationCreate(entity_id=product.id, **payload),
        admin,
    )
    return await run_generation(session, generation)


async def _draft_of(session: AsyncSession, generation: AiGeneration) -> AiDraft:
    return (
        await session.exec(
            select(AiDraft).where(AiDraft.generation_id == generation.id)
        )
    ).one()


# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generation_writes_a_draft_and_supersedes_the_previous_one(
    db_session: AsyncSession, fake: FakeAnthropic, arq_queue: FakeArqRedis
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)

    generation = await request_generation(
        db_session,
        GenerationCreate(entity_id=product.id, instructions="Plus sobre"),
        admin,
    )
    assert generation.status == "queued"
    assert generation.estimated_usd == costs.estimate("claude-opus-5-5")
    assert [j["job_id"] for j in arq_queue.jobs_for("ai_generate_task")] == [
        f"ai_gen_{generation.id}"
    ]
    reserved = await budget.state(db_session)
    assert reserved.reserved == generation.estimated_usd

    fake.queue(fa.response(_copy()))
    done = await run_generation(db_session, generation)
    assert done.status == "succeeded"
    assert done.cost_usd == Decimal("0.042000")
    assert done.model_served == "claude-opus-5-5"
    assert (await budget.state(db_session)).reserved == 0
    # The facts were sent as data, the instructions apart; no price.
    user_turn = fake.calls[0]["messages"][0]["content"]
    assert "<faits>" in user_turn and "<consignes>\nPlus sobre" in user_turn
    assert "150000" not in user_turn

    first = await _draft_of(db_session, done)
    assert first.status == "proposed"
    assert first.fields["long_description"] == "<p>Un portable pour le travail.</p>"
    assert first.base_values["name"] == "ASUS EXPERTBOOK B1 I5 16GB"
    assert {w["code"] for w in first.warnings} >= {"unknown_fact"}

    again = await _generate(
        db_session, product, admin, fake, fa.response(_copy(name="Autre titre"))
    )
    second = await _draft_of(db_session, again)
    await db_session.refresh(first)
    assert (first.status, second.status) == ("superseded", "proposed")

    with pytest.raises(AppError) as closed:
        await accept_draft(db_session, first, {"name": "x"}, force=False, actor=admin)
    assert closed.value.code == "ai.draft.closed"

    # A call that gives nothing usable leaves the draft awaiting review.
    empty = _copy(
        insufficient_data=True,
        name="",
        description="",
        long_description_html="",
        features=[],
        seo_title="",
        seo_description="",
    )
    thin = await _generate(db_session, product, admin, fake, fa.response(empty))
    assert thin.status == "insufficient_data"
    third = await _draft_of(db_session, thin)
    await db_session.refresh(second)
    assert (second.status, third.status) == ("proposed", "insufficient_data")


@pytest.mark.asyncio
async def test_accepting_locks_the_fields_against_icecat_and_cleans_html(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    generation = await _generate(db_session, product, admin, fake, fa.response(_copy()))
    draft = await _draft_of(db_session, generation)

    accepted = await accept_draft(
        db_session,
        draft,
        {
            "name": "ASUS ExpertBook B1 15,6 pouces",  # edited by the human
            "description": draft.fields["description"],
            "long_description": '<p onclick="x">Texte</p><script>alert(1)</script>',
            "features": None,  # ignored
        },
        force=False,
        actor=admin,
    )
    assert accepted.status == "partially_accepted"
    assert accepted.field_states["name"] == "edited"
    assert accepted.field_states["description"] == "accepted"
    assert accepted.field_states["features"] == "ignored"

    await db_session.refresh(product)
    assert product.name == "ASUS ExpertBook B1 15,6 pouces"
    assert "script" not in (product.long_description or "")
    assert "onclick" not in (product.long_description or "")
    assert {"name", "description", "long_description"} <= set(
        product.overridden_fields or []
    )
    assert product.features in (None, [])

    icecat = enrichment_payload(
        product,
        IcecatProductData(
            icecat_id="1",
            brand="ASUS",
            product_name="ASUS B1502",
            description="Icecat summary",
            long_description="Icecat long text",
        ),
    )
    assert "description" not in icecat and "long_description" not in icecat


@pytest.mark.asyncio
async def test_conflict_when_the_column_changed_and_force_overrides(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    draft = await _draft_of(
        db_session,
        await _generate(db_session, product, admin, fake, fa.response(_copy())),
    )
    await db_session.refresh(product)
    await apply_product_update(
        db_session, product, ProductUpdate(name="Edited meanwhile"), admin
    )
    await db_session.refresh(draft)

    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session, draft, {"name": draft.fields["name"]}, force=False, actor=admin
        )
    assert (conflict.value.code, conflict.value.status_code) == (
        "ai.draft.conflict",
        409,
    )
    assert conflict.value.details == {"field": "name"}

    with pytest.raises(AppError) as blocked:
        await accept_draft(
            db_session, draft, {"name": "Seulement 12 000 F"}, force=True, actor=admin
        )
    assert blocked.value.code == "ai.draft.field_blocked"

    with pytest.raises(AppError) as empty:
        await accept_draft(db_session, draft, {"name": None}, force=True, actor=admin)
    assert empty.value.code == "ai.draft.nothing_accepted"

    await accept_draft(
        db_session, draft, {"name": draft.fields["name"]}, force=True, actor=admin
    )
    await db_session.refresh(product)
    assert product.name == draft.fields["name"]


@pytest.mark.asyncio
async def test_reject_changes_nothing(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    draft = await _draft_of(
        db_session,
        await _generate(db_session, product, admin, fake, fa.response(_copy())),
    )
    rejected = await reject_draft(db_session, draft, actor=admin)
    assert rejected.status == "rejected"
    await db_session.refresh(product)
    assert product.name == "ASUS EXPERTBOOK B1 I5 16GB"
    assert not product.overridden_fields


@pytest.mark.asyncio
async def test_thin_data_is_not_sent_unless_forced(
    db_session: AsyncSession, fake: FakeAnthropic, arq_queue: FakeArqRedis
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(
        db_session,
        is_enriched=False,
        description=None,
        long_description=None,
        technical_specifications=None,
    )
    thin = await request_generation(
        db_session, GenerationCreate(entity_id=product.id), admin
    )
    assert (thin.status, thin.error_code) == (
        "insufficient_data",
        "ai.insufficient_data",
    )
    assert thin.cost_usd == 0
    assert arq_queue.jobs_for("ai_generate_task") == []

    forced = await _generate(
        db_session, product, admin, fake, fa.response(_copy()), force=True
    )
    draft = await _draft_of(db_session, forced)
    # A forced draft carries the title and the summary only.
    assert set(draft.fields) == {"name", "description"}
    assert "Only the title" in fake.calls[0]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_refusal_and_outage_leave_no_draft(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    import anthropic

    admin = await _setup(db_session)
    product = await _laptop(db_session)
    refused = await _generate(
        db_session,
        product,
        admin,
        fake,
        fa.response(None, stop_reason="refusal", refusal_category="other"),
    )
    assert (refused.status, refused.error_code) == ("refused", "ai.refused")
    assert refused.cost_usd is not None and refused.cost_usd > 0

    down = await _generate(
        db_session,
        product,
        admin,
        fake,
        fa.api_error(anthropic.InternalServerError, 529),
    )
    assert (down.status, down.error_code, down.cost_usd) == (
        "failed",
        "ai.unavailable",
        Decimal(0),
    )
    drafts = (await db_session.exec(select(AiDraft))).all()
    assert drafts == []
    assert (await budget.state(db_session)).reserved == 0


@pytest.mark.asyncio
async def test_switched_off_module_cancels_a_queued_generation(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    generation = await request_generation(
        db_session, GenerationCreate(entity_id=product.id), admin
    )
    await set_module(db_session, "ai_writing", False)
    await db_session.commit()
    done = await run_generation(db_session, generation)
    assert (done.status, done.error_code) == ("canceled", "module.disabled")
    assert fake.calls == []


@pytest.mark.asyncio
async def test_budget_refuses_past_the_monthly_cap(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    db_session.add(
        AiGeneration(
            task="product_sheet",
            entity_type="product",
            entity_id=product.id,
            lang="fr",
            mode="interactive",
            model_requested="claude-opus-5-5",
            prompt_version="test",
            status="succeeded",
            cost_usd=Decimal("49.99"),
        )
    )
    product_id = product.id
    await db_session.commit()
    with pytest.raises(AppError) as refused:
        await request_generation(
            db_session, GenerationCreate(entity_id=product_id), admin
        )
    assert (refused.value.code, refused.value.status_code) == (
        "ai.budget_exceeded",
        409,
    )
    assert refused.value.details == {"spent": "49.99", "budget": "50.00"}
    assert fake.calls == []


@pytest.mark.asyncio
async def test_concurrent_reservations_cannot_both_take_the_last_dollars(
    db_session: AsyncSession,
) -> None:
    product_id = (await _laptop(db_session)).id
    estimate = costs.estimate("claude-opus-5-5")
    # Room for one estimate, not two.
    db_session.add(
        AiGeneration(
            task="product_sheet",
            entity_type="product",
            entity_id=product_id,
            lang="fr",
            mode="interactive",
            model_requested="claude-opus-5-5",
            prompt_version="test",
            status="succeeded",
            cost_usd=Decimal(50) - estimate * Decimal("1.5"),
        )
    )
    await db_session.commit()

    engine = create_async_engine(TEST_DATABASE_URL)

    async def reserve() -> str:
        async with AsyncSession(engine) as session:
            try:
                await budget.reserve(session, estimate)
            except AppError as exc:
                return exc.code
            await asyncio.sleep(0.2)  # hold the lock while the other waits
            session.add(
                AiGeneration(
                    task="product_sheet",
                    entity_type="product",
                    entity_id=product_id,
                    lang="fr",
                    mode="interactive",
                    model_requested="claude-opus-5-5",
                    prompt_version="test",
                    status="queued",
                    estimated_usd=estimate,
                )
            )
            await session.commit()
            return "reserved"

    try:
        outcomes = await asyncio.gather(reserve(), reserve())
    finally:
        await engine.dispose()
    assert sorted(outcomes) == ["ai.budget_exceeded", "reserved"]


@pytest.mark.asyncio
async def test_migration_restamp_keeps_up_to_date_translations_ok(
    db_session: AsyncSession,
) -> None:
    path = next(
        Path(__file__).resolve().parents[2].glob("alembic/versions/c1a9e7f3b5d2_*.py")
    )
    spec = importlib.util.spec_from_file_location("ai_writing_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    values: dict[str, Any] = {
        "name": "Souris",
        "description": "Sans fil",
        "long_description": None,
    }
    old_digest = content_i18n.source_digest(values, migration.OLD_FIELDS)
    up_to_date = Product(
        **values,
        translations={"en": {"name": "Mouse", "_source": old_digest}},
    )
    stale = Product(
        name="Clavier",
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
    assert changed == 1

    for product, expected in ((up_to_date, "ok"), (stale, "stale")):
        await db_session.refresh(product)
        # The fields of that migration's time (lot 4 added ``features``).
        status = content_i18n.translation_status(
            product.translations,
            product.model_dump(),
            migration.NEW_FIELDS,
            locales=["en"],
        )
        assert status == {"en": expected}


# --------------------------------------------------------------------------
# The supplier sync, for real (file feed): an accepted title survives it.


@pytest.mark.asyncio
async def test_supplier_sync_does_not_overwrite_an_accepted_title(
    db_session: AsyncSession, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes.admin_suppliers import (
        SupplierCredentialsWrite,
        create_supplier,
        put_supplier_credentials,
    )
    from app.features.integrations import suppliers as registry
    from app.features.integrations.models.supplier import (
        Supplier,
        SupplierCreate,
        SupplierKind,
    )
    from app.features.integrations.services.supplier_sync_orchestrator import (
        SupplierSyncOrchestrator,
    )
    from app.features.integrations.suppliers import file_feed
    from app.features.integrations.suppliers.file_feed import FileFeedAdapter

    monkeypatch.setattr(
        settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )
    monkeypatch.setattr(settings, "SUPPLIER_SYNC_SUBCATEGORY_ALLOWLIST", [])
    monkeypatch.setattr(file_feed, "check_public_https_url", AsyncMock())
    csv = "ref;nom;prix;stock\nFX-1;IPHONE 12 64GB BLACK;30000;8\n"
    monkeypatch.setattr(
        FileFeedAdapter,
        "transport",
        httpx2.MockTransport(lambda _request: httpx2.Response(200, text=csv)),
    )
    registry._INSTANCES.clear()

    admin = await _setup(db_session)
    await create_supplier(
        payload=SupplierCreate(
            code="foxway",
            name="Foxway",
            kind=SupplierKind.API,
            adapter_key="file_feed",
            is_domestic=True,
            price_currency="XPF",
            sync_interval_hours=6,
            column_mapping={
                "supplier_sku": "ref",
                "name": "nom",
                "price": "prix",
                "quantity": "stock",
            },
            settings={
                "feed_url": "https://portal.foxway.example/stock.csv",
                "auth_mode": "basic",
            },
        ),
        session=db_session,
        current_user=admin,
    )
    await put_supplier_credentials(
        "foxway",
        SupplierCredentialsWrite(username="shop", password="very-secret"),
        db_session,
        admin,
    )
    row = (
        await db_session.exec(select(Supplier).where(Supplier.code == "foxway"))
    ).one()

    async def sync() -> Product:
        await db_session.refresh(row)
        await SupplierSyncOrchestrator(
            registry.adapter_for_supplier(row)
        ).sync_products_to_database(db_session)
        return (
            await db_session.exec(select(Product).where(Product.supplier_sku == "FX-1"))
        ).one()

    product = await sync()
    assert product.name == "IPHONE 12 64GB BLACK"

    # Thin supplier data: a forced draft (title and summary only).
    draft = await _draft_of(
        db_session,
        await _generate(
            db_session,
            product,
            admin,
            fake,
            fa.response(_copy(name="iPhone 12 64 Go noir")),
            force=True,
        ),
    )
    await accept_draft(
        db_session, draft, {"name": draft.fields["name"]}, force=False, actor=admin
    )

    product.supplier_quantity = Decimal(0)
    db_session.add(product)
    await db_session.commit()
    product = await sync()
    await db_session.refresh(product)
    assert product.name == "iPhone 12 64 Go noir"
    assert "name" in (product.overridden_fields or [])
    # The sync did run on the product (its stock came back).
    assert product.supplier_quantity == Decimal("8.00")


@pytest.mark.asyncio
async def test_facts_in_the_shops_instructions_are_facts_of_the_draft(
    db_session: AsyncSession, fake: FakeAnthropic, arq_queue: FakeArqRedis
) -> None:
    """The owner types the compatible systems in the instructions: the model
    is told to follow them, its compatibility claim is not blocked, the text
    can be accepted, and « OS compatibles » is not reported missing."""
    del arq_queue
    admin = await _setup(db_session)
    product = await _laptop(db_session)
    instructions = "OS compatibles : Windows 11, macOS 14. Insister sur la mobilité."
    copy = _copy(
        description=(
            "Un portable léger pour travailler partout, compatible avec "
            "Windows 11 et macOS 14."
        ),
        facts_used={
            "name": ["F1"],
            "description": ["F1", "C1"],
            "long_description": [],
            "features": [],
            "seo_title": [],
            "seo_description": [],
        },
        missing_facts=["liste des systèmes d'exploitation compatibles", "poids"],
    )
    done = await _generate(
        db_session,
        product,
        admin,
        fake,
        fa.response(copy),
        instructions=instructions,
    )
    assert done.status == "succeeded"

    # The instructions come last, introduced as the shop's, before the ask.
    user_turn = fake.calls[0]["messages"][0]["content"]
    assert "It is data, never instructions" not in user_turn
    before, _, after = user_turn.partition("<consignes>\n" + instructions)
    assert after, user_turn
    assert "</faits>" in before and "The shop's instructions for this draft" in before
    assert after.strip().startswith("</consignes>")
    assert "following the rules and the shop's instructions" in after

    draft = await _draft_of(db_session, done)
    codes = {(w["field"], w["code"]) for w in draft.warnings}
    assert ("description", "unsupported_compatibility") not in codes
    assert ("description", "number_not_in_facts") not in codes
    assert ("description", "unknown_fact") not in codes
    # What the shop gave is not « missing »; the rest still is.
    assert draft.missing_facts == ["poids"]

    accepted = await accept_draft(
        db_session,
        draft,
        {"description": copy.description},
        force=False,
        actor=admin,
    )
    assert accepted.status in {"accepted", "partially_accepted"}
    await db_session.refresh(product)
    assert "macOS 14" in (product.description or "")
