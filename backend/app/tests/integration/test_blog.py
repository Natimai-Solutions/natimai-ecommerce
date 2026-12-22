"""Integration tests (real DB): the blog « Conseils » (chantier blog, lot 1) —
what the storefront shows (draft, scheduled, published), the editorial roles
and their transitions (a writer never publishes nor touches a published
article, an editor does), the notifications, the media library and the
product search opened to these roles, the cited products, the sitemap, the
draft preview and the images an article uses."""

from __future__ import annotations

import datetime
import io
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import Response, UploadFile
from PIL import Image
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.requests import Request

from app.api import deps
from app.api.pagination import Pagination
from app.api.routes import blog as blog_routes
from app.api.routes import media as media_routes
from app.api.routes import packs as pack_routes
from app.api.routes.blog import BlogPostProductWrite, BlogPostWrite, BlogPublish
from app.core.config import settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.attachment.storage.factory import reset_file_storage_cache
from app.features.blog import service as blog_service
from app.features.blog.models import BlogPost, BlogPostKind
from app.features.content.models import ContentPage
from app.features.media.models import MediaAsset
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import PricingMode, Product
from app.features.system.modules import invalidate_cache, set_module
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    monkeypatch.setattr(settings, "FILE_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "FILE_STORAGE_LOCAL_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "MEDIA_PUBLIC_BASE_URL", "https://api.exemple.pf")
    reset_file_storage_cache()
    invalidate_cache()
    yield []
    reset_file_storage_cache()
    invalidate_cache()


@pytest.fixture(autouse=True)
def mails(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def capture(_session: Any, **kwargs: Any) -> uuid.UUID:
        sent.append(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(blog_service, "queue_email", capture)
    return sent


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "/",
            "headers": [],
            "query_string": b"",
        }
    )


async def _user(session: AsyncSession, key: str, **fields: Any) -> uuid.UUID:
    user = User(
        email=f"{key}+{uuid.uuid4().hex[:6]}@t.local",
        full_name=key.capitalize(),
        hashed_password="x",
        is_active=True,
        is_verified=True,
        totp_enabled=True,
        **fields,
    )
    session.add(user)
    user_id = user.id
    await session.commit()
    return user_id


async def _get(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    assert user is not None
    await session.refresh(user)
    return user


async def _cover(session: AsyncSession, kind: str = "blog") -> uuid.UUID:
    asset = MediaAsset(
        kind=kind,
        width=1600,
        height=900,
        size_bytes=1000,
        variants=[{"width": 1600, "height": 900, "key": "x/1600.webp", "bytes": 1}],
    )
    session.add(asset)
    asset_id = asset.id
    await session.commit()
    return asset_id


def _product(name: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "description": "article de test",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal("10000"),
        "supplier_name": "tahiti",
        "supplier_sku": f"sku-{uuid.uuid4().hex[:8]}",
        "supplier_quantity": Decimal("5"),
        "is_enriched": True,
    }
    return Product(name=name, **{**values, **fields})


async def _products(session: AsyncSession, count: int) -> list[uuid.UUID]:
    rows = [_product(f"Produit {n}") for n in range(count)]
    session.add_all(rows)
    ids = [p.id for p in rows]
    await session.commit()
    await refresh_sale_prices(session)
    return ids


def _body(**fields: Any) -> BlogPostWrite:
    values: dict[str, Any] = {
        "kind": "guide",
        "title": "Quel NAS pour 10 postes ?",
        "excerpt": "Capacité, disques, sauvegarde : le bon choix pour une PME.",
        "body_html": "<p>Texte</p><script>alert(1)</script>",
    }
    return BlogPostWrite(**{**values, **fields})


async def _create(
    session: AsyncSession, user_id: uuid.UUID, **fields: Any
) -> blog_routes.AdminBlogPost:
    return await blog_routes.admin_create_post(
        _body(**fields), _request(), session, await _get(session, user_id)
    )


async def _public(session: AsyncSession, slug: str) -> blog_routes.BlogPostPublic:
    return await blog_routes.get_post(slug, _request(), session)


async def _list(session: AsyncSession, **filters: Any) -> list[str]:
    page = await blog_routes.list_posts(
        _request(), session, Pagination(skip=0, limit=12), **filters
    )
    return [card.slug for card in page.data]


async def _publish(
    session: AsyncSession,
    post_id: uuid.UUID,
    user_id: uuid.UUID,
    at: datetime.datetime | None = None,
) -> blog_routes.AdminBlogPost:
    return await blog_routes.admin_publish_post(
        post_id,
        BlogPublish(published_at=at),
        _request(),
        session,
        await _get(session, user_id),
    )


async def test_the_module_is_off_by_default_and_gates_the_blog(
    db_session: AsyncSession,
) -> None:
    gate = deps.module_required("blog")
    with pytest.raises(AppError) as off:
        await gate(db_session)
    assert off.value.code == "module.disabled"
    await set_module(db_session, "blog", True)
    await db_session.commit()
    await gate(db_session)
    for router in (blog_routes.router, blog_routes.admin_router):
        names = {getattr(d.dependency, "__name__", "") for d in router.dependencies}
        assert "module_required_blog" in names


async def test_visibility_draft_scheduled_published(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    cover = await _cover(db_session)
    post = await _create(db_session, editor, cover_media_id=cover)
    assert post.state == "draft" and post.slug == "quel-nas-pour-10-postes"
    # Cleaned on save (nh3).
    assert "<script>" not in post.body_html and "<p>Texte</p>" in post.body_html

    with pytest.raises(AppError) as hidden:
        await _public(db_session, post.slug)
    assert hidden.value.code == "blog.post.not_found"
    assert await _list(db_session) == []

    tomorrow = utcnow() + datetime.timedelta(days=1)
    scheduled = await _publish(db_session, post.id, editor, tomorrow)
    assert scheduled.state == "scheduled"
    with pytest.raises(AppError):
        await _public(db_session, post.slug)
    listed = await blog_routes.admin_list_posts(
        _request(),
        db_session,
        await _get(db_session, editor),
        page=Pagination(skip=0, limit=25),
        state="scheduled",
    )
    assert [p.id for p in listed.data] == [post.id]
    assert await blog_routes.blog_sitemap(db_session) == []

    yesterday = utcnow() - datetime.timedelta(days=1)
    published = await _publish(db_session, post.id, editor, yesterday)
    assert published.state == "published"
    # A guide is read again a year after its publication.
    assert published.review_after == yesterday.date().replace(year=yesterday.year + 1)
    page = await _public(db_session, post.slug)
    assert page.title == "Quel NAS pour 10 postes ?" and page.lang == "fr"
    assert page.cover is not None and page.quote_cta is True
    assert await _list(db_session) == [post.slug]
    assert await _list(db_session, kind=BlogPostKind.ACTUALITE) == []
    sitemap = await blog_routes.blog_sitemap(db_session)
    assert [e.slug for e in sitemap] == [post.slug]

    unpublished = await blog_routes.admin_unpublish_post(
        post.id, _request(), db_session, await _get(db_session, editor)
    )
    assert unpublished.state == "draft"
    with pytest.raises(AppError):
        await _public(db_session, post.slug)


async def test_publication_needs_title_excerpt_and_cover(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    post = await _create(db_session, editor, excerpt="")
    with pytest.raises(AppError) as missing:
        await _publish(db_session, post.id, editor)
    assert missing.value.code == "blog.post.publish.missing_fields"
    assert missing.value.details["missing"] == ["excerpt", "cover_media_id"]


async def test_a_published_article_keeps_its_cover_and_excerpt(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    cover = await _cover(db_session)
    post = await _create(db_session, editor, cover_media_id=cover)
    # A draft may lack them…
    await blog_routes.admin_update_post(
        post.id, _body(excerpt=""), _request(), db_session,
        await _get(db_session, editor),
    )  # fmt: skip
    await blog_routes.admin_update_post(
        post.id, _body(cover_media_id=cover), _request(), db_session,
        await _get(db_session, editor),
    )  # fmt: skip
    await _publish(db_session, post.id, editor)
    # …a published article may not lose them.
    with pytest.raises(AppError) as refused:
        await blog_routes.admin_update_post(
            post.id, _body(excerpt=" "), _request(), db_session,
            await _get(db_session, editor),
        )  # fmt: skip
    assert refused.value.code == "blog.post.publish.missing_fields"
    assert refused.value.details["missing"] == ["excerpt", "cover_media_id"]
    # The message names no field: the interfaces show their own labels.
    assert "{" not in refused.value.message


async def test_unpublishing_then_saving_edits_lacking_a_cover(
    db_session: AsyncSession,
) -> None:
    """The back office takes the article offline first, then saves the edits
    on the draft: edits clearing the cover never keep it online."""
    editor = await _user(db_session, "editor", staff_role="editor")
    post = await _create(db_session, editor, cover_media_id=await _cover(db_session))
    await _publish(db_session, post.id, editor)
    offline = await blog_routes.admin_unpublish_post(
        post.id, _request(), db_session, await _get(db_session, editor)
    )
    assert offline.state == "draft"
    saved = await blog_routes.admin_update_post(
        post.id, _body(excerpt="", cover_media_id=None), _request(), db_session,
        await _get(db_session, editor),
    )  # fmt: skip
    assert saved.state == "draft" and saved.cover_media_id is None
    with pytest.raises(AppError):
        await _public(db_session, post.slug)


async def test_the_author_is_told_on_the_first_publication_only(
    db_session: AsyncSession, mails: list[dict[str, Any]]
) -> None:
    writer = await _user(db_session, "writer", staff_role="writer")
    editor = await _user(db_session, "editor", staff_role="editor")
    post = await _create(db_session, writer, cover_media_id=await _cover(db_session))
    await _publish(db_session, post.id, editor)
    assert [m["event_type"] for m in mails] == ["blog.published"]
    await blog_routes.admin_unpublish_post(
        post.id, _request(), db_session, await _get(db_session, editor)
    )
    await _publish(db_session, post.id, editor)
    assert [m["event_type"] for m in mails] == ["blog.published"]


async def test_a_scheduled_article_is_never_modified_before_its_date(
    db_session: AsyncSession,
) -> None:
    """Scheduled on day 1 for day 10: once visible, its last change (sitemap,
    ``dateModified``) is its publication, not the day it was scheduled."""
    editor = await _user(db_session, "editor", staff_role="editor")
    post = await _create(db_session, editor, cover_media_id=await _cover(db_session))
    await _publish(db_session, post.id, editor, utcnow() + datetime.timedelta(days=9))
    row = await db_session.get(BlogPost, post.id)
    assert row is not None
    # The date comes: move the clock instead of waiting nine days.
    shift = datetime.timedelta(days=10)
    assert row.published_at is not None and row.modify_at is not None
    row.published_at -= shift
    row.modify_at -= shift + datetime.timedelta(days=9)
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    page = await _public(db_session, post.slug)
    assert page.modify_at == page.published_at == row.published_at
    sitemap = await blog_routes.blog_sitemap(db_session)
    assert row.published_at is not None
    assert [e.modify_at for e in sitemap if e.slug == post.slug] == [
        row.published_at.isoformat()
    ]


async def test_writer_and_editor_transitions(
    db_session: AsyncSession, mails: list[dict[str, Any]]
) -> None:
    writer = await _user(db_session, "writer", staff_role="writer")
    other = await _user(db_session, "other", staff_role="writer")
    editor = await _user(db_session, "editor", staff_role="editor")
    cover = await _cover(db_session)
    post = await _create(db_session, writer, cover_media_id=cover)
    assert post.author_id == writer and post.can_edit and post.can_submit
    assert post.can_publish is False

    # Another writer neither edits nor submits it.
    with pytest.raises(AppError) as foreign:
        await blog_routes.admin_update_post(
            post.id, _body(title="Autre"), _request(), db_session,
            await _get(db_session, other),
        )  # fmt: skip
    assert foreign.value.code == "blog.post.transition.forbidden"
    with pytest.raises(AppError):
        await blog_routes.admin_submit_post(
            post.id, _request(), db_session, await _get(db_session, other)
        )

    # A writer never publishes: the route's dependency refuses the role.
    with pytest.raises(AppError) as no_publish:
        await deps.get_current_editor(await _get(db_session, writer))
    assert no_publish.value.status_code == 403
    await deps.get_current_editor(await _get(db_session, editor))

    submitted = await blog_routes.admin_submit_post(
        post.id, _request(), db_session, await _get(db_session, writer)
    )
    assert submitted.state == "in_review" and submitted.can_edit is False
    # The editors are told, by e-mail.
    editor_user = await _get(db_session, editor)
    assert [m["recipient"] for m in mails] == [editor_user.email]
    assert mails[0]["event_type"] == "blog.submitted"
    assert "Quel NAS" in mails[0]["subject"]

    # In review: the writer can no longer change it.
    with pytest.raises(AppError) as locked:
        await blog_routes.admin_update_post(
            post.id, _body(title="Changé"), _request(), db_session,
            await _get(db_session, writer),
        )  # fmt: skip
    assert locked.value.code == "blog.post.transition.forbidden"

    returned = await blog_routes.admin_return_post(
        post.id,
        blog_routes.BlogReturnToDraft(comment="Ajoutez un tableau comparatif."),
        _request(),
        db_session,
        await _get(db_session, editor),
    )
    assert returned.state == "draft"
    assert returned.review_comment == "Ajoutez un tableau comparatif."
    writer_user = await _get(db_session, writer)
    assert mails[-1]["recipient"] == writer_user.email
    assert mails[-1]["event_type"] == "blog.returned"
    assert "tableau comparatif" in mails[-1]["text"]

    # Returned to draft: the writer edits it again and submits it again.
    edited = await blog_routes.admin_update_post(
        post.id,
        _body(title="Quel NAS pour 10 postes en 2027 ?", cover_media_id=cover),
        _request(),
        db_session,
        await _get(db_session, writer),
    )
    assert (
        edited.title.endswith("2027 ?")
        and edited.slug == "quel-nas-pour-10-postes-en-2027"
    )
    await blog_routes.admin_submit_post(
        post.id, _request(), db_session, await _get(db_session, writer)
    )
    assert (await _get(db_session, writer)).staff_role == "writer"

    published = await _publish(db_session, post.id, editor)
    assert published.state == "published" and published.reviewed_by_id == editor
    assert mails[-1]["event_type"] == "blog.published"
    assert mails[-1]["recipient"] == writer_user.email

    # Published: the writer neither edits, deletes nor submits it…
    with pytest.raises(AppError) as published_lock:
        await blog_routes.admin_update_post(
            post.id, _body(title="Retouche"), _request(), db_session,
            await _get(db_session, writer),
        )  # fmt: skip
    assert published_lock.value.status_code == 403
    with pytest.raises(AppError):
        await blog_routes.admin_delete_post(
            post.id, db_session, await _get(db_session, writer)
        )
    # …the editor does.
    fixed = await blog_routes.admin_update_post(
        post.id,
        _body(title="Quel NAS pour 10 postes ?", cover_media_id=cover),
        _request(),
        db_session,
        await _get(db_session, editor),
    )
    assert fixed.state == "published"
    await blog_routes.admin_delete_post(
        post.id, db_session, await _get(db_session, editor)
    )
    with pytest.raises(AppError) as gone:
        await blog_routes.admin_get_post(
            post.id, _request(), db_session, await _get(db_session, editor)
        )
    assert gone.value.code == "blog.post.not_found"


async def test_roles_reach_the_blog_but_not_the_orders(
    db_session: AsyncSession,
) -> None:
    ids = [
        await _user(db_session, "w", staff_role="writer"),
        await _user(db_session, "e", staff_role="editor"),
        await _user(db_session, "s", staff_role="sales"),
        await _user(db_session, "a", is_superuser=True),
    ]
    writer, editor, seller, admin = [await _get(db_session, i) for i in ids]
    for user in (writer, editor, admin):
        await deps.get_current_editorial_staff(user)
    with pytest.raises(AppError):
        await deps.get_current_editorial_staff(seller)
    for user in (writer, editor):
        with pytest.raises(AppError):
            await deps.get_current_order_reader(user)
        with pytest.raises(AppError):
            await deps.get_current_active_superuser(user)
    await deps.get_current_order_reader(seller)


async def test_media_library_for_the_editorial_roles(db_session: AsyncSession) -> None:
    writer_id = await _user(db_session, "writer", staff_role="writer")
    admin_id = await _user(db_session, "admin", is_superuser=True)
    product_image = await _cover(db_session, kind="product")
    page_image = await _cover(db_session, kind="page")

    buffer = io.BytesIO()
    Image.new("RGB", (800, 400), (30, 60, 90)).save(buffer, format="JPEG")
    buffer.seek(0)
    uploaded = await media_routes.upload_media(
        _request(),
        db_session,
        await _get(db_session, writer_id),
        file=UploadFile(file=buffer, filename="nas.jpg"),
        kind="blog",
        alt="NAS",
    )
    assert uploaded.kind == "blog"
    with pytest.raises(AppError) as other_kind:
        await media_routes.upload_media(
            _request(),
            db_session,
            await _get(db_session, writer_id),
            file=UploadFile(file=io.BytesIO(b"x"), filename="x.jpg"),
            kind="product",
        )
    assert other_kind.value.code == "media.kind.forbidden"

    seen = await media_routes.list_media(
        _request(),
        db_session,
        await _get(db_session, writer_id),
        Pagination(skip=0, limit=60),
    )
    assert {m.id for m in seen.data} == {uploaded.id, page_image}
    assert (
        await media_routes.list_media(
            _request(),
            db_session,
            await _get(db_session, writer_id),
            Pagination(skip=0, limit=60),
            kind="product",
        )
    ).data == []
    with pytest.raises(AppError):
        await media_routes.get_media(
            product_image, _request(), db_session, await _get(db_session, writer_id)
        )
    page = await media_routes.get_media(
        page_image, _request(), db_session, await _get(db_session, writer_id)
    )
    assert page.id == page_image
    # The administrator sees everything; deleting stays with them.
    everything = await media_routes.list_media(
        _request(),
        db_session,
        await _get(db_session, admin_id),
        Pagination(skip=0, limit=60),
    )
    assert product_image in {m.id for m in everything.data}
    with pytest.raises(AppError):
        await deps.get_current_active_superuser(await _get(db_session, writer_id))


async def test_cited_products_and_configurations(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    writer = await _user(db_session, "writer", staff_role="writer")
    ids = await _products(db_session, 13)
    pack = Pack(name="NAS PME", slug="nas-pme", is_published=True)
    hidden_pack = Pack(name="Brouillon", slug="brouillon", is_published=False)
    db_session.add_all([pack, hidden_pack])
    pack_id, hidden_pack_id = pack.id, hidden_pack.id
    db_session.add(PackItem(pack_id=pack_id, product_id=ids[2], quantity=1))
    await db_session.commit()

    with pytest.raises(AppError) as too_many:
        await _create(
            db_session,
            writer,
            products=[BlogPostProductWrite(product_id=i) for i in ids],
        )
    assert too_many.value.code == "blog.post.too_many_products"
    assert too_many.value.details["max"] == 12
    with pytest.raises(AppError) as unknown:
        await _create(
            db_session,
            writer,
            products=[BlogPostProductWrite(product_id=uuid.uuid4())],
        )
    assert unknown.value.code == "blog.post.product.not_found"
    with pytest.raises(AppError) as unknown_pack:
        await _create(db_session, writer, pack_ids=[uuid.uuid4()])
    assert unknown_pack.value.code == "blog.post.pack.not_found"

    # The writer searches the products and configurations to cite.
    writer_user = await _get(db_session, writer)
    found = await pack_routes.admin_pack_products(
        db_session, writer_user, search="Produit 1"
    )
    assert found
    listed_packs = await pack_routes.admin_list_packs(
        _request(), db_session, await _get(db_session, writer)
    )
    assert {p.id for p in listed_packs} == {pack_id, hidden_pack_id}

    cover = await _cover(db_session)
    post = await _create(
        db_session,
        writer,
        cover_media_id=cover,
        brand_id=None,
        products=[
            BlogPostProductWrite(
                product_id=ids[1],
                label="Pour 10 postes",
                translations={"en": {"label": "For 10 users"}},
            ),
            BlogPostProductWrite(product_id=ids[0]),
        ],
        pack_ids=[hidden_pack_id, pack_id],
    )
    assert [p.product_id for p in post.products] == [ids[1], ids[0]]
    assert all(p.visible for p in post.products)
    assert [p.pack_id for p in post.packs] == [hidden_pack_id, pack_id]

    # A product the storefront no longer shows is flagged in the admin.
    hidden = await db_session.get(Product, ids[0])
    assert hidden is not None
    hidden.is_active = False
    db_session.add(hidden)
    await db_session.commit()
    detail = await blog_routes.admin_get_post(
        post.id, _request(), db_session, await _get(db_session, editor)
    )
    assert detail.hidden_products == 1

    await _publish(db_session, post.id, editor)
    page = await _public(db_session, post.slug)
    assert [(p.product_id, p.label) for p in page.products] == [
        (ids[1], "Pour 10 postes"),
        (ids[0], None),
    ]
    # Only the published configuration, by id.
    assert page.pack_ids == [pack_id]
    assert await _list(db_session, product_id=ids[1]) == [post.slug]
    assert await _list(db_session, product_id=ids[5]) == []
    cards = await pack_routes.list_packs(
        _request(), Response(), db_session, None, ids=[pack_id]
    )
    assert [c.id for c in cards] == [pack_id]


async def test_english_is_optional_and_related_articles(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    cover = await _cover(db_session)
    first = await _create(
        db_session,
        editor,
        cover_media_id=cover,
        translations={
            "en": {
                "title": "Which NAS for 10 users?",
                "excerpt": "Capacity, disks, backup.",
                "body_html": "<p>Text</p><iframe src='x'></iframe>",
            }
        },
    )
    assert first.translation_status["en"] == "ok"
    assert "<iframe" not in first.translations["en"]["body_html"]
    second = await _create(
        db_session,
        editor,
        kind="comparatif",
        title="Switch géré ou non géré",
        cover_media_id=cover,
    )
    for post in (first, second):
        await _publish(db_session, post.id, editor)

    monkeypatch.setattr(blog_routes, "request_locale", lambda: "en")
    english = await _public(db_session, first.slug)
    assert english.lang == "en" and english.title == "Which NAS for 10 users?"
    assert english.excerpt == "Capacity, disks, backup."
    assert english.seo_title is None
    french_only = await _public(db_session, second.slug)
    assert french_only.lang == "fr" and french_only.title == "Switch géré ou non géré"
    assert [r.slug for r in english.related] == [second.slug]

    missing = await blog_routes.admin_list_posts(
        _request(),
        db_session,
        await _get(db_session, editor),
        page=Pagination(skip=0, limit=25),
        lang_status="missing",
    )
    assert [p.id for p in missing.data] == [second.id]

    # A translation without its excerpt is not served: the card and the
    # meta description never mix in the default language's excerpt.
    await blog_routes.admin_update_post(
        first.id,
        _body(
            cover_media_id=cover,
            translations={
                "en": {"title": "Which NAS for 10 users?", "body_html": "<p>T</p>"}
            },
        ),
        _request(),
        db_session,
        await _get(db_session, editor),
    )
    partial = await _public(db_session, first.slug)
    assert partial.lang == "fr" and partial.title == "Quel NAS pour 10 postes ?"
    assert partial.excerpt.startswith("Capacité")


async def test_slug_rules(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    await _create(db_session, editor)
    with pytest.raises(AppError) as taken:
        await _create(db_session, editor)
    assert taken.value.code == "blog.post.slug.taken"
    for slug in ("sitemap", "Pas Bon"):
        with pytest.raises(AppError) as invalid:
            await _create(db_session, editor, slug=slug)
        assert invalid.value.code == "blog.post.slug.invalid"


async def test_draft_preview_token(
    db_session: AsyncSession,
) -> None:
    writer = await _user(db_session, "writer", staff_role="writer")
    other = await _create(db_session, writer, title="Autre brouillon")
    post = await _create(db_session, writer)
    link = await blog_routes.admin_preview_token(
        post.id, db_session, await _get(db_session, writer)
    )
    assert link.path == f"/conseils/{post.slug}"
    response = Response()
    seen = await blog_routes.preview_post(
        post.slug, _request(), response, db_session, x_blog_preview=link.token
    )
    assert seen.preview_state == "draft" and seen.title == post.title
    assert response.headers["X-Robots-Tag"] == "noindex"

    # The token opens this article only, and no access token opens it.
    for slug, token in (
        (other.slug, link.token),
        (post.slug, None),
        (post.slug, "garbage"),
    ):
        with pytest.raises(AppError) as refused:
            await blog_routes.preview_post(
                slug, _request(), Response(), db_session, x_blog_preview=token
            )
        assert refused.value.code == "blog.preview_invalid"

    # Rights changed (new security stamp): the link dies.
    user = await _get(db_session, writer)
    user.security_stamp = "changed"
    db_session.add(user)
    await db_session.commit()
    with pytest.raises(AppError):
        await blog_routes.preview_post(
            post.slug, _request(), Response(), db_session, x_blog_preview=link.token
        )


async def test_media_usage_counts_articles_and_page_translations(
    db_session: AsyncSession,
) -> None:
    editor = await _user(db_session, "editor", staff_role="editor")
    cover = await _cover(db_session)
    in_body = await _cover(db_session)
    in_english = await _cover(db_session)
    in_page_translation = await _cover(db_session, kind="page")
    unused = await _cover(db_session)
    await _create(
        db_session,
        editor,
        cover_media_id=cover,
        body_html=f'<p><img src="https://api.exemple.pf/api/v1/media/{in_body}/960.webp" alt=""></p>',
        translations={
            "en": {
                "title": "NAS",
                "body_html": f'<img src="/api/v1/media/{in_english}/480.webp" alt="">',
            }
        },
    )
    db_session.add(
        ContentPage(
            slug="a-propos",
            title="À propos",
            body_html="<p>Texte</p>",
            translations={
                "en": {
                    "title": "About",
                    "body_html": f'<img src="/api/v1/media/{in_page_translation}/480.webp">',
                }
            },
        )
    )
    await db_session.commit()
    for asset_id in (cover, in_body, in_english):
        assert await media_routes.media_usages(db_session, asset_id) == [
            "Article: Quel NAS pour 10 postes ?"
        ]
    assert await media_routes.media_usages(db_session, in_page_translation) == [
        "Page: a-propos"
    ]
    assert await media_routes.media_usages(db_session, unused) == []
    admin = await _get(db_session, await _user(db_session, "admin", is_superuser=True))
    with pytest.raises(AppError) as in_use:
        await media_routes.delete_media(cover, db_session, admin)
    assert in_use.value.code == "media.in_use"
