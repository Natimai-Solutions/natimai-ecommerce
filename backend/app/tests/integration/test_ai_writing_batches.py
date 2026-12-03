"""AI writing, lot 3 (catalogue batches), on a real database; Claude's
Batches API replaced by the in-memory FakeAnthropic.

The whole cycle: estimate, reservation, submission (one generation per item,
``custom_id`` = its id), results in any order, drafts at half price, the
reservation released — and replayed without a duplicate. Also: expiry
releases the budget, the poller works with the module off, the stuck alert
goes out once, the content filters of the product list.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.errors import AppError
from app.features.ai_writing import batches, budget, client, costs, prompts
from app.features.ai_writing.facts import load_product_facts
from app.features.ai_writing.models import AiBatch, AiDraft, AiGeneration
from app.features.ai_writing.schemas import PRODUCT_DRAFT_FIELDS, ProductCopy
from app.features.ai_writing.selection import BatchSelection, content_condition
from app.features.product.models.product import Product
from app.features.system.models.system_setting import SystemSetting
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic
from app.tests.utils.fake_arq import FakeArqRedis

ITEM = costs.estimate("claude-opus-5-5", batch=True)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAnthropic:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    stub = FakeAnthropic()
    monkeypatch.setattr(client, "get_client", lambda: stub)
    return stub


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def record(key: str, *, source: str = "backend", **values: Any) -> bool:
        assert source
        sent.append((key, values))
        return True

    monkeypatch.setattr(batches, "alert", record)
    return sent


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
    return cast(
        User, SimpleNamespace(id=admin.id, email=admin.email, is_superuser=True)
    )


async def _product(session: AsyncSession, name: str, **overrides: Any) -> Product:
    values: dict[str, Any] = {
        "name": name,
        "manufacturer": "HP",
        "vendor_part_number": f"MPN-{uuid.uuid4().hex[:6].upper()}",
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


def _copy(name: str) -> ProductCopy:
    return ProductCopy.model_validate(
        {
            "insufficient_data": False,
            "name": name,
            "description": "Un portable professionnel avec 16 Go de mémoire.",
            "long_description_html": "<p>Un portable pour le travail.</p>",
            "features": ["Écran 15,6 pouces", "16 Go de mémoire", "Marque HP"],
            "seo_title": name[:60],
            "seo_description": "Portable HP, 16 Go de mémoire.",
            "facts_used": {
                "name": ["F1"],
                "description": [],
                "long_description": [],
                "features": [],
                "seo_title": [],
                "seo_description": [],
            },
            "missing_facts": [],
        }
    )


async def _generations(
    session: AsyncSession, batch: AiBatch | uuid.UUID
) -> list[AiGeneration]:
    batch_id = batch if isinstance(batch, uuid.UUID) else batch.id
    return list(
        (
            await session.exec(
                select(AiGeneration)
                .where(AiGeneration.batch_id == batch_id)
                .order_by(col(AiGeneration.created_at))
            )
        ).all()
    )


async def _drafts(session: AsyncSession) -> list[AiDraft]:
    return list((await session.exec(select(AiDraft))).all())


async def _send(
    session: AsyncSession, admin: User, selection: BatchSelection
) -> AiBatch:
    _plan, batch = await batches.create_batch(session, selection, admin)
    return await batches.submit_batch(session, batch)


# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_cycle_replayed_without_duplicates(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    arq_queue: FakeArqRedis,
    alerts: list[tuple[str, dict[str, Any]]],
) -> None:
    admin = await _setup(db_session)
    good = [(await _product(db_session, f"NB HP 250 G10 I5 {i}")).id for i in range(3)]
    thin = await _product(
        db_session,
        "NB THIN",
        is_enriched=False,
        description=None,
        long_description=None,
        technical_specifications=None,
    )
    thin_id = thin.id
    locked = (
        await _product(
            db_session, "NB LOCKED", overridden_fields=list(PRODUCT_DRAFT_FIELDS)
        )
    ).id
    waiting = await _product(db_session, "NB WAITING")
    waiting_id = waiting.id
    sheet = await load_product_facts(db_session, waiting)
    db_session.add(
        AiDraft(
            entity_type="product",
            entity_id=waiting_id,
            lang="fr",
            fields={"name": "x"},
            facts_digest=sheet.digest,
        )
    )
    await db_session.commit()
    ids = [*good, thin_id, locked, waiting_id]
    selection = BatchSelection(product_ids=ids)

    # The estimate leaves out what would waste a call.
    plan = await batches.plan_batch(db_session, selection)
    assert [p.id for p, _ in plan.items] == good
    assert plan.skipped == {
        "insufficient_data": 1,
        "pending_draft": 1,
        "locked": 1,
        "in_progress": 0,
    }
    assert plan.estimated_usd == ITEM * 3
    assert plan.translation_usd == costs.translation_estimate("claude-opus-5-5") * 3

    # Sending: the estimate is reserved at once, the job queued.
    _plan, batch = await batches.create_batch(db_session, selection, admin)
    assert batch.status == "building" and batch.reserved_usd == ITEM * 3
    assert (await budget.state(db_session)).reserved == ITEM * 3
    assert [j["job_id"] for j in arq_queue.jobs_for("ai_batch_submit_task")] == [
        f"ai_batch_{batch.id}"
    ]

    batch = await batches.submit_batch(db_session, batch)
    batch_id = batch.id
    assert batch.status == "submitted"
    assert batch.anthropic_batch_id == "msgbatch_0001"
    items = await _generations(db_session, batch)
    by_product = {g.entity_id: str(g.id) for g in items}
    assert len(items) == 3
    assert {g.status for g in items} == {"queued"}
    assert {g.mode for g in items} == {"batch"}
    # The reservation moved onto the items: counted once.
    assert (await budget.state(db_session)).reserved == ITEM * 3
    requests = fake.requests_of("msgbatch_0001")
    assert sorted(r["custom_id"] for r in requests) == sorted(str(g.id) for g in items)
    for request in requests:
        params = request["params"]
        assert "fallbacks" not in params and "betas" not in params
        assert params["system"][0]["text"] == prompts.PRODUCT_SHEET_SYSTEM
        assert params["output_config"]["effort"] == "low"
        assert "150000" not in params["messages"][0]["content"]

    # Still running: nothing happens.
    await batches.poll_open_batches(db_session)
    assert await _drafts(db_session) != [] and len(await _drafts(db_session)) == 1

    # Ended: results in another order than the requests.
    fake.end(
        "msgbatch_0001",
        [
            fa.line(by_product[good[2]], "errored"),
            fa.line(
                by_product[good[0]],
                "succeeded",
                fa.batch_message(_copy("HP 250 G10 a")),
            ),
            fa.line("not-ours", "succeeded", fa.batch_message(_copy("x"))),
            fa.line(
                by_product[good[1]],
                "succeeded",
                fa.batch_message(_copy("HP 250 G10 b")),
            ),
        ],
    )
    result = await batches.poll_open_batches(db_session)
    assert result["collected"] == 1
    await db_session.refresh(batch)
    assert batch.status == "ended" and batch.ended_at is not None
    assert (batch.succeeded_count, batch.failed_count) == (2, 1)
    assert batch.cost_usd == Decimal("0.042000")  # 2 × 0.021 at half price
    assert (await budget.state(db_session)).reserved == 0

    drafts = {d.entity_id: d for d in await _drafts(db_session)}
    assert drafts[good[0]].fields["name"] == "HP 250 G10 a"
    assert drafts[good[1]].status == "proposed"
    assert drafts[good[1]].base_values["name"] == "NB HP 250 G10 I5 1"
    assert good[2] not in drafts
    failed = next(
        g for g in await _generations(db_session, batch_id) if g.status == "failed"
    )
    assert failed.error_code == "ai.batch_item_failed"
    assert failed.cost_usd == 0
    # One failure out of three is beyond 20 %.
    assert [k for k, _ in alerts] == ["ai.batch_failed"]
    assert alerts[0][1]["failed"] == 1 and alerts[0][1]["total"] == 3

    # Replayed (a second run, a crash and restart): nothing written twice.
    again = await batches.collect_results(db_session, fake, batch)
    assert again.cost_usd == Decimal("0.042000")
    assert len(await _drafts(db_session)) == 3
    count = (
        await db_session.exec(
            select(func.count())
            .select_from(AiDraft)
            .where(AiDraft.status == "proposed")
        )
    ).one()
    assert count == 3

    # The failed item can be sent again, alone.
    _plan, retry = await batches.resubmit_failed(db_session, batch, admin)
    assert retry.items_total == 1
    assert retry.selection["product_ids"] == [str(good[2])]


@pytest.mark.asyncio
async def test_an_expired_batch_releases_its_reservation(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    alerts: list[tuple[str, dict[str, Any]]],
) -> None:
    admin = await _setup(db_session)
    products = [(await _product(db_session, f"NB EXP {i}")).id for i in range(2)]
    batch = await _send(db_session, admin, BatchSelection(product_ids=products))
    assert (await budget.state(db_session)).reserved == ITEM * 2

    batch_id = batch.id
    items = await _generations(db_session, batch)
    # One line expired, the other missing altogether.
    fake.end("msgbatch_0001", [fa.line(str(items[0].id), "expired")])
    await batches.poll_open_batches(db_session)

    await db_session.refresh(batch)
    assert batch.status == "ended"
    assert batch.expired_count == 2
    assert batch.cost_usd == 0
    assert (await budget.state(db_session)).reserved == 0
    assert {g.error_code for g in await _generations(db_session, batch_id)} == {
        "ai.batch_expired"
    }
    assert alerts and alerts[0][0] == "ai.batch_failed"


@pytest.mark.asyncio
async def test_the_poller_collects_with_the_module_off_and_reports_a_stuck_batch(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    alerts: list[tuple[str, dict[str, Any]]],
) -> None:
    admin = await _setup(db_session)
    product = (await _product(db_session, "NB STUCK")).id
    batch = await _send(db_session, admin, BatchSelection(product_ids=[product]))
    (item,) = await _generations(db_session, batch)
    item_id = item.id
    await set_module(db_session, "ai_writing", False)
    await db_session.commit()

    later = datetime.now(UTC) + timedelta(hours=27)
    await batches.poll_open_batches(db_session, now=later)
    await batches.poll_open_batches(db_session, now=later)
    assert [k for k, _ in alerts] == ["ai.batch_stuck"]  # once only
    assert alerts[0][1]["hours"] == 27

    fake.end(
        "msgbatch_0001",
        [fa.line(str(item_id), "succeeded", fa.batch_message(_copy("HP stuck")))],
    )
    await batches.poll_open_batches(db_session)
    await db_session.refresh(batch)
    assert batch.status == "ended" and batch.succeeded_count == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("arq_queue")
async def test_cancel_and_failures_release_the_budget(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The task opens its own session on the application's engine.
    monkeypatch.setattr("app.core.db.engine", db_session.bind)
    admin = await _setup(db_session)
    product = (await _product(db_session, "NB CANCEL")).id
    selection = BatchSelection(product_ids=[product])

    # Not sent yet: closed at once, nothing reserved any more.
    _plan, building = await batches.create_batch(db_session, selection, admin)
    building_id = building.id
    canceled = await batches.cancel_batch(db_session, building, admin)
    assert canceled.status == "canceled"
    assert (await budget.state(db_session)).reserved == 0
    skipped = await batches.ai_batch_submit_task({}, str(building_id))
    assert skipped["status"] == "skipped"

    # Sent: Anthropic is asked to cancel; the batch ends « canceled ».
    sent = await _send(db_session, admin, selection)
    (item,) = await _generations(db_session, sent)
    item_id = item.id
    sent = await batches.cancel_batch(db_session, sent, admin)
    assert fake.batches["msgbatch_0001"]["canceled"] is True
    fake.end("msgbatch_0001", [fa.line(str(item_id), "canceled")])
    await batches.poll_open_batches(db_session)
    await db_session.refresh(sent)
    assert (sent.status, sent.canceled_count) == ("canceled", 1)
    assert (await budget.state(db_session)).reserved == 0
    with pytest.raises(AppError) as closed:
        await batches.cancel_batch(db_session, sent, admin)
    assert closed.value.code == "ai.batch.closed"

    # The API refuses the batch: its items fail, nothing stays reserved.
    fake.batch_errors.append(
        fa.api_error(__import__("anthropic").InternalServerError, 500)
    )
    refused = await _send(db_session, admin, selection)
    assert (refused.status, refused.error_code) == ("failed", "ai.unavailable")
    assert (await budget.state(db_session)).reserved == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("fake")
async def test_size_and_budget_limits(db_session: AsyncSession) -> None:
    admin = await _setup(db_session)
    products = [(await _product(db_session, f"NB LIMIT {i}")).id for i in range(3)]
    db_session.add(SystemSetting(key="ai_batch_max_items", value="2"))
    await db_session.commit()
    runtime_settings.invalidate_cache()
    try:
        with pytest.raises(AppError) as large:
            await batches.plan_batch(db_session, BatchSelection(product_ids=products))
        assert large.value.code == "ai.batch.too_large"
        assert large.value.details["max"] == 2

        db_session.add(SystemSetting(key="ai_monthly_budget_usd", value="0.01"))
        await db_session.commit()
        runtime_settings.invalidate_cache()
        with pytest.raises(AppError) as budget_error:
            await batches.create_batch(
                db_session, BatchSelection(product_ids=[products[0]]), admin
            )
        assert budget_error.value.code == "ai.budget_exceeded"
        assert (
            await db_session.exec(select(func.count()).select_from(AiBatch))
        ).one() == 0
    finally:
        runtime_settings.invalidate_cache()


@pytest.mark.asyncio
async def test_content_filters_of_the_product_list(db_session: AsyncSession) -> None:
    raw = (await _product(db_session, "NB HP 250 G10 I5-1335U 16GB")).id
    named = await _product(
        db_session,
        "NB HP NAMED",
        overridden_fields=["name"],
        long_description=None,
        is_enriched=False,
    )
    named_id = named.id
    clean = (
        await _product(db_session, "HP 250 G10 portable", long_description="  ")
    ).id
    db_session.add(
        AiDraft(entity_type="product", entity_id=clean, lang="fr", fields={})
    )
    await db_session.commit()

    async def matching(name: str) -> set[uuid.UUID]:
        condition = content_condition(name)
        assert condition is not None
        rows = (await db_session.exec(select(Product.id).where(condition))).all()
        return set(rows)

    assert await matching("raw_title") == {raw}
    assert await matching("no_long_text") == {named_id, clean}
    assert await matching("no_icecat") == {named_id}
    assert await matching("ai_draft") == {clean}


@pytest.mark.asyncio
async def test_a_human_edit_made_while_the_batch_ran_is_a_conflict(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    """The draft's base values are the texts the batch was sent with, not
    those found when it is collected."""
    from app.features.ai_writing.apply import accept_draft

    admin = await _setup(db_session)
    product_id = (await _product(db_session, "NB HUMAN EDIT")).id
    batch = await _send(db_session, admin, BatchSelection(product_ids=[product_id]))
    (item,) = await _generations(db_session, batch)
    assert item.options == {
        "base_values": {
            "name": "NB HUMAN EDIT",
            "description": "Business laptop.",
            "long_description": "<p>Laptop for work.</p>",
            "features": [],
            "seo_title": None,
            "seo_description": None,
        }
    }
    item_id = item.id

    # An admin rewrites the summary by hand while the batch runs.
    edited = await db_session.get(Product, product_id)
    assert edited is not None
    edited.description = "Written by a person."
    db_session.add(edited)
    await db_session.commit()

    fake.end(
        "msgbatch_0001",
        [fa.line(str(item_id), "succeeded", fa.batch_message(_copy("HP edit")))],
    )
    await batches.poll_open_batches(db_session)
    (draft,) = await _drafts(db_session)
    assert draft.base_values["description"] == "Business laptop."
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session,
            draft,
            {"description": draft.fields["description"]},
            force=False,
            actor=admin,
        )
    assert conflict.value.code == "ai.draft.conflict"
    assert conflict.value.details == {"field": "description"}


@pytest.mark.asyncio
async def test_an_upload_that_timed_out_is_not_retried_and_counted_as_spent(
    db_session: AsyncSession,
    fake: FakeAnthropic,
    alerts: list[tuple[str, dict[str, Any]]],
) -> None:
    """Anthropic may have accepted the batch: no retry (a second, billed
    batch), its estimate stays counted and the operator is told."""
    import anthropic
    import httpx2 as httpx

    admin = await _setup(db_session)
    products = [(await _product(db_session, f"NB TIMEOUT {i}")).id for i in range(2)]
    fake.batch_errors.append(
        anthropic.APITimeoutError(
            request=httpx.Request("POST", "https://api.anthropic.invalid/v1/x")
        )
    )
    before = (await budget.state(db_session)).spent
    batch = await _send(db_session, admin, BatchSelection(product_ids=products))
    assert fake.options == [{"max_retries": 0}]
    assert (batch.status, batch.error_code) == ("failed", "ai.batch.submit_uncertain")
    assert batch.cost_usd == ITEM * 2
    items = await _generations(db_session, batch)
    assert {(g.status, g.cost_usd) for g in items} == {("failed", ITEM)}
    state = await budget.state(db_session)
    assert state.reserved == 0
    assert state.spent - before == ITEM * 2
    assert [k for k, _ in alerts] == ["ai.batch_submit_uncertain"]
    assert alerts[0][1]["items"] == 2


@pytest.mark.asyncio
@pytest.mark.usefixtures("fake")
async def test_the_poller_closes_generations_a_dead_worker_left_open(
    db_session: AsyncSession,
) -> None:
    admin = await _setup(db_session)
    running = (await _product(db_session, "NB ORPHAN RUNNING")).id
    queued = (await _product(db_session, "NB ORPHAN QUEUED")).id
    fresh = (await _product(db_session, "NB ORPHAN FRESH")).id
    estimate = costs.estimate("claude-opus-5-5")
    old = datetime.now(UTC) - batches.ORPHAN_AFTER - timedelta(minutes=1)
    rows = {
        product_id: AiGeneration(
            task="product_sheet",
            entity_type="product",
            entity_id=product_id,
            lang="fr",
            mode="interactive",
            model_requested="claude-opus-5-5",
            prompt_version="test",
            status=status,
            estimated_usd=estimate,
            requested_by_id=admin.id,
            created_at=created,
        )
        for product_id, status, created in (
            (running, "running", old),
            (queued, "queued", old),
            (fresh, "running", datetime.now(UTC)),
        )
    }
    ids = [row.id for row in rows.values()]
    db_session.add_all(rows.values())
    await db_session.commit()
    assert (await budget.state(db_session)).reserved == estimate * 3

    result = await batches.poll_open_batches(db_session)
    assert result["orphans"] == 2
    closed = {
        g.entity_id: g
        for g in (
            await db_session.exec(
                select(AiGeneration).where(col(AiGeneration.id).in_(ids))
            )
        ).all()
    }
    assert (closed[running].status, closed[running].error_code) == (
        "failed",
        "ai.unavailable",
    )
    assert closed[running].cost_usd == estimate  # may have been paid
    assert closed[queued].cost_usd == 0  # never sent
    assert closed[fresh].status == "running"
    assert (await budget.state(db_session)).reserved == estimate
    plan = await batches.plan_batch(
        db_session, BatchSelection(product_ids=[running, queued, fresh])
    )
    assert sorted(str(p.id) for p, _ in plan.items) == sorted(
        [str(running), str(queued)]
    )
    assert plan.skipped["in_progress"] == 1
