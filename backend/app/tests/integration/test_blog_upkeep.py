"""Integration tests (real DB): the blog « Conseils », lot 3 — the views of
an article (counted from the browser, visible articles only, shown in the
admin list), the homepage block « Derniers conseils » (automatic, hidden
when the blog is off or not written lately), the articles of a brand and of
a product, and the daily upkeep check with its weekly alert."""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.pagination import Pagination
from app.api.routes import blog as blog_routes
from app.api.routes.homepage import create_block, get_homepage
from app.core import operator_messages
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.blog import maintenance
from app.features.blog.models import BlogPost, BlogPostViewDaily
from app.features.content.models import HomepageBlockWrite
from app.features.product.models.brand import Brand
from app.features.product.models.product import Product
from app.features.system.modules import set_module
from app.tests.integration.test_blog import (
    _cover,
    _create,
    _get,
    _list,
    _products,
    _publish,
    _request,
    _setup,  # noqa: F401 - autouse fixture
    _user,
    mails,  # noqa: F401 - autouse fixture
)
from app.tests.integration.test_media_and_homepage import _admin, _fresh


async def _published(
    session: AsyncSession,
    editor: uuid.UUID,
    *,
    days_ago: float = 1,
    **fields: Any,
) -> blog_routes.AdminBlogPost:
    cover = await _cover(session)
    post = await _create(session, editor, cover_media_id=cover, **fields)
    return await _publish(
        session,
        post.id,
        editor,
        utcnow() - datetime.timedelta(days=days_ago),
    )


async def _views(session: AsyncSession, post_id: uuid.UUID) -> int:
    rows = await session.exec(
        select(BlogPostViewDaily).where(col(BlogPostViewDaily.post_id) == post_id)
    )
    return sum(r.views for r in rows.all())


@pytest.mark.asyncio
async def test_views_are_counted_for_visible_articles_only(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    post = await _published(db_session, editor)
    draft = await _create(db_session, editor, title="Brouillon")

    for _ in range(3):
        response = await blog_routes.track_post_view(post.id, db_session)
        assert response.status_code == 204
    # A draft, an unknown article: the same answer, nothing counted.
    assert (await blog_routes.track_post_view(draft.id, db_session)).status_code == 204
    await blog_routes.track_post_view(uuid.uuid4(), db_session)
    assert await _views(db_session, post.id) == 3
    assert await _views(db_session, draft.id) == 0

    # An older day counts in all, not in the last 30 days.
    db_session.add(
        BlogPostViewDaily(
            post_id=post.id,
            day=utcnow().date() - datetime.timedelta(days=45),
            views=10,
        )
    )
    await db_session.commit()
    listed = await blog_routes.admin_list_posts(
        _request(),
        db_session,
        await _get(db_session, editor),
        page=Pagination(skip=0, limit=25),
    )
    row = next(r for r in listed.data if r.id == post.id)
    assert (row.views_30d, row.views_total) == (3, 13)
    detail = await blog_routes.admin_get_post(
        post.id,
        _request(),
        db_session,
        await _get(db_session, editor),
    )
    assert (detail.views_30d, detail.views_total) == (3, 13)


@pytest.mark.asyncio
async def test_articles_of_a_brand_and_of_a_product(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    brand = Brand(name="Synology", slug="synology")
    db_session.add(brand)
    brand_id = brand.id
    await db_session.commit()
    ids = await _products(db_session, 2)
    variant = Product(
        name="Variante",
        parent_product_id=ids[0],
        description="x",
        supplier_name="tahiti",
        supplier_sku=f"sku-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(variant)
    variant_id = variant.id
    await db_session.commit()
    on_brand = await _published(db_session, editor, brand_id=brand_id)
    citing = await _published(
        db_session,
        editor,
        title="Sauvegarder un poste",
        products=[blog_routes.BlogPostProductWrite(product_id=variant_id)],
    )
    # « Nos conseils sur <marque> » on the brand page.
    assert await _list(db_session, brand_id=brand_id) == [on_brand.slug]
    # « Guides sur ce produit »: an article citing one of its variants too.
    assert await _list(db_session, product_id=ids[0]) == [citing.slug]
    assert await _list(db_session, product_id=variant_id) == [citing.slug]
    assert await _list(db_session, product_id=ids[1]) == []


async def _latest_section(
    session: AsyncSession, **config: Any
) -> list[blog_routes.BlogPostCard] | None:
    admin = await _admin(session)
    await create_block(
        HomepageBlockWrite.model_validate(
            {"kind": "latest_articles", "is_published": True, "config": config}
        ),
        _request(),
        session,
        await _fresh(session, admin),
    )
    page = await get_homepage(_request(), session)
    sections = [s for s in page.sections if s.kind == "latest_articles"]
    return sections[0].articles if sections else None


@pytest.mark.asyncio
async def test_homepage_latest_articles(db_session: AsyncSession) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    old = await _published(db_session, editor, title="Ancien guide", days_ago=90)
    news = await _published(
        db_session, editor, title="Nouveauté", kind="actualite", days_ago=5
    )
    guide = await _published(db_session, editor, title="Guide récent", days_ago=2)

    # Blog off: never on the homepage.
    assert await _latest_section(db_session, limit=2) is None
    await set_module(db_session, "blog", True)
    await db_session.commit()
    cards = await _latest_section(db_session, limit=2)
    assert cards is not None
    assert [c.slug for c in cards] == [guide.slug, news.slug]

    # A section of the blog only; the older articles still show while the
    # latest one is recent.
    page = await get_homepage(_request(), db_session)
    assert old.slug not in {c.slug for s in page.sections for c in s.articles or []}

    # Nothing written for longer than the maximum age: hidden.
    for post_id in (news.id, guide.id):
        row = await db_session.get(BlogPost, post_id)
        assert row is not None
        row.published_at = utcnow() - datetime.timedelta(days=100)
        db_session.add(row)
    await db_session.commit()
    page = await get_homepage(_request(), db_session)
    assert [s for s in page.sections if s.kind == "latest_articles"] == []


@pytest.mark.asyncio
async def test_homepage_latest_articles_of_a_section(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    await set_module(db_session, "blog", True)
    await db_session.commit()
    news = await _published(db_session, editor, title="Nouveauté", kind="actualite")
    await _published(db_session, editor, title="Guide", days_ago=0.5)
    cards = await _latest_section(db_session, kind="actualite", max_age_days=30)
    assert cards is not None and [c.slug for c in cards] == [news.slug]


@pytest.mark.asyncio
async def test_homepage_latest_articles_settings_are_checked(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    for config in (
        {"kind": "tutoriel"},
        {"limit": 0},
        {"max_age_days": 3},
        {"tags": ["nas"]},
    ):
        with pytest.raises(AppError) as invalid:
            await create_block(
                HomepageBlockWrite.model_validate(
                    {"kind": "latest_articles", "config": config}
                ),
                _request(),
                db_session,
                await _fresh(db_session, admin),
            )
        assert invalid.value.code == "homepage.config"


@pytest.mark.asyncio
async def test_daily_check_and_weekly_alert(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    async def capture(message: str, **_kwargs: Any) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr("app.core.alerting.send_alert", capture)
    monkeypatch.setattr(operator_messages, "operator_locale", lambda: "en")

    # Blog off: nothing checked.
    assert (await maintenance.check_posts(db_session))["status"] == "skipped"
    await set_module(db_session, "blog", True)
    await db_session.commit()

    editor = await _user(db_session, "editor", staff_role="editor")
    ids = await _products(db_session, 2)
    fine = await _published(db_session, editor, title="Tout va bien")
    citing = await _published(
        db_session,
        editor,
        title="Produit retiré",
        products=[blog_routes.BlogPostProductWrite(product_id=ids[0])],
    )
    translated = await _published(
        db_session,
        editor,
        title="Traduit",
        translations={"en": {"title": "Translated", "body_html": "<p>Text</p>"}},
    )
    draft = await _create(db_session, editor, title="Brouillon oublié")

    # Monday 08:00 at Tahiti (UTC−10), the shop's default clock.
    monday = datetime.datetime(2026, 12, 7, 18, 0, tzinfo=datetime.UTC)
    tuesday = monday + datetime.timedelta(days=1)
    clean = await maintenance.check_posts(db_session, now=monday)
    assert clean["checked"] == 3 and clean["flagged"] == 0
    assert clean["alerted"] is False and sent == []

    product = await db_session.get(Product, ids[0])
    assert product is not None
    product.is_active = False
    db_session.add(product)
    source = await db_session.get(BlogPost, translated.id)
    assert source is not None
    source.title = "Traduit, puis corrigé"
    db_session.add(source)
    due = await db_session.get(BlogPost, fine.id)
    assert due is not None
    # Before the Monday checked (a fixed date: one taken from today stopped
    # being « before Monday » once the calendar passed it), hence before
    # today too.
    due.review_after = datetime.date(2026, 12, 5)
    db_session.add(due)
    # A draft past its date to read again is not « to take up »: the check
    # and its alert count published articles only, and so does the list.
    forgotten = await db_session.get(BlogPost, draft.id)
    assert forgotten is not None
    forgotten.review_after = datetime.date(2026, 12, 5)
    db_session.add(forgotten)
    await db_session.commit()

    # Every day the check runs; the alert goes out on Mondays only.
    quiet = await maintenance.check_posts(db_session, now=tuesday)
    assert quiet["flagged"] == 3 and quiet["alerted"] is False and sent == []
    # Monday 06:00 UTC is still Sunday evening at Tahiti: no alert yet.
    sunday = monday.replace(hour=6)
    assert (await maintenance.check_posts(db_session, now=sunday))["alerted"] is False
    assert sent == []
    report = await maintenance.check_posts(db_session, now=monday)
    assert report == {
        "status": "ok",
        "checked": 3,
        "flagged": 3,
        "hidden_products": 1,
        "review_due": 1,
        "stale_translations": 1,
        "alerted": True,
    }
    assert len(sent) == 1
    assert "3 published article(s) need attention" in sent[0]
    assert "1 cite products no longer shown" in sent[0]

    # The admin list shows the same flags and filters on them.
    user = await _get(db_session, editor)
    flagged = await blog_routes.admin_list_posts(
        _request(), db_session, user, page=Pagination(skip=0, limit=25), issues=True
    )
    rows = {r.id: r for r in flagged.data}
    assert set(rows) == {fine.id, citing.id, translated.id}
    assert rows[citing.id].hidden_products == 1
    assert rows[translated.id].stale_langs == ["en"]
    others = await blog_routes.admin_list_posts(
        _request(), db_session, user, page=Pagination(skip=0, limit=25), issues=False
    )
    assert [r.title for r in others.data] == ["Brouillon oublié"]


def test_the_alert_exists_in_both_languages() -> None:
    values = {"count": 2, "hidden": 1, "review": 1, "stale": 0, "url": "u"}
    english = operator_messages.operator_text("blog.maintenance", "en", **values)
    french = operator_messages.operator_text("blog.maintenance", "fr", **values)
    assert english != french and "{" not in english + french


def test_the_shop_date_follows_the_shop_time_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "SHOP_TIMEZONE", "Pacific/Tahiti")
    evening = datetime.datetime(2026, 12, 7, 6, 0, tzinfo=datetime.UTC)
    assert maintenance.shop_today(evening) == datetime.date(2026, 12, 6)
    post = BlogPost(slug="x", kind="guide", title="x")
    post.review_after = datetime.date(2026, 12, 7)
    # Due on Monday local time, not on Sunday evening.
    assert not maintenance.review_due(post, maintenance.shop_today(evening))
    assert maintenance.review_due(
        post, maintenance.shop_today(evening + datetime.timedelta(hours=12))
    )
