"""AI writing, lot 6 step 2, on a real database (Claude replaced by
FakeAnthropic): configurations and their components, categories, pages,
homepage sections and SEO, characteristic labels.

Each accepted draft goes through the admin's own save service: the stored
row is the one a manual save of the same texts gives. A text edited by hand
after the draft is a conflict (409); a legal page is never filled (422) and
its « [À COMPLÉTER : …] » markers are guarded; the facts carry no price, no
cost, no stock and no supplier reference.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import packs as pack_routes
from app.api.routes.admin_categories import AdminCategoryUpdate, update_category
from app.api.routes.content_pages import upsert_page
from app.api.routes.homepage import create_block, replace_block, save_homepage_seo
from app.core.config import settings
from app.core.content_i18n import PACK_FIELDS, translation_status
from app.core.errors import AppError
from app.features.ai_writing import client, translate
from app.features.ai_writing.adapters._text import FORBIDDEN_FACT_WORDS
from app.features.ai_writing.adapters.content_page import ContentPageAdapter
from app.features.ai_writing.apply import accept_draft
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.registry import get_adapter
from app.features.ai_writing.run import request_generation, run_generation
from app.features.ai_writing.schemas import (
    GenerationCreate,
    TextAdviceCopy,
    TextSuggestionOut,
    TranslatedField,
    TranslationCopy,
)
from app.features.content.models import (
    ContentPage,
    ContentPageWrite,
    HomepageBlock,
    HomepageBlockWrite,
    HomepageSeo,
    HomepageSeoWrite,
)
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.pack_update import PackItemWrite, PackWrite
from app.features.system.modules import set_module
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic

pytestmark = pytest.mark.asyncio

#: Values that must never reach the model.
PRICE, COST, SUPPLIER_PRICE, STOCK = "123457", "98761", "87653", "4321"
SECRETS = (PRICE, COST, SUPPLIER_PRICE, STOCK, "SECRET-SKU", "tahiti")
MARKER = "[À COMPLÉTER : numéro RCS]"


class _Request:
    headers: dict[str, str] = {}
    client = SimpleNamespace(host="10.0.0.4")

    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


#: The pack routes take the superuser only as a guard.
ADMIN_GUARD: Any = None


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"host", b"testserver")],
            "scheme": "http",
            "server": ("testserver", 80),
        }
    )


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


def _product(name: str, **extra: Any) -> Product:
    values: dict[str, Any] = {
        "name": name,
        "description": "NAS réseau 4 baies pour la sauvegarde.",
        "manufacturer": "QNAP",
        "vendor_part_number": f"MPN-{uuid.uuid4().hex[:6]}",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal(PRICE),
        "cost_amount": Decimal(COST),
        "supplier_price": Decimal(SUPPLIER_PRICE),
        "supplier_name": "tahiti",
        "supplier_sku": f"SECRET-SKU-{uuid.uuid4().hex[:8]}",
        "supplier_quantity": Decimal(STOCK),
        "is_enriched": True,
    }
    values.update(extra)
    return Product(**values)


def _copy(entity_type: str, **values: str) -> Any:
    """A draft of ``entity_type``: the given fields, the others empty."""
    adapter = get_adapter(entity_type)
    names = adapter.field_names
    return adapter.output_schema.model_validate(
        {
            **{n: values.get(n, "") for n in names},
            "facts_used": {n: ["F1"] if values.get(n) else [] for n in names},
            "missing_facts": [],
        }
    )


async def _draft_of(session: AsyncSession, generation: AiGeneration) -> AiDraft:
    return (
        await session.exec(
            select(AiDraft).where(AiDraft.generation_id == generation.id)
        )
    ).one()


async def _fill(
    session: AsyncSession,
    fake: FakeAnthropic,
    admin: User,
    entity_type: str,
    entity_id: uuid.UUID,
    copy: Any,
    **extra: Any,
) -> AiDraft:
    generation = await request_generation(
        session,
        GenerationCreate(entity_type=entity_type, entity_id=entity_id, **extra),
        admin,
    )
    fake.queue(fa.response(copy))
    done = await run_generation(session, generation)
    assert done.status == "succeeded", done.error_code
    return await _draft_of(session, done)


def _user_turn(fake: FakeAnthropic) -> str:
    content = fake.calls[-1]["messages"][0]["content"]
    return content if isinstance(content, str) else str(content)


def _no_secret(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text, secret


def _fact_labels(text: str) -> list[str]:
    """The labels of the ``F`` lines of a rendered sheet."""
    labels = []
    for line in text.splitlines():
        head, _, rest = line.partition(" ")
        if head.startswith("F") and head[1:].isdigit():
            labels.append(rest.split(":", 1)[0].split("]", 1)[-1].strip().lower())
    return labels


def _no_forbidden_label(text: str) -> None:
    for label in _fact_labels(text):
        for word in FORBIDDEN_FACT_WORDS:
            assert word not in label.split(), (word, label)


# --------------------------------------------------------------------------
# Configurations


async def _pack_seed(session: AsyncSession) -> SimpleNamespace:
    brand = Brand(name="QNAP", slug=f"qnap-{uuid.uuid4().hex[:6]}")
    session.add(brand)
    await session.flush()
    nas = _product("QNAP TS-464", brand_id=brand.id)
    disk = _product("Disque 8 To", manufacturer="Seagate")
    session.add_all([nas, disk])
    seed = SimpleNamespace(brand_id=brand.id, nas=nas.id, disk=disk.id)
    await session.commit()
    await refresh_sale_prices(session)
    return seed


def _pack_body(seed: SimpleNamespace, **fields: Any) -> PackWrite:
    body: dict[str, Any] = {
        "name": "NAS PME",
        "summary": "Un NAS et deux disques.",
        "description": "<p>Texte existant.</p>",
        "brand_id": seed.brand_id,
        "is_published": True,
        "discount_pct": Decimal("5"),
        "translations": {"en": {"name": "SMB NAS"}},
        "items": [
            PackItemWrite(product_id=seed.nas, quantity=1),
            PackItemWrite(product_id=seed.disk, quantity=2, note="Miroir RAID 1"),
        ],
    }
    body.update(fields)
    return PackWrite(**body)


async def _create_pack(session: AsyncSession, body: PackWrite) -> Any:
    return await pack_routes.admin_create_pack(
        body,
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN_GUARD,
    )


async def _pack_row(session: AsyncSession, pack_id: uuid.UUID) -> dict[str, Any]:
    pack = await session.get(Pack, pack_id)
    assert pack is not None
    await session.refresh(pack)
    items = (
        await session.exec(select(PackItem).where(PackItem.pack_id == pack_id))
    ).all()
    return {
        "name": pack.name,
        "summary": pack.summary,
        "description": pack.description,
        "discount_pct": pack.discount_pct,
        "brand_id": pack.brand_id,
        "is_published": pack.is_published,
        "translations": pack.translations,
        "items": sorted(
            (str(i.product_id), i.quantity, i.is_optional, i.note, i.position)
            for i in items
        ),
    }


async def test_pack_draft_is_saved_as_a_manual_save_and_shows_no_price(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    seed = await _pack_seed(db_session)
    ai_pack = await _create_pack(db_session, _pack_body(seed))
    manual_pack = await _create_pack(db_session, _pack_body(seed, name="NAS PME 2"))
    await pack_routes.admin_update_pack(
        manual_pack.id,
        _pack_body(seed, name="NAS PME 2", slug=manual_pack.slug),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
    )

    summary = "Un NAS QNAP quatre baies et deux disques en miroir."
    description = '<p onclick="x">Pour la sauvegarde.</p><script>x</script>'
    draft = await _fill(
        db_session,
        fake,
        admin,
        "pack",
        ai_pack.id,
        _copy("pack", summary=summary, description=description, name="NAS QNAP"),
    )
    turn = _user_turn(fake)
    assert "QNAP TS-464" in turn and "Disque 8 To" in turn
    assert "Miroir RAID 1" in turn and "5 %" in turn
    _no_secret(turn)
    _no_forbidden_label(turn)
    assert draft.base_values["summary"] == "Un NAS et deux disques."

    await accept_draft(
        db_session,
        draft,
        {"summary": summary, "description": description, "name": None},
        force=False,
        actor=admin,
    )
    # The same texts saved by hand on the twin configuration.
    await pack_routes.admin_update_pack(
        manual_pack.id,
        _pack_body(
            seed,
            name="NAS PME 2",
            slug=manual_pack.slug,
            summary=summary,
            description=description,
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
    )
    by_ai = await _pack_row(db_session, ai_pack.id)
    by_hand = await _pack_row(db_session, manual_pack.id)
    assert by_ai["name"] == "NAS PME"
    assert "script" not in (by_ai["description"] or "")
    assert "onclick" not in (by_ai["description"] or "")
    by_hand["name"] = by_ai["name"]
    for row in (by_ai, by_hand):
        row["translations"]["en"].pop("_source", None)
    assert by_ai == by_hand
    pack = await db_session.get(Pack, ai_pack.id)
    assert pack is not None
    status = translation_status(
        pack.translations,
        {f: getattr(pack, f) for f in PACK_FIELDS},
        PACK_FIELDS,
        locales=["en"],
    )
    assert status == {"en": "stale"}


async def test_pack_conflict_then_thin_pack_is_not_sent(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    seed = await _pack_seed(db_session)
    created = await _create_pack(db_session, _pack_body(seed))
    draft = await _fill(
        db_session,
        fake,
        admin,
        "pack",
        created.id,
        _copy("pack", summary="Un NAS QNAP et deux disques."),
        fields=["summary"],
    )
    assert set(draft.fields) == {"summary"}
    # Saved by hand meanwhile: the accept is a conflict.
    await pack_routes.admin_update_pack(
        created.id,
        _pack_body(seed, slug=created.slug, summary="Changé à la main."),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
    )
    await db_session.refresh(draft)
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session, draft, dict(draft.fields), force=False, actor=admin
        )
    assert (conflict.value.code, conflict.value.status_code) == (
        "ai.draft.conflict",
        409,
    )

    empty = await _create_pack(
        db_session,
        _pack_body(seed, name="Vide", items=[], translations={}, is_published=False),
    )
    generation = await request_generation(
        db_session, GenerationCreate(entity_type="pack", entity_id=empty.id), admin
    )
    assert generation.status == "insufficient_data"
    assert len(fake.calls) == 1


async def test_a_component_note_is_accepted_on_its_row_which_keeps_its_id(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    seed = await _pack_seed(db_session)
    created = await _create_pack(db_session, _pack_body(seed))
    disk_line = next(i for i in created.items if i.product_id == seed.disk)
    assert disk_line.id is not None
    draft = await _fill(
        db_session,
        fake,
        admin,
        "pack_item",
        disk_line.id,
        _copy("pack_item", note="Deux disques en miroir pour la sauvegarde."),
    )
    turn = _user_turn(fake)
    assert "NAS PME" in turn and "QNAP TS-464" in turn
    _no_secret(turn)

    # The configuration is saved by hand meanwhile (reordered): same row.
    saved = await pack_routes.admin_update_pack(
        created.id,
        _pack_body(
            seed,
            slug=created.slug,
            items=[
                PackItemWrite(product_id=seed.disk, quantity=2, note="Miroir RAID 1"),
                PackItemWrite(product_id=seed.nas, quantity=1),
            ],
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
    )
    assert saved.items[0].id == disk_line.id
    await db_session.refresh(draft)
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    line = await db_session.get(PackItem, disk_line.id)
    assert line is not None
    await db_session.refresh(line)
    assert line.note == "Deux disques en miroir pour la sauvegarde."
    assert (line.quantity, line.position) == (2, 0)


async def test_pack_translation_is_written_through_the_pack_save(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    seed = await _pack_seed(db_session)
    created = await _create_pack(db_session, _pack_body(seed, translations={}))
    generation = await translate.request_translation(
        db_session, "pack", created.id, admin
    )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[
                    TranslatedField(field="name", text="SMB NAS", items=[]),
                    TranslatedField(
                        field="summary", text="A NAS and two disks.", items=[]
                    ),
                    TranslatedField(
                        field="description", text="<p>Existing text.</p>", items=[]
                    ),
                ],
                notes=[],
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    pack = await db_session.get(Pack, created.id)
    assert pack is not None
    await db_session.refresh(pack)
    assert pack.translations["en"]["summary"] == "A NAS and two disks."
    status = translation_status(
        pack.translations,
        {f: getattr(pack, f) for f in PACK_FIELDS},
        PACK_FIELDS,
        locales=["en"],
    )
    assert status == {"en": "ok"}


# --------------------------------------------------------------------------
# Categories


async def test_category_draft_is_the_admin_patch_and_an_empty_category_is_not_sent(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    parent = Category(name="Stockage")
    db_session.add(parent)
    await db_session.flush()
    category = Category(name="NAS", display_name="Serveurs NAS", parent_id=parent.id)
    twin = Category(name="NAS 2", display_name="Serveurs NAS", parent_id=parent.id)
    empty = Category(name="Vide")
    db_session.add_all([category, twin, empty])
    await db_session.flush()
    brand = Brand(name="QNAP", slug=f"qnap-{uuid.uuid4().hex[:6]}")
    db_session.add(brand)
    await db_session.flush()
    db_session.add_all(
        [
            _product("QNAP TS-264", brand_id=brand.id, category_id=category.id),
            _product("QNAP TS-464", brand_id=brand.id, category_id=category.id),
        ]
    )
    ids = SimpleNamespace(cat=category.id, twin=twin.id, empty=empty.id)
    await db_session.commit()
    await refresh_sale_prices(db_session)

    text = "Des NAS QNAP de 2 à 4 baies pour la sauvegarde du bureau."
    draft = await _fill(
        db_session,
        fake,
        admin,
        "category",
        ids.cat,
        _copy("category", description=text),
    )
    turn = _user_turn(fake)
    assert "QNAP TS-264" in turn and "Stockage" in turn and "QNAP" in turn
    _no_secret(turn)
    _no_forbidden_label(turn)
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    await update_category(
        ids.twin, AdminCategoryUpdate(description=text), db_session, admin
    )
    by_ai = await db_session.get(Category, ids.cat)
    by_hand = await db_session.get(Category, ids.twin)
    assert by_ai is not None and by_hand is not None
    await db_session.refresh(by_ai)
    await db_session.refresh(by_hand)
    assert by_ai.description == by_hand.description == text
    assert by_ai.display_name == "Serveurs NAS"
    assert by_ai.translations == by_hand.translations

    generation = await request_generation(
        db_session,
        GenerationCreate(entity_type="category", entity_id=ids.empty),
        admin,
    )
    assert generation.status == "insufficient_data"
    assert len(fake.calls) == 1


# --------------------------------------------------------------------------
# Pages


async def _page(session: AsyncSession, slug: str, body: str, admin: User) -> Any:
    return await upsert_page(
        slug,
        ContentPageWrite(title="Titre", body_html=body, is_published=True),
        session,
        admin,
    )


async def test_page_draft_is_the_admin_put_and_conflicts_when_edited(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    page = await _page(db_session, "livraison", "<p>Nous livrons.</p>", admin)
    twin = await _page(db_session, "livraison-2", "<p>Nous livrons.</p>", admin)
    body = '<h2>Délais</h2><p onclick="x">Nous livrons à Tahiti.</p>'
    draft = await _fill(
        db_session,
        fake,
        admin,
        "content_page",
        page.id,
        _copy("content_page", body_html=body, title="Livraison"),
    )
    turn = _user_turn(fake)
    assert "/pages/livraison" in turn
    _no_secret(turn)
    _no_forbidden_label(turn)
    await accept_draft(
        db_session,
        draft,
        {"body_html": body, "title": None},
        force=False,
        actor=admin,
    )
    await upsert_page(
        "livraison-2",
        ContentPageWrite(title="Titre", body_html=body, is_published=True),
        db_session,
        admin,
    )
    by_ai = await db_session.get(ContentPage, page.id)
    by_hand = await db_session.get(ContentPage, twin.id)
    assert by_ai is not None and by_hand is not None
    await db_session.refresh(by_ai)
    await db_session.refresh(by_hand)
    assert by_ai.body_html == by_hand.body_html
    cleaned = by_ai.body_html
    assert "onclick" not in by_ai.body_html
    assert (by_ai.title, by_ai.is_published) == ("Titre", True)

    second = await _fill(
        db_session,
        fake,
        admin,
        "content_page",
        page.id,
        _copy("content_page", title="Livraison et retrait"),
        fields=["title"],
    )
    await upsert_page(
        "livraison",
        ContentPageWrite(title="Changé", body_html=cleaned, is_published=True),
        db_session,
        admin,
    )
    await db_session.refresh(second)
    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session, second, dict(second.fields), force=False, actor=admin
        )
    assert conflict.value.status_code == 409


async def test_a_legal_page_is_never_filled_and_its_markers_are_guarded(
    db_session: AsyncSession, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await _admin(db_session)
    body = f"<p>Société au capital de 1 000 F, {MARKER}.</p>"
    legal = await _page(db_session, "mentions-legales", body, admin)

    with pytest.raises(AppError) as refused:
        await request_generation(
            db_session,
            GenerationCreate(entity_type="content_page", entity_id=legal.id),
            admin,
        )
    assert (refused.value.code, refused.value.status_code) == (
        "ai.legal_fill_refused",
        422,
    )
    assert fake.calls == []

    # A draft that got through (made before the page became legal): refused
    # at accept too, its removed marker flagged.
    with monkeypatch.context() as patched:
        patched.setattr(ContentPageAdapter, "check_fill", lambda self, entity: None)
        draft = await _fill(
            db_session,
            fake,
            admin,
            "content_page",
            legal.id,
            _copy("content_page", body_html="<p>Société au capital de 1 000 F.</p>"),
            fields=["body_html"],
        )
    assert ("body_html", "legal_marker_changed", True) in {
        (w["field"], w["code"], w["blocking"]) for w in draft.warnings
    }
    with pytest.raises(AppError) as at_accept:
        await accept_draft(
            db_session, draft, dict(draft.fields), force=True, actor=admin
        )
    assert at_accept.value.code == "ai.legal_fill_refused"
    stored = await db_session.get(ContentPage, legal.id)
    assert stored is not None
    await db_session.refresh(stored)
    assert MARKER in stored.body_html

    # Advice is allowed: a suggestion that drops the marker blocks.
    generation = await request_generation(
        db_session,
        GenerationCreate(
            entity_type="content_page",
            entity_id=legal.id,
            mode="advise",
            advice_kind="proofread",
            texts={"body_html": body},
        ),
        admin,
    )
    assert (generation.options or {})["texts"] == {"body_html": body}
    fake.queue(
        fa.response(
            TextAdviceCopy(
                suggestions=[
                    TextSuggestionOut(
                        field="body_html",
                        original=f"1 000 F, {MARKER}",
                        replacement="1 000 F",
                        reason="plus court",
                    ),
                    TextSuggestionOut(
                        field="body_html",
                        original="Société",
                        replacement="La société",
                        reason="article",
                    ),
                ],
                notes=[],
            )
        )
    )
    done = await run_generation(db_session, generation)
    assert done.status == "succeeded"
    result = done.result or {}
    warned = {(w["field"], w["code"], w["blocking"]) for w in result["warnings"]}
    assert ("suggestion:0", "legal_marker_changed", True) in warned
    assert not any(field == "suggestion:1" and b for field, _c, b in warned)
    assert [s["severity"] for s in result["suggestions"]] == ["warning", "info"]
    # The form's texts are kept as a digest only.
    kept = (done.options or {})["texts"]["body_html"]
    assert set(kept) == {"sha256", "length"}
    stored = await db_session.get(ContentPage, legal.id)
    assert stored is not None
    await db_session.refresh(stored)
    assert stored.body_html == legal.body_html


# --------------------------------------------------------------------------
# Homepage


async def test_a_section_draft_is_the_admin_put_with_the_fields_of_its_kind(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    category = Category(name="NAS", display_name="Serveurs NAS")
    db_session.add(category)
    category_id = category.id
    await db_session.commit()
    write = HomepageBlockWrite(
        kind="banner",
        title="Sauvegardez",
        subtitle="Ancien sous-titre.",
        cta_label="Voir",
        cta_link=f"/catalogue?cat={category_id}",
        is_published=True,
        translations={"en": {"title": "Back up"}},
    )
    block = await create_block(write, _request(), db_session, admin)
    twin = await create_block(write, _request(), db_session, admin)

    with pytest.raises(AppError) as no_alt:
        await request_generation(
            db_session,
            GenerationCreate(
                entity_type="homepage_block", entity_id=block.id, fields=["alt"]
            ),
            admin,
        )
    assert no_alt.value.code == "ai.field_not_allowed"

    subtitle = "Des NAS pour garder les fichiers du bureau."
    draft = await _fill(
        db_session,
        fake,
        admin,
        "homepage_block",
        block.id,
        _copy("homepage_block", subtitle=subtitle, body_html="<p>x</p>"),
    )
    turn = _user_turn(fake)
    assert "Serveurs NAS" in turn
    assert "alt" not in [c for c in turn.split('"') if c == "alt"]
    # A field the kind does not show is never drafted.
    assert set(draft.fields) == {"subtitle"}
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    await replace_block(
        twin.id,
        write.model_copy(update={"subtitle": subtitle}),
        _request(),
        db_session,
        admin,
    )
    by_ai = await db_session.get(HomepageBlock, block.id)
    by_hand = await db_session.get(HomepageBlock, twin.id)
    assert by_ai is not None and by_hand is not None
    await db_session.refresh(by_ai)
    await db_session.refresh(by_hand)
    for name in ("title", "subtitle", "cta_label", "cta_link", "is_published"):
        assert getattr(by_ai, name) == getattr(by_hand, name), name
    assert by_ai.translations == by_hand.translations


async def test_homepage_seo_fill_and_translation(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    db_session.add(Category(name="NAS", display_name="Serveurs NAS"))
    await db_session.commit()
    saved = await save_homepage_seo(
        HomepageSeoWrite(title="Boutique", description="Matériel informatique."),
        db_session,
        admin,
    )
    assert saved.id is not None
    description = "Matériel informatique importé : serveurs NAS et plus."
    draft = await _fill(
        db_session,
        fake,
        admin,
        "homepage_seo",
        saved.id,
        _copy("homepage_seo", description=description),
    )
    assert "Serveurs NAS" in _user_turn(fake)
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    row = await db_session.get(HomepageSeo, saved.id)
    assert row is not None
    await db_session.refresh(row)
    assert (row.title, row.description) == ("Boutique", description)

    generation = await translate.request_translation(
        db_session, "homepage_seo", saved.id, admin
    )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[
                    TranslatedField(field="title", text="Shop", items=[]),
                    TranslatedField(
                        field="description",
                        text="Imported computer hardware: NAS servers and more.",
                        items=[],
                    ),
                ],
                notes=[],
            )
        )
    )
    translated = await _draft_of(
        db_session, await run_generation(db_session, generation)
    )
    await accept_draft(
        db_session, translated, dict(translated.fields), force=False, actor=admin
    )
    await db_session.refresh(row)
    assert row.translations["en"]["title"] == "Shop"
    assert "_source" in row.translations["en"]


# --------------------------------------------------------------------------
# Characteristic labels


async def test_a_spec_label_is_translated_only(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    from datetime import UTC, datetime

    from app.features.product.models.spec_definition import SpecDefinition

    admin = await _admin(db_session)
    spec = SpecDefinition(
        key=f"memory_{uuid.uuid4().hex[:6]}",
        label_fr="Mémoire vive",
        type="numeric",
        unit="Go",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(spec)
    spec_id = spec.id
    await db_session.commit()

    with pytest.raises(AppError) as no_fill:
        await request_generation(
            db_session,
            GenerationCreate(entity_type="spec_definition", entity_id=spec_id),
            admin,
        )
    assert no_fill.value.code == "ai.mode_not_allowed"

    generation = await translate.request_translation(
        db_session, "spec_definition", spec_id, admin
    )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[TranslatedField(field="label_fr", text="Memory", items=[])],
                notes=[],
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    await accept_draft(db_session, draft, dict(draft.fields), force=False, actor=admin)
    stored = await db_session.get(SpecDefinition, spec_id)
    assert stored is not None
    await db_session.refresh(stored)
    assert stored.label_fr == "Mémoire vive"
    assert stored.translations["en"]["label_fr"] == "Memory"
    assert "_source" in stored.translations["en"]


# --------------------------------------------------------------------------
# Review fixes of lot 6


async def test_a_legal_page_is_never_translated_by_the_ai(
    db_session: AsyncSession, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes import admin_ai

    admin = await _admin(db_session)
    body = f"<p>Société au capital de 1 000 F, {MARKER}.</p>"
    legal = await _page(db_session, "cgv", body, admin)

    with pytest.raises(AppError) as refused:
        await translate.request_translation(db_session, "content_page", legal.id, admin)
    assert (refused.value.code, refused.value.status_code) == (
        "ai.legal_fill_refused",
        422,
    )
    with pytest.raises(AppError) as through_assist:
        await request_generation(
            db_session,
            GenerationCreate(
                entity_type="content_page", entity_id=legal.id, task="translate"
            ),
            admin,
        )
    assert through_assist.value.code == "ai.legal_fill_refused"
    with pytest.raises(AppError) as at_preview:
        await admin_ai.preview(
            db_session,
            admin,
            GenerationCreate(
                entity_type="content_page", entity_id=legal.id, task="translate"
            ),
        )
    assert at_preview.value.code == "ai.legal_fill_refused"
    assert fake.calls == []

    # A translation that got through (made before the page became legal),
    # with its marker translated: refused at accept, the page untouched.
    with monkeypatch.context() as patched:
        patched.setattr(
            ContentPageAdapter, "check_translate", lambda self, entity: None
        )
        generation = await translate.request_translation(
            db_session, "content_page", legal.id, admin
        )
    fake.queue(
        fa.response(
            TranslationCopy(
                fields=[
                    TranslatedField(
                        field="body_html",
                        text="<p>Company with a capital of 1,000 F, "
                        "[TO BE COMPLETED: RCS number].</p>",
                        items=[],
                    )
                ],
                notes=[],
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    with pytest.raises(AppError) as at_accept:
        await accept_draft(
            db_session, draft, dict(draft.fields), force=True, actor=admin
        )
    assert at_accept.value.code == "ai.legal_fill_refused"
    stored = await db_session.get(ContentPage, legal.id)
    assert stored is not None
    await db_session.refresh(stored)
    assert "en" not in (stored.translations or {})


async def test_a_field_button_never_replaces_a_draft_waiting_on_other_fields(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    seed = await _pack_seed(db_session)
    pack = await _create_pack(db_session, _pack_body(seed))
    whole = await _fill(
        db_session,
        fake,
        admin,
        "pack",
        pack.id,
        _copy("pack", name="NAS pour PME", summary="Un NAS QNAP et deux disques."),
    )
    with pytest.raises(AppError) as pending:
        await request_generation(
            db_session,
            GenerationCreate(entity_type="pack", entity_id=pack.id, fields=["name"]),
            admin,
        )
    assert (pending.value.code, pending.value.status_code) == (
        "ai.draft.other_pending",
        409,
    )
    assert pending.value.details == {"draft_id": str(whole.id)}
    await db_session.refresh(whole)
    assert whole.status == "proposed"

    # The whole form asks again: it replaces the draft (a regeneration).
    again = await _fill(
        db_session,
        fake,
        admin,
        "pack",
        pack.id,
        _copy("pack", name="NAS pour petites entreprises"),
    )
    await db_session.refresh(whole)
    assert whole.status == "superseded"
    # A draft of the same field is regenerated from the field's button.
    await db_session.refresh(again)
    assert set(again.fields) == {"name"}
    name_only = await _fill(
        db_session,
        fake,
        admin,
        "pack",
        pack.id,
        _copy("pack", name="NAS PME"),
        fields=["name"],
    )
    await db_session.refresh(again)
    assert (again.status, name_only.status) == ("superseded", "proposed")


async def _advice(session: AsyncSession, admin: User, page_id: uuid.UUID) -> Any:
    return await request_generation(
        session,
        GenerationCreate(
            entity_type="content_page",
            entity_id=page_id,
            mode="advise",
            advice_kind="proofread",
            texts={"body_html": "<p>Brouillon non enregistré du formulaire.</p>"},
        ),
        admin,
    )


def _texts_dropped(generation: AiGeneration) -> None:
    options = generation.options or {}
    kept = options["texts"]["body_html"]
    assert set(kept) == {"sha256", "length"}, kept
    assert "Brouillon" not in str(options)
    assert options.get("texts_dropped_at")


async def test_the_form_texts_never_stay_in_clear_whatever_the_outcome(
    db_session: AsyncSession, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await _admin(db_session)
    page = await _page(db_session, "livraison-x", "<p>Nous livrons.</p>", admin)
    page_id = page.id

    # The page went before the run: failed, texts dropped.
    gone_id = (await _advice(db_session, admin, page_id)).id
    row = await db_session.get(ContentPage, page_id)
    assert row is not None
    row.is_active = False
    db_session.add(row)
    await db_session.commit()
    failed = await run_generation(
        db_session, await _reload_generation(db_session, gone_id)
    )
    assert failed.status == "failed"
    _texts_dropped(await _reload_generation(db_session, failed.id))
    row = await db_session.get(ContentPage, page_id)
    assert row is not None
    row.is_active = True
    db_session.add(row)
    await db_session.commit()

    # The module turned off before the run: cancelled, texts dropped.
    off_id = (await _advice(db_session, admin, page_id)).id
    await set_module(db_session, "ai_writing", False)
    await db_session.commit()
    cancelled = await run_generation(
        db_session, await _reload_generation(db_session, off_id)
    )
    assert (cancelled.status, cancelled.error_code) == ("canceled", "module.disabled")
    _texts_dropped(await _reload_generation(db_session, cancelled.id))
    await set_module(db_session, "ai_writing", True)
    await db_session.commit()

    # The queue is down: not queued, texts dropped.
    async def down() -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.core.arq_worker.get_redis_pool", down)
    with pytest.raises(AppError) as not_queued:
        await _advice(db_session, admin, page_id)
    assert not_queued.value.code == "ai.queue_failed"
    lost = await _reload_generation(
        db_session, uuid.UUID(not_queued.value.details["generation_id"])
    )
    assert lost.status == "failed"
    _texts_dropped(lost)
    assert fake.calls == []


async def _reload_generation(
    session: AsyncSession, generation_id: uuid.UUID
) -> AiGeneration:
    session.expire_all()
    row = await session.get(AiGeneration, generation_id)
    assert row is not None
    return row
