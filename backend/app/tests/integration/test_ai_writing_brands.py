"""AI writing, lot 2, on a real database (Claude replaced by FakeAnthropic).

A brand sheet is built from the shop's catalogue only (never a price, a
cost, a stock or a supplier reference); a draft of the brand page is
accepted one field at a time, the other fields and the translations left as
they are; the hook of one « Notre sélection » line is accepted on that line
only, which keeps its id when the admin saves the selection.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import admin_ai, brand_pages
from app.api.routes.brand_pages import (
    BrandHighlightsWrite,
    BrandHighlightWrite,
    BrandWrite,
)
from app.core.config import settings
from app.core.content_i18n import BRAND_FIELDS, translation_status
from app.core.errors import AppError
from app.features.ai_writing import client
from app.features.ai_writing.apply import accept_draft
from app.features.ai_writing.facts import brand_sheet
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import request_generation, run_generation
from app.features.ai_writing.schemas import (
    BrandCopy,
    GenerationCreate,
    HighlightCopy,
)
from app.features.product.models.brand import Brand, BrandHighlight
from app.features.product.models.product import PricingMode, Product
from app.features.system.modules import set_module
from app.features.system.settings_service import write_setting
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices
from app.tests.utils import fake_anthropic as fa
from app.tests.utils.fake_anthropic import FakeAnthropic

pytestmark = pytest.mark.asyncio


class _Request:
    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


ADMIN_GUARD: Any = None  # the brand routes take the superuser only as a guard

#: Values that must never reach the model.
PRICE, COST, SUPPLIER_PRICE, STOCK = "123457", "98761", "87653", "4321"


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


def _nas(name: str, brand_id: uuid.UUID, **extra: Any) -> Product:
    values: dict[str, Any] = {
        "name": name,
        "description": "NAS réseau 4 baies pour la sauvegarde.",
        "brand_id": brand_id,
        "manufacturer": "QNAP",
        "vendor_part_number": f"MPN-{name}",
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


async def _seed(session: AsyncSession) -> tuple[Brand, list[Product]]:
    brand = Brand(
        name="QNAP",
        slug=f"qnap-{uuid.uuid4().hex[:6]}",
        description="NAS et stockage réseau.",
        long_description="<p>Texte long existant.</p>",
        quote_title="Un devis NAS",
        quote_text="Dites-nous combien de postes.",
        translations={
            "en": {
                "description": "NAS and network storage.",
                "long_description": "<p>Existing long text.</p>",
            }
        },
    )
    session.add(brand)
    await session.flush()
    rows = [
        _nas("QNAP TS-264", brand.id),
        _nas("QNAP TS-464", brand.id),
        _nas("QNAP TS-873A", brand.id),
    ]
    session.add_all(rows)
    brand_id, slug = brand.id, brand.slug
    product_ids = [p.id for p in rows]
    await session.commit()
    await refresh_sale_prices(session)
    # Saved once through the admin: the English texts are stamped « ok ».
    await brand_pages.admin_update_brand(
        brand_id,
        BrandWrite(
            name="QNAP",
            slug=slug,
            description="NAS et stockage réseau.",
            long_description="<p>Texte long existant.</p>",
            quote_title="Un devis NAS",
            quote_text="Dites-nous combien de postes.",
            translations={
                "en": {
                    "description": "NAS and network storage.",
                    "long_description": "<p>Existing long text.</p>",
                }
            },
        ),
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN_GUARD,
    )
    saved = await session.get(Brand, brand_id)
    assert saved is not None
    await session.refresh(saved)
    products: list[Product] = []
    for product_id in product_ids:
        product = await session.get(Product, product_id)
        assert product is not None
        await session.refresh(product)
        products.append(product)
    return saved, products


def _brand_copy(**overrides: Any) -> BrandCopy:
    values: dict[str, Any] = {
        "description": "QNAP chez nous : des NAS réseau, du 2 au 8 baies.",
        "long_description_html": (
            "<p>Des NAS pour la sauvegarde.</p><h2>Garantie et service</h2>"
            "<p>[à compléter : garantie]</p>"
        ),
        "quote_title": "Équiper votre bureau d'un NAS QNAP",
        "quote_text": "Indiquez le nombre de postes et le volume à sauvegarder.",
        "facts_used": {
            "description": ["F1", "F5"],
            "long_description": ["F1"],
            "quote_title": ["F1"],
            "quote_text": [],
        },
        "missing_facts": ["garantie constructeur"],
    }
    values.update(overrides)
    return BrandCopy.model_validate(values)


async def _draft_of(session: AsyncSession, generation: AiGeneration) -> AiDraft:
    return (
        await session.exec(
            select(AiDraft).where(AiDraft.generation_id == generation.id)
        )
    ).one()


async def test_brand_sheet_carries_the_catalogue_but_no_price_or_internal_field(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, products = await _seed(db_session)
    brand_id = brand.id
    db_session.add(
        BrandHighlight(
            brand_id=brand_id,
            product_id=products[1].id,
            position=0,
            label="PME, 20 postes",
        )
    )
    await db_session.commit()
    await db_session.refresh(brand)

    sheet = await brand_sheet(db_session, brand, human_facts="Garantie 3 ans")
    text = sheet.render() + "\n" + sheet.render_human()
    assert "Marque: QNAP" in text
    assert "Produits de la marque en vente: 3" in text
    assert "3 neuf(s), 0 reconditionné(s)" in text
    assert text.count("Produit représentatif") == 3
    assert "Notre sélection: QNAP TS-464" in text and "PME, 20 postes" in text
    assert "Résumé actuel: NAS et stockage réseau." in text
    assert "H1 [human] Fait fourni: Garantie 3 ans" in text
    for secret in (PRICE, COST, SUPPLIER_PRICE, STOCK, "SECRET-SKU", "tahiti"):
        assert secret not in text, secret

    generation = await request_generation(
        db_session,
        GenerationCreate(
            task="brand_sheet",
            entity_type="brand",
            entity_id=brand_id,
            human_facts="Garantie 3 ans",
        ),
        admin,
    )
    assert generation.prompt_version.startswith("brand-")
    fake.queue(fa.response(_brand_copy()))
    done = await run_generation(db_session, generation)
    assert done.status == "succeeded"
    call = fake.calls[0]
    assert call["output_config"]["format"] == client.output_format(BrandCopy)
    assert "brand pages" in call["system"][0]["text"]
    user_turn = call["messages"][0]["content"]
    assert "<faits_humains>" in user_turn
    for secret in (PRICE, COST, SUPPLIER_PRICE, STOCK, "SECRET-SKU"):
        assert secret not in user_turn, secret


async def test_accepting_one_brand_field_leaves_the_others_and_the_translations(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, _ = await _seed(db_session)
    brand_id = brand.id
    before_translations = dict(brand.translations)
    generation = await request_generation(
        db_session,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
        admin,
    )
    fake.queue(fa.response(_brand_copy()))
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    assert draft.entity_type == "brand"
    assert draft.base_values["quote_title"] == "Un devis NAS"
    codes = {(w["field"], w["code"], w["blocking"]) for w in draft.warnings}
    # No H line: the placeholder blocks, the « garantie » is flagged.
    assert ("long_description", "placeholder", True) in codes

    # The long text cannot be accepted with its placeholder.
    with pytest.raises(AppError) as blocked:
        await accept_draft(
            db_session,
            draft,
            {"long_description": draft.fields["long_description"]},
            force=False,
            actor=admin,
        )
    assert blocked.value.code == "ai.draft.field_blocked"

    done = await accept_draft(
        db_session,
        draft,
        {
            "description": "  QNAP chez nous : des NAS réseau.  ",
            "long_description": None,
            "quote_title": None,
        },
        force=False,
        actor=admin,
    )
    assert done.status == "partially_accepted"
    assert done.field_states == {
        "description": "edited",
        "long_description": "ignored",
        "quote_title": "ignored",
        "quote_text": "ignored",
    }
    saved = await db_session.get(Brand, brand_id)
    assert saved is not None
    await db_session.refresh(saved)
    assert saved.description == "QNAP chez nous : des NAS réseau."
    assert saved.long_description == "<p>Texte long existant.</p>"
    assert saved.quote_title == "Un devis NAS"
    assert saved.quote_text == "Dites-nous combien de postes."
    assert saved.translations == before_translations
    # The English summary now lags behind its source: « à revoir ».
    status = translation_status(
        saved.translations,
        {f: getattr(saved, f) for f in BRAND_FIELDS},
        BRAND_FIELDS,
        locales=["fr", "en"],
    )
    assert status["en"] == "stale"

    listed = await brand_pages.admin_list_brands(
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
        q="QNAP",
    )
    row = next(b for b in listed.data if b.id == brand_id)
    assert row.ai_pending.get("fr") is False


async def test_brand_conflict_then_force_and_html_cleaned(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, _ = await _seed(db_session)
    brand_id = brand.id
    generation = await request_generation(
        db_session,
        GenerationCreate(
            task="brand_sheet",
            entity_type="brand",
            entity_id=brand_id,
            human_facts="Garantie constructeur 3 ans, SAV à Papeete",
        ),
        admin,
    )
    fake.queue(
        fa.response(
            _brand_copy(
                long_description_html=(
                    "<p>Des NAS.</p><h2>Garantie et service</h2>"
                    "<p>Garantie constructeur 3 ans.</p>"
                )
            )
        )
    )
    draft = await _draft_of(db_session, await run_generation(db_session, generation))
    # The warranty comes from an H line: no service warning.
    assert not any(w["code"] == "service_claim_without_fact" for w in draft.warnings)

    listed = await brand_pages.admin_list_brands(
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN_GUARD,
        q="QNAP",
    )
    row = next(b for b in listed.data if b.id == brand_id)
    assert row.ai_pending.get("fr") is True

    await db_session.refresh(brand)
    brand.long_description = "<p>Modifié à la main entre-temps.</p>"
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(draft)

    with pytest.raises(AppError) as conflict:
        await accept_draft(
            db_session,
            draft,
            {"long_description": draft.fields["long_description"]},
            force=False,
            actor=admin,
        )
    assert conflict.value.code == "ai.draft.conflict"
    assert conflict.value.status_code == 409

    await accept_draft(
        db_session,
        draft,
        {"long_description": '<p onclick="x">Des NAS.</p><script>alert(1)</script>'},
        force=True,
        actor=admin,
    )
    saved = await db_session.get(Brand, brand_id)
    assert saved is not None
    await db_session.refresh(saved)
    assert "script" not in (saved.long_description or "")
    assert "onclick" not in (saved.long_description or "")
    assert saved.description == "NAS et stockage réseau."


async def test_highlight_hook_is_accepted_on_its_line_only_and_the_line_keeps_its_id(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, (small_row, medium_row, _rack) = await _seed(db_session)
    brand_id = brand.id
    small = SimpleNamespace(id=small_row.id)
    medium = SimpleNamespace(id=medium_row.id)
    saved = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(
                    product_id=medium.id,
                    label="PME",
                    pitch="Ancien argument.",
                    translations={"en": {"label": "SMB"}},
                ),
                BrandHighlightWrite(product_id=small.id, label="TPE"),
            ]
        ),
        db_session,
        ADMIN_GUARD,
    )
    line_id = saved[0].id

    generation = await request_generation(
        db_session,
        GenerationCreate(
            task="brand_highlight", entity_type="brand_highlight", entity_id=line_id
        ),
        admin,
    )
    fake.queue(
        fa.response(
            HighlightCopy.model_validate(
                {
                    "label": "PME, 20 postes",
                    "pitch": "Quatre baies pour la sauvegarde et le partage.",
                    "facts_used": {"label": ["F1"], "pitch": ["F2"]},
                    "missing_facts": [],
                }
            )
        )
    )
    done = await run_generation(db_session, generation)
    assert done.status == "succeeded"
    user_turn = fake.calls[0]["messages"][0]["content"]
    assert "Page de la marque: QNAP" in user_turn
    assert "Autre produit de la sélection: QNAP TS-264 — TPE" in user_turn
    for secret in (PRICE, COST, SUPPLIER_PRICE, STOCK, "SECRET-SKU"):
        assert secret not in user_turn, secret
    draft = await _draft_of(db_session, done)
    assert draft.base_values == {"label": "PME", "pitch": "Ancien argument."}

    # The selection is saved meanwhile (reordered): the line keeps its id.
    again = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(product_id=small.id, label="TPE"),
                BrandHighlightWrite(
                    product_id=medium.id,
                    label="PME",
                    pitch="Ancien argument.",
                    translations={"en": {"label": "SMB"}},
                ),
            ]
        ),
        db_session,
        ADMIN_GUARD,
    )
    assert again[1].id == line_id
    assert again[1].ai_pending.get("fr") is True
    await db_session.refresh(draft)

    await accept_draft(
        db_session,
        draft,
        {"label": None, "pitch": draft.fields["pitch"]},
        force=False,
        actor=admin,
    )
    line = await db_session.get(BrandHighlight, line_id)
    assert line is not None
    await db_session.refresh(line)
    assert line.pitch == "Quatre baies pour la sauvegarde et le partage."
    assert line.label == "PME"
    assert line.position == 1
    assert line.translations["en"]["label"] == "SMB"
    other = (
        await db_session.exec(
            select(BrandHighlight).where(
                BrandHighlight.brand_id == brand_id,
                BrandHighlight.product_id == small.id,
            )
        )
    ).one()
    assert (other.label, other.pitch) == ("TPE", None)


async def test_brand_without_products_or_facts_is_not_sent(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand = Brand(name="Inconnue", slug=f"inconnue-{uuid.uuid4().hex[:6]}")
    db_session.add(brand)
    brand_id = brand.id
    await db_session.commit()
    generation = await request_generation(
        db_session,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
        admin,
    )
    assert generation.status == "insufficient_data"
    assert fake.calls == []

    with pytest.raises(AppError) as wrong:
        await request_generation(
            db_session,
            GenerationCreate(
                task="brand_sheet", entity_type="product", entity_id=brand_id
            ),
            admin,
        )
    assert wrong.value.code == "ai.task.unsupported"

    with pytest.raises(AppError) as missing:
        await request_generation(
            db_session,
            GenerationCreate(
                task="brand_highlight",
                entity_type="brand_highlight",
                entity_id=uuid.uuid4(),
            ),
            admin,
        )
    assert missing.value.code == "brand.highlight_not_found"


# --------------------------------------------------------------------------
# The official website (read before the draft)


def _web_reply(text: str, *, searches: int = 1) -> SimpleNamespace:
    used = fa.usage(input_tokens=30_000, output_tokens=900)
    used.server_tool_use = SimpleNamespace(
        web_search_requests=searches, web_fetch_requests=3
    )
    return SimpleNamespace(
        model="claude-sonnet-5-5",
        stop_reason="end_turn",
        stop_details=None,
        usage=used,
        content=[SimpleNamespace(type="text", text=text)],
        _request_id="req_web_0001",
    )


async def _with_website(session: AsyncSession, brand_id: uuid.UUID) -> None:
    brand = await session.get(Brand, brand_id)
    assert brand is not None
    brand.website_url = "https://www.qnap.com/fr-fr"
    session.add(brand)
    await session.commit()


async def test_a_brand_with_a_website_is_drafted_with_what_its_site_says(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, _ = await _seed(db_session)
    brand_id = brand.id
    without = await brand_pages_preview(db_session, admin, brand_id)
    await _with_website(db_session, brand_id)
    with_site = await brand_pages_preview(db_session, admin, brand_id)
    assert (without.web_domain, with_site.web_domain) == (None, "qnap.com")
    assert with_site.estimated_usd > without.estimated_usd

    generation = await request_generation(
        db_session,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
        admin,
    )
    assert (generation.options or {})["web_url"] == "https://www.qnap.com/fr-fr"
    fake.queue(
        _web_reply(
            "- QNAP conçoit des NAS depuis 2004 | https://www.qnap.com/fr-fr/about\n"
            "- Un revendeur le dit | https://reseller.example.com/qnap",
            searches=2,
        ),
        fa.response(
            _brand_copy(
                facts_used={
                    "description": ["F1", "W1"],
                    "long_description": ["F1"],
                    "quote_title": ["F1"],
                    "quote_text": [],
                }
            )
        ),
    )
    generation = await run_generation(db_session, generation)
    draft = await _draft_of(db_session, generation)

    # The research ran first, on the brand's domain only, then the draft
    # with the W line (only the one sourced on that domain).
    research, drafting = fake.calls
    assert all(t["allowed_domains"] == ["qnap.com"] for t in research["tools"])
    assert "tools" not in drafting
    user_turn = drafting["messages"][0]["content"]
    assert "W1" in user_turn and "depuis 2004" in user_turn
    assert "revendeur" not in user_turn
    stored = (generation.options or {})["web_facts"]
    assert stored == [
        {
            "text": "QNAP conçoit des NAS depuis 2004",
            "url": "https://www.qnap.com/fr-fr/about",
        }
    ]
    assert (generation.options or {})["web"]["searches"] == 2
    # Its tokens and searches are in the generation's cost.
    assert generation.input_tokens is not None and generation.input_tokens >= 30_000
    assert generation.cost_usd is not None and generation.cost_usd > Decimal("0.02")
    assert not any(w["code"] == "web_unavailable" for w in draft.warnings)

    # The review shows the page behind the W line.
    detail = await admin_ai.read_draft(db_session, admin, draft.id)
    web_lines = [f for f in (detail.facts or []) if f.id == "W1"]
    assert [(f.source, f.url) for f in web_lines] == [
        ("web", "https://www.qnap.com/fr-fr/about")
    ]


async def test_a_website_that_cannot_be_read_leaves_the_draft_to_the_catalogue(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, _ = await _seed(db_session)
    brand_id = brand.id
    await _with_website(db_session, brand_id)
    generation = await request_generation(
        db_session,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
        admin,
    )
    fake.queue(
        fa.api_error(anthropic.BadRequestError, 400),
        fa.response(_brand_copy()),
    )
    generation = await run_generation(db_session, generation)
    draft = await _draft_of(db_session, generation)

    assert generation.status == "succeeded"
    assert (generation.options or {})["web_facts"] == []
    assert (generation.options or {})["web"]["error"] == "ai.web_unavailable"
    assert {
        "field": "_sheet",
        "code": "web_unavailable",
        "blocking": False,
        "detail": "ai.web_unavailable",
    } in draft.warnings
    assert "W1" not in fake.calls[1]["messages"][0]["content"]


async def test_the_website_is_not_read_when_the_setting_is_off(
    db_session: AsyncSession, fake: FakeAnthropic
) -> None:
    admin = await _admin(db_session)
    brand, _ = await _seed(db_session)
    brand_id = brand.id
    await _with_website(db_session, brand_id)
    await write_setting(db_session, "ai_web_research", "false")

    generation = await request_generation(
        db_session,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
        admin,
    )
    assert "web_url" not in (generation.options or {})
    fake.queue(fa.response(_brand_copy()))
    generation = await run_generation(db_session, generation)
    assert len(fake.calls) == 1
    assert "web_facts" not in (generation.options or {})


async def brand_pages_preview(
    session: AsyncSession, admin: User, brand_id: uuid.UUID
) -> Any:
    return await admin_ai.preview(
        session,
        admin,
        GenerationCreate(task="brand_sheet", entity_type="brand", entity_id=brand_id),
    )
