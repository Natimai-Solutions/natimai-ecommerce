"""The blog « Conseils » (chantier blog, lot 1): the storefront lists and
article pages, the draft preview, and the admin « Conseils » screen with its
editorial review (« Rédacteur » and « Responsable éditorial » roles).

Everything here needs the ``blog`` module (off by default). The article
cites products and configurations by **identifier**: their prices depend on
the customer, the storefront loads them through ``/product/by-ids`` and
``/packs``. Who may do what to an article: ``features/blog/service.py``.
"""

from __future__ import annotations

import datetime
import hmac
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, Field
from sqlalchemy import case, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col, func, select

from app.api.deps import (
    CurrentEditor,
    CurrentEditorialStaff,
    SessionDep,
    module_required,
)
from app.api.routes.brand_pages import BrandLogo, _media_image
from app.api.routes.media import request_origin
from app.core.config import settings
from app.core.content_i18n import (
    BLOG_POST_FIELDS,
    BLOG_POST_PRODUCT_FIELDS,
    InvalidTranslations,
    clean_translations,
    translated_values,
)
from app.core.datetimes import as_utc, utcnow
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
from app.core.i18n import request_locale
from app.core.security import create_preview_token, decode_token
from app.features.blog import maintenance as blog_maintenance
from app.features.blog import service as blog_service
from app.features.blog.models import (
    MAX_PACKS,
    MAX_PRODUCTS,
    SLUG_MAX_LENGTH,
    BlogPost,
    BlogPostKind,
    BlogPostPack,
    BlogPostProduct,
    BlogPostStatus,
    BlogPostViewDaily,
)
from app.features.cart.models.quote_request import QuoteContext, QuoteRequest
from app.features.content.crud import is_valid_slug
from app.features.media.models import MediaAsset
from app.features.media.service import public_base_url
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.pack import Pack
from app.features.product.models.product import Product
from app.features.product.services.brands import brand_key
from app.features.product.services.category_guard import ensure_not_mirror
from app.features.product.services.packs import component_shown_condition
from app.features.user.models.user import User
from app.features.user.staff import EDITORIAL_ROLES, has_role

router = APIRouter(
    prefix="/blog",
    tags=["blog"],
    dependencies=[Depends(module_required("blog"))],
)
admin_router = APIRouter(
    prefix="/admin/blog",
    tags=["admin-blog"],
    dependencies=[Depends(module_required("blog"))],
)

#: Words the storefront uses under ``/conseils/`` for other pages.
RESERVED_SLUGS = frozenset({"sitemap", "rss", "rss-xml", "rubrique", "preview"})
#: Articles proposed under an article.
RELATED_COUNT = 3
#: The admin list's « views » column: the last 30 days.
VIEWS_WINDOW_DAYS = 30

PostState = Literal["draft", "in_review", "scheduled", "published"]


# ---------------------------------------------------------------- schemas


class BlogBrandRef(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class BlogCategoryRef(BaseModel):
    id: uuid.UUID
    name: str


class BlogPostProductRef(BaseModel):
    """A product the article cites: its id (the storefront loads the card at
    the visitor's price) and the label written for it."""

    product_id: uuid.UUID
    label: str | None = None


class BlogPostCard(BaseModel):
    """An article in a list."""

    slug: str
    kind: BlogPostKind
    title: str
    excerpt: str
    cover: BrandLogo | None = None
    published_at: datetime.datetime | None = None
    #: Language of the texts served (the shop's default when the article is
    #: not translated: the storefront says « French only »).
    lang: str


class BlogPostList(BaseModel):
    items: list[BlogPostCard]
    total: int
    page: int
    size: int


class BlogPostPublic(BaseModel):
    """An article page."""

    id: uuid.UUID
    slug: str
    kind: BlogPostKind
    title: str
    excerpt: str
    body_html: str
    seo_title: str | None = None
    seo_description: str | None = None
    cover: BrandLogo | None = None
    published_at: datetime.datetime | None = None
    modify_at: datetime.datetime | None = None
    quote_cta: bool = True
    brand: BlogBrandRef | None = None
    category: BlogCategoryRef | None = None
    products: list[BlogPostProductRef] = []
    #: The published configurations it cites, in order.
    pack_ids: list[uuid.UUID] = []
    related: list[BlogPostCard] = []
    lang: str
    #: Preview only: the article is not visible yet.
    preview_state: PostState | None = None


class BlogSitemapEntry(BaseModel):
    slug: str
    modify_at: str | None = None


class AdminBlogProduct(BaseModel):
    product_id: uuid.UUID
    product_name: str
    supplier_sku: str | None = None
    #: The storefront shows it (a hidden product is left out of the article).
    visible: bool
    label: str | None = None
    translations: dict[str, dict[str, Any]] = {}


class AdminBlogPack(BaseModel):
    pack_id: uuid.UUID
    name: str
    is_published: bool


class AdminBlogPostRow(BaseModel):
    id: uuid.UUID
    slug: str
    kind: BlogPostKind
    title: str
    status: BlogPostStatus
    state: PostState
    published_at: datetime.datetime | None = None
    author_id: uuid.UUID | None = None
    author_name: str | None = None
    cover: BrandLogo | None = None
    translation_status: dict[str, str] = {}
    review_after: datetime.date | None = None
    #: ``review_after`` reached: the article should be read again.
    needs_review: bool = False
    #: Cited products the storefront no longer shows.
    hidden_products: int = 0
    #: Quote requests sent from the article (blog lot 2).
    quote_requests: int = 0
    #: Translations out of date (the source changed since; blog lot 3).
    stale_langs: list[str] = []
    #: Pages viewed in the browser, last 30 days and in all (blog lot 3).
    views_30d: int = 0
    views_total: int = 0
    modify_at: datetime.datetime | None = None
    #: What the signed-in user may do (the server checks it again).
    can_edit: bool = False


class AdminBlogPost(AdminBlogPostRow):
    excerpt: str
    body_html: str
    seo_title: str | None = None
    seo_description: str | None = None
    cover_media_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    brand_name: str | None = None
    category_id: uuid.UUID | None = None
    category_name: str | None = None
    quote_cta: bool = True
    review_comment: str | None = None
    reviewed_by_id: uuid.UUID | None = None
    reviewed_by_name: str | None = None
    translations: dict[str, dict[str, Any]] = {}
    products: list[AdminBlogProduct] = []
    packs: list[AdminBlogPack] = []
    can_submit: bool = False
    can_publish: bool = False


class AdminBlogPostList(BaseModel):
    items: list[AdminBlogPostRow]
    total: int
    page: int
    size: int


class AdminBlogAuthor(BaseModel):
    id: uuid.UUID
    name: str


class BlogPostProductWrite(BaseModel):
    product_id: uuid.UUID
    label: str | None = Field(default=None, max_length=80)
    translations: dict[str, dict[str, Any]] = {}


class BlogPostWrite(BaseModel):
    """What the « Conseils » form sends. The state and the publication date
    change through the transitions, never here."""

    #: Empty: made from the title.
    slug: str | None = Field(default=None, max_length=SLUG_MAX_LENGTH)
    kind: BlogPostKind
    title: str = Field(min_length=1, max_length=200)
    excerpt: str = Field(default="", max_length=300)
    body_html: str = ""
    seo_title: str | None = Field(default=None, max_length=70)
    seo_description: str | None = Field(default=None, max_length=160)
    cover_media_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    quote_cta: bool = True
    review_after: datetime.date | None = None
    translations: dict[str, dict[str, Any]] = {}
    #: Checked against :data:`MAX_PRODUCTS` with its own error code.
    products: list[BlogPostProductWrite] = Field(default_factory=list, max_length=50)
    pack_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PACKS)


class BlogPublish(BaseModel):
    #: Empty: now (or the date of a first publication, kept on a
    #: re-publication). A future date schedules the article.
    published_at: datetime.datetime | None = None


class BlogReturnToDraft(BaseModel):
    comment: str = Field(min_length=1, max_length=1000)


class BlogPreviewLink(BaseModel):
    """A 15-minute token for the storefront preview (``X-Blog-Preview``),
    passed in the address fragment."""

    token: str
    expires_at: datetime.datetime
    storefront_url: str
    path: str


# ---------------------------------------------------------------- helpers


def _not_found(**details: str) -> AppError:
    return AppError(
        code="blog.post.not_found",
        status_code=404,
        message="Article not found.",
        details=details,
    )


def _forbidden(action: str, status_code: int = 403) -> AppError:
    return AppError(
        code="blog.post.transition.forbidden",
        status_code=status_code,
        message="You cannot do this on this article.",
        details={"action": action},
    )


def _missing_fields(missing: list[str]) -> AppError:
    """A published article needs a title, an excerpt and a cover. The
    message names no field: ``details.missing`` holds their identifiers, the
    interfaces show their own labels."""
    return AppError(
        code="blog.post.publish.missing_fields",
        status_code=422,
        message="A published article needs a title, an excerpt and a cover.",
        details={"missing": missing},
    )


def _last_change(post: BlogPost) -> datetime.datetime | None:
    """When the public article last changed: never before its publication
    (a scheduled article is often edited before its date)."""
    if post.modify_at is None or post.published_at is None:
        return post.modify_at or post.published_at
    return max(post.modify_at, post.published_at)


def _served(post: BlogPost, lang: str) -> tuple[dict[str, str], str]:
    """The translated texts of ``lang`` and the language served (the rule
    lives in ``blog_service.served_texts``)."""
    return blog_service.served_texts(post, lang)


async def _card(post: BlogPost, base_url: str, session: SessionDep) -> BlogPostCard:
    texts, lang = _served(post, request_locale())
    return BlogPostCard(
        slug=post.slug,
        kind=BlogPostKind(post.kind),
        title=texts.get("title") or post.title,
        excerpt=texts.get("excerpt") or post.excerpt,
        cover=await _media_image(session, post.cover_media_id, base_url),
        published_at=post.published_at,
        lang=lang,
    )


async def _with_variants(session: SessionDep, product_id: uuid.UUID) -> list[uuid.UUID]:
    variants = (
        await session.exec(
            select(Product.id).where(col(Product.parent_product_id) == product_id)
        )
    ).all()
    return [product_id, *variants]


async def _public_view(
    session: SessionDep,
    post: BlogPost,
    base_url: str,
    *,
    preview: bool = False,
) -> BlogPostPublic:
    texts, lang = _served(post, request_locale())
    translated = bool(texts)
    brand = await session.get(Brand, post.brand_id) if post.brand_id else None
    brand_ref = (
        BlogBrandRef(id=brand.id, name=brand.name, slug=brand.slug)
        if brand is not None and brand.is_validated and brand.is_active and brand.slug
        else None
    )
    category = (
        await session.get(Category, post.category_id) if post.category_id else None
    )
    category_ref = None
    if category is not None and category.is_active:
        names = translated_values(
            category.translations, ("display_name",), request_locale()
        )
        category_ref = BlogCategoryRef(
            id=category.id,
            name=names.get("display_name") or category.display_name or category.name,
        )
    items = (
        await session.exec(
            select(BlogPostProduct)
            .where(col(BlogPostProduct.post_id) == post.id)
            .order_by(col(BlogPostProduct.position))
        )
    ).all()
    products = []
    for item in items:
        label = item.label
        if translated:
            label = (
                translated_values(
                    item.translations, BLOG_POST_PRODUCT_FIELDS, lang
                ).get("label")
                or label
            )
        products.append(BlogPostProductRef(product_id=item.product_id, label=label))
    pack_ids = list(
        (
            await session.exec(
                select(BlogPostPack.pack_id)
                .join(Pack, col(Pack.id) == col(BlogPostPack.pack_id))
                .where(
                    col(BlogPostPack.post_id) == post.id,
                    col(Pack.is_published).is_(True),
                )
                .order_by(col(BlogPostPack.position))
            )
        ).all()
    )
    return BlogPostPublic(
        id=post.id,
        slug=post.slug,
        kind=BlogPostKind(post.kind),
        title=texts.get("title") or post.title,
        excerpt=texts.get("excerpt") or post.excerpt,
        body_html=texts.get("body_html") or post.body_html,
        # A translated article never shows the default language's SEO texts:
        # the storefront falls back on its own title and excerpt.
        seo_title=texts.get("seo_title") if translated else post.seo_title,
        seo_description=(
            texts.get("seo_description") if translated else post.seo_description
        ),
        cover=await _media_image(session, post.cover_media_id, base_url),
        published_at=post.published_at,
        modify_at=_last_change(post),
        quote_cta=post.quote_cta,
        brand=brand_ref,
        category=category_ref,
        products=products,
        pack_ids=pack_ids,
        related=await _related(session, post, base_url),
        lang=lang,
        preview_state=blog_service.state_of(post) if preview else None,  # type: ignore[arg-type]
    )


async def _related(
    session: SessionDep, post: BlogPost, base_url: str
) -> list[BlogPostCard]:
    """Three visible articles: same brand first, then same category, then
    same section, the latest first."""
    order: list[Any] = []
    if post.brand_id is not None:
        order.append(case((col(BlogPost.brand_id) == post.brand_id, 0), else_=1))
    if post.category_id is not None:
        order.append(case((col(BlogPost.category_id) == post.category_id, 0), else_=1))
    order.append(case((col(BlogPost.kind) == post.kind, 0), else_=1))
    order.append(col(BlogPost.published_at).desc())
    rows = (
        await session.exec(
            select(BlogPost)
            .where(blog_service.visible_condition(), col(BlogPost.id) != post.id)
            .order_by(*order)
            .limit(RELATED_COUNT)
        )
    ).all()
    return [await _card(p, base_url, session) for p in rows]


# ------------------------------------------------------------- storefront


@router.get("/posts", response_model=BlogPostList, summary="Articles")
async def list_posts(
    request: Request,
    session: SessionDep,
    kind: BlogPostKind | None = None,
    brand_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    size: Annotated[int, Query(ge=1, le=48)] = 12,
) -> BlogPostList:
    """The visible articles, the latest first — of a section, of a brand, or
    citing a product (or one of its variants)."""
    conditions: list[Any] = [blog_service.visible_condition()]
    if kind is not None:
        conditions.append(col(BlogPost.kind) == kind.value)
    if brand_id is not None:
        conditions.append(col(BlogPost.brand_id) == brand_id)
    if product_id is not None:
        conditions.append(
            col(BlogPost.id).in_(
                select(col(BlogPostProduct.post_id)).where(
                    col(BlogPostProduct.product_id).in_(
                        await _with_variants(session, product_id)
                    )
                )
            )
        )
    total = (
        await session.exec(
            select(func.count()).select_from(BlogPost).where(*conditions)
        )
    ).one()
    rows = (
        await session.exec(
            select(BlogPost)
            .where(*conditions)
            .order_by(col(BlogPost.published_at).desc(), col(BlogPost.slug))
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    base_url = public_base_url(request_origin(request))
    return BlogPostList(
        items=[await _card(p, base_url, session) for p in rows],
        total=int(total),
        page=page,
        size=size,
    )


# Declared before ``/posts/{slug}`` and outside it: « sitemap » is never read
# as an article (the slug is reserved too).
@router.get("/sitemap", response_model=list[BlogSitemapEntry], summary="Article pages")
async def blog_sitemap(session: SessionDep) -> list[BlogSitemapEntry]:
    """The visible articles (the storefront's sitemap.xml lists them)."""
    rows = (
        await session.exec(
            select(BlogPost)
            .where(blog_service.visible_condition())
            .order_by(col(BlogPost.slug))
        )
    ).all()
    out: list[BlogSitemapEntry] = []
    for post in rows:
        moment = _last_change(post)
        out.append(
            BlogSitemapEntry(
                slug=post.slug, modify_at=moment.isoformat() if moment else None
            )
        )
    return out


@router.post("/posts/{post_id}/view", status_code=204, summary="Count a view")
async def track_post_view(post_id: uuid.UUID, session: SessionDep) -> Response:
    """Count one view of an article page (anonymous, fire-and-forget).

    Called by the browser only, like the product pages' counter: the server
    render (bots included) counts nothing. A draft, a scheduled or unknown
    article answers the same 204 and is not counted.
    """
    visible = (
        await session.exec(
            select(BlogPost.id).where(
                col(BlogPost.id) == post_id, blog_service.visible_condition()
            )
        )
    ).first()
    if visible is not None:
        statement = pg_insert(BlogPostViewDaily).values(
            id=uuid.uuid4(), post_id=post_id, day=utcnow().date(), views=1
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=["post_id", "day"],
                set_={"views": BlogPostViewDaily.views + 1},
            )
        )
        await session.commit()
    return Response(status_code=204)


async def latest_cards(
    session: SessionDep,
    base_url: str,
    *,
    kind: str | None,
    limit: int,
    max_age_days: int,
    now: datetime.datetime | None = None,
) -> list[BlogPostCard]:
    """The homepage's « Derniers conseils » (blog lot 3): the latest visible
    articles (of a section), **none** when the latest is older than
    ``max_age_days`` — an abandoned blog is not shown on the homepage."""
    now = now or utcnow()
    conditions: list[Any] = [blog_service.visible_condition(now)]
    if kind:
        conditions.append(col(BlogPost.kind) == kind)
    rows = (
        await session.exec(
            select(BlogPost)
            .where(*conditions)
            .order_by(col(BlogPost.published_at).desc(), col(BlogPost.slug))
            .limit(limit)
        )
    ).all()
    newest = rows[0].published_at if rows else None
    if newest is None or as_utc(newest) < now - datetime.timedelta(days=max_age_days):
        return []
    return [await _card(p, base_url, session) for p in rows]


@router.get("/posts/{slug}", response_model=BlogPostPublic, summary="Article")
async def get_post(slug: str, request: Request, session: SessionDep) -> BlogPostPublic:
    """A visible article, in the visitor's language when translated."""
    post = (
        await session.exec(
            select(BlogPost).where(
                col(BlogPost.slug) == slug.lower(), blog_service.visible_condition()
            )
        )
    ).first()
    if post is None:
        raise _not_found(slug=slug)
    return await _public_view(session, post, public_base_url(request_origin(request)))


def _preview_refused() -> AppError:
    return AppError(
        code="blog.preview_invalid",
        status_code=401,
        message="This preview link has expired: open the preview again from the admin.",
    )


async def _preview_user(session: SessionDep, token: str | None) -> tuple[User, str]:
    """The back-office user a blog preview token was issued to — still active,
    still on the blog, same security stamp — and the article it opens."""
    if not token:
        raise _preview_refused()
    try:
        payload = decode_token(token)
    except InvalidTokenError:
        raise _preview_refused()
    if payload.get("type") != "blog_preview" or not payload.get("tgt"):
        raise _preview_refused()
    try:
        user = await session.get(User, uuid.UUID(str(payload.get("sub"))))
    except ValueError:
        raise _preview_refused()
    stamp = str(payload.get("stp") or "")
    if (
        user is None
        or not user.is_active
        or not has_role(user, *EDITORIAL_ROLES)
        or not stamp
        or not hmac.compare_digest(stamp, user.security_stamp or "")
    ):
        raise _preview_refused()
    return user, str(payload["tgt"])


@router.get("/preview/{slug}", response_model=BlogPostPublic, summary="Article preview")
async def preview_post(
    slug: str,
    request: Request,
    response: Response,
    session: SessionDep,
    x_blog_preview: Annotated[str | None, Header()] = None,
) -> BlogPostPublic:
    """An article as it will look, whatever its state — only with the token
    of that article (header ``X-Blog-Preview``); never cached nor indexed."""
    _user, target = await _preview_user(session, x_blog_preview)
    post = (
        await session.exec(select(BlogPost).where(col(BlogPost.slug) == slug.lower()))
    ).first()
    if post is None or str(post.id) != target:
        raise _preview_refused()
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return await _public_view(
        session, post, public_base_url(request_origin(request)), preview=True
    )


# ------------------------------------------------------------------ admin


async def _names(session: SessionDep, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return {
        u.id: str(u.full_name or u.email)
        for u in (await session.exec(select(User).where(col(User.id).in_(ids)))).all()
    }


def _translation_status(post: BlogPost) -> dict[str, str]:
    return blog_maintenance.post_translation_status(post)


async def _view_counts(
    session: SessionDep, post_ids: list[uuid.UUID], today: datetime.date
) -> dict[uuid.UUID, tuple[int, int]]:
    """For each article, its views over the last 30 days and in all."""
    if not post_ids:
        return {}
    since = today - datetime.timedelta(days=VIEWS_WINDOW_DAYS - 1)
    recent = func.coalesce(
        func.sum(
            case((col(BlogPostViewDaily.day) >= since, col(BlogPostViewDaily.views)))
        ),
        0,
    )
    rows = (
        await session.exec(
            select(
                col(BlogPostViewDaily.post_id),
                recent,
                func.coalesce(func.sum(col(BlogPostViewDaily.views)), 0),
            )
            .where(col(BlogPostViewDaily.post_id).in_(post_ids))
            .group_by(col(BlogPostViewDaily.post_id))
        )
    ).all()
    return {post_id: (int(last), int(total)) for post_id, last, total in rows}


def _row_fields(
    post: BlogPost,
    user: User,
    names: dict[uuid.UUID, str],
    cover: BrandLogo | None,
    hidden: int,
    today: datetime.date,
    quotes: int = 0,
    views: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    status = _translation_status(post)
    return {
        "id": post.id,
        "slug": post.slug,
        "kind": BlogPostKind(post.kind),
        "title": post.title,
        "status": BlogPostStatus(post.status),
        "state": blog_service.state_of(post),
        "published_at": post.published_at,
        "author_id": post.author_id,
        "author_name": names.get(post.author_id) if post.author_id else None,
        "cover": cover,
        "translation_status": status,
        "review_after": post.review_after,
        "needs_review": blog_maintenance.review_due(post, today),
        "hidden_products": hidden,
        "quote_requests": quotes,
        "stale_langs": sorted(k for k, v in status.items() if v == "stale"),
        "views_30d": views[0],
        "views_total": views[1],
        "modify_at": post.modify_at or post.created_at,
        "can_edit": blog_service.can_edit(user, post),
    }


async def _quote_counts(
    session: SessionDep, post_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Quote requests sent from each article (``context_type == article``)."""
    if not post_ids:
        return {}
    rows = (
        await session.exec(
            select(col(QuoteRequest.context_id), func.count())
            .where(
                col(QuoteRequest.context_type) == QuoteContext.ARTICLE.value,
                col(QuoteRequest.context_id).in_(post_ids),
            )
            .group_by(col(QuoteRequest.context_id))
        )
    ).all()
    return {post_id: int(count) for post_id, count in rows if post_id is not None}


async def _admin_view(
    session: SessionDep, post: BlogPost, user: User, base_url: str
) -> AdminBlogPost:
    items = (
        await session.exec(
            select(BlogPostProduct)
            .where(col(BlogPostProduct.post_id) == post.id)
            .order_by(col(BlogPostProduct.position))
        )
    ).all()
    ids = [i.product_id for i in items]
    products: dict[uuid.UUID, Product] = {}
    visible: set[uuid.UUID] = set()
    if ids:
        products = {
            p.id: p
            for p in (
                await session.exec(select(Product).where(col(Product.id).in_(ids)))
            ).all()
        }
        visible = set(
            (
                await session.exec(
                    select(Product.id).where(
                        col(Product.id).in_(ids), component_shown_condition()
                    )
                )
            ).all()
        )
    packs = (
        await session.exec(
            select(Pack)
            .join(BlogPostPack, col(BlogPostPack.pack_id) == col(Pack.id))
            .where(col(BlogPostPack.post_id) == post.id)
            .order_by(col(BlogPostPack.position))
        )
    ).all()
    brand = await session.get(Brand, post.brand_id) if post.brand_id else None
    category = (
        await session.get(Category, post.category_id) if post.category_id else None
    )
    names = await _names(
        session, {i for i in (post.author_id, post.reviewed_by_id) if i is not None}
    )
    rows = [
        AdminBlogProduct(
            product_id=item.product_id,
            product_name=products[item.product_id].name,
            supplier_sku=products[item.product_id].supplier_sku,
            visible=item.product_id in visible,
            label=item.label,
            translations=item.translations or {},
        )
        for item in items
        if item.product_id in products
    ]
    fields = _row_fields(
        post,
        user,
        names,
        await _media_image(session, post.cover_media_id, base_url),
        len([r for r in rows if not r.visible]),
        blog_maintenance.shop_today(),
        (await _quote_counts(session, [post.id])).get(post.id, 0),
        (await _view_counts(session, [post.id], utcnow().date())).get(post.id, (0, 0)),
    )
    return AdminBlogPost(
        **fields,
        excerpt=post.excerpt,
        body_html=post.body_html,
        seo_title=post.seo_title,
        seo_description=post.seo_description,
        cover_media_id=post.cover_media_id,
        brand_id=post.brand_id,
        brand_name=brand.name if brand is not None else None,
        category_id=post.category_id,
        category_name=(category.display_name or category.name) if category else None,
        quote_cta=post.quote_cta,
        review_comment=post.review_comment,
        reviewed_by_id=post.reviewed_by_id,
        reviewed_by_name=names.get(post.reviewed_by_id)
        if post.reviewed_by_id
        else None,
        translations=post.translations or {},
        products=rows,
        packs=[
            AdminBlogPack(pack_id=p.id, name=p.name, is_published=p.is_published)
            for p in packs
        ],
        can_submit=blog_service.can_submit(user, post),
        can_publish=blog_service.is_editor(user),
    )


async def _get_post(session: SessionDep, post_id: uuid.UUID) -> BlogPost:
    post = await session.get(BlogPost, post_id)
    if post is None:
        raise _not_found(id=str(post_id))
    return post


def _slug_from(title: str) -> str:
    return brand_key(title).replace(" ", "-")[:SLUG_MAX_LENGTH].strip("-")


async def _check(
    session: SessionDep, body: BlogPostWrite, post_id: uuid.UUID | None
) -> str:
    slug = (body.slug or "").strip().lower() or _slug_from(body.title)
    if not slug or not is_valid_slug(slug) or slug in RESERVED_SLUGS:
        raise AppError(
            code="blog.post.slug.invalid",
            status_code=422,
            message=(
                "Invalid address: lowercase letters, digits and hyphens "
                "(e.g. which-nas-for-10-users)."
            ),
            details={"field": "slug", "slug": slug},
        )
    taken = (
        await session.exec(
            select(BlogPost.id).where(
                col(BlogPost.slug) == slug, col(BlogPost.id) != post_id
            )
        )
    ).first()
    if taken is not None:
        raise AppError(
            code="blog.post.slug.taken",
            status_code=409,
            message="Another article already uses the address {slug}.",
            details={"slug": slug, "field": "slug"},
        )
    if body.cover_media_id is not None:
        media = await session.get(MediaAsset, body.cover_media_id)
        if media is None or not media.is_active:
            raise AppError(
                code="media.not_found",
                status_code=404,
                message="Image not found.",
                details={"id": str(body.cover_media_id), "field": "cover_media_id"},
            )
    if body.brand_id is not None and await session.get(Brand, body.brand_id) is None:
        raise AppError(
            code="brand.not_found",
            status_code=404,
            message="Brand not found.",
            details={"field": "brand_id"},
        )
    if (
        body.category_id is not None
        and await session.get(Category, body.category_id) is None
    ):
        raise AppError(
            code="category.not_found",
            status_code=404,
            message="Unknown category.",
            details={"field": "category_id"},
        )
    await ensure_not_mirror(session, body.category_id)
    product_ids = list(dict.fromkeys(p.product_id for p in body.products))
    if len(product_ids) > MAX_PRODUCTS:
        raise AppError(
            code="blog.post.too_many_products",
            status_code=422,
            message="An article cites {max} products at most.",
            details={"max": MAX_PRODUCTS, "field": "products"},
        )
    if product_ids:
        found = set(
            (
                await session.exec(
                    select(Product.id).where(col(Product.id).in_(product_ids))
                )
            ).all()
        )
        missing = [p for p in product_ids if p not in found]
        if missing:
            raise AppError(
                code="blog.post.product.not_found",
                status_code=422,
                message="A product cited by the article no longer exists.",
                details={"product_id": str(missing[0]), "field": "products"},
            )
    pack_ids = list(dict.fromkeys(body.pack_ids))
    if pack_ids:
        found = set(
            (
                await session.exec(select(Pack.id).where(col(Pack.id).in_(pack_ids)))
            ).all()
        )
        missing = [p for p in pack_ids if p not in found]
        if missing:
            raise AppError(
                code="blog.post.pack.not_found",
                status_code=422,
                message="A configuration cited by the article no longer exists.",
                details={"pack_id": str(missing[0]), "field": "pack_ids"},
            )
    return slug


def _clean(
    incoming: dict[str, dict[str, Any]],
    previous: dict[str, dict[str, Any]] | None,
    source: dict[str, Any],
    fields: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    try:
        return clean_translations(
            incoming, previous=previous, source_values=source, fields=fields
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="content.translations.invalid",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations", "problem": str(exc)},
        ) from exc


async def _reload(session: SessionDep, post: BlogPost, user: User) -> BlogPost:
    """Commit, then read the article and the user again (the commit expires
    them: an attribute read afterwards would load lazily, out of the async
    context)."""
    post_id = post.id
    await session.commit()
    await session.refresh(user)
    saved = await session.get(BlogPost, post_id)
    assert saved is not None
    await session.refresh(saved)
    return saved


def _optional(value: str | None) -> str | None:
    return (value or "").strip() or None


async def _save(
    session: SessionDep,
    post: BlogPost,
    body: BlogPostWrite,
    slug: str,
    user: User,
    base_url: str,
) -> AdminBlogPost:
    now = utcnow()
    post.slug = slug
    post.kind = body.kind.value
    post.title = body.title.strip()
    post.excerpt = body.excerpt.strip()
    post.body_html = clean_html(body.body_html.strip()) or ""
    post.seo_title = _optional(body.seo_title)
    post.seo_description = _optional(body.seo_description)
    post.cover_media_id = body.cover_media_id
    post.brand_id = body.brand_id
    post.category_id = body.category_id
    post.quote_cta = body.quote_cta
    post.review_after = body.review_after
    post.translations = _clean(
        clean_html_translations(body.translations, ("body_html",)),
        post.translations,
        {f: getattr(post, f) for f in BLOG_POST_FIELDS},
        BLOG_POST_FIELDS,
    )
    if post.created_at is None:
        post.created_at = now
        post.created_by_id = user.id
    post.modify_at = now
    post.modify_by_id = user.id
    session.add(post)
    await session.flush()

    previous = {
        i.product_id: i
        for i in (
            await session.exec(
                select(BlogPostProduct).where(col(BlogPostProduct.post_id) == post.id)
            )
        ).all()
    }
    for row in previous.values():
        await session.delete(row)
    for link in (
        await session.exec(
            select(BlogPostPack).where(col(BlogPostPack.post_id) == post.id)
        )
    ).all():
        await session.delete(link)
    await session.flush()
    seen: set[uuid.UUID] = set()
    for item in body.products:
        if item.product_id in seen:
            continue
        seen.add(item.product_id)
        label = _optional(item.label)
        before = previous.get(item.product_id)
        session.add(
            BlogPostProduct(
                post_id=post.id,
                product_id=item.product_id,
                position=len(seen) - 1,
                label=label,
                translations=_clean(
                    item.translations,
                    before.translations if before else None,
                    {"label": label},
                    BLOG_POST_PRODUCT_FIELDS,
                ),
            )
        )
    for position, pack_id in enumerate(dict.fromkeys(body.pack_ids)):
        session.add(BlogPostPack(post_id=post.id, pack_id=pack_id, position=position))
    saved = await _reload(session, post, user)
    return await _admin_view(session, saved, user, base_url)


@admin_router.get("/posts", response_model=AdminBlogPostList, summary="Articles")
async def admin_list_posts(
    request: Request,
    session: SessionDep,
    user: CurrentEditorialStaff,
    search: Annotated[str | None, Query(max_length=100)] = None,
    kind: BlogPostKind | None = None,
    state: PostState | None = None,
    author_id: uuid.UUID | None = None,
    lang_status: Literal["missing", "stale", "ok"] | None = None,
    needs_review: bool | None = None,
    issues: bool | None = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AdminBlogPostList:
    """Every article — search in the title and the address, by section,
    state (``scheduled``: published with a future date), author, state of a
    translation (any offered language), « to read again », « needs
    attention » (``issues``: what the daily check flags — products no longer
    shown, to read again, translation to review)."""
    now = utcnow()
    statement = select(BlogPost)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(col(BlogPost.title).ilike(pattern), col(BlogPost.slug).ilike(pattern))
        )
    if kind is not None:
        statement = statement.where(col(BlogPost.kind) == kind.value)
    if author_id is not None:
        statement = statement.where(col(BlogPost.author_id) == author_id)
    if state in ("draft", "in_review"):
        statement = statement.where(col(BlogPost.status) == state)
    elif state == "scheduled":
        statement = statement.where(
            col(BlogPost.status) == BlogPostStatus.PUBLISHED.value,
            col(BlogPost.published_at) > now,
        )
    elif state == "published":
        statement = statement.where(
            col(BlogPost.status) == BlogPostStatus.PUBLISHED.value,
            col(BlogPost.published_at) <= now,
        )
    # « To read again » follows the shop's date, as the daily check does.
    today = blog_maintenance.shop_today(now)
    if needs_review is True:
        statement = statement.where(col(BlogPost.review_after) <= today)
    elif needs_review is False:
        statement = statement.where(
            or_(
                col(BlogPost.review_after).is_(None),
                col(BlogPost.review_after) > today,
            )
        )
    posts = list(
        (
            await session.exec(
                statement.order_by(
                    col(BlogPost.modify_at).desc().nulls_last(),
                    col(BlogPost.slug),
                )
            )
        ).all()
    )
    if lang_status is not None:
        # The state of a translation is a digest of the texts: computed here
        # (a blog holds hundreds of articles, not millions).
        posts = [p for p in posts if lang_status in _translation_status(p).values()]
    if issues is not None:
        # The same set as the daily check and its alert: published articles
        # (scheduled ones included) only — a draft is still being written.
        candidates = [
            p
            for p in posts
            if p.status == BlogPostStatus.PUBLISHED.value and p.is_active
        ]
        found = await blog_maintenance.issues_of(session, candidates, today)
        flagged = {pid for pid, found_issues in found.items() if found_issues.any}
        posts = [p for p in posts if (p.id in flagged) is issues]
    total = len(posts)
    shown = posts[(page - 1) * size : page * size]
    base_url = public_base_url(request_origin(request))
    names = await _names(session, {p.author_id for p in shown if p.author_id})
    hidden = await blog_maintenance.hidden_product_counts(
        session, [p.id for p in shown]
    )
    quotes = await _quote_counts(session, [p.id for p in shown])
    # Views are counted per UTC day.
    views = await _view_counts(session, [p.id for p in shown], now.date())
    items = [
        AdminBlogPostRow(
            **_row_fields(
                p,
                user,
                names,
                await _media_image(session, p.cover_media_id, base_url),
                hidden.get(p.id, 0),
                today,
                quotes.get(p.id, 0),
                views.get(p.id, (0, 0)),
            )
        )
        for p in shown
    ]
    return AdminBlogPostList(items=items, total=total, page=page, size=size)


@admin_router.get(
    "/authors", response_model=list[AdminBlogAuthor], summary="Article authors"
)
async def admin_list_authors(
    session: SessionDep, _user: CurrentEditorialStaff
) -> list[AdminBlogAuthor]:
    """Who wrote the articles (the author filter of the list)."""
    ids = set(
        (
            await session.exec(
                select(BlogPost.author_id)
                .where(col(BlogPost.author_id).is_not(None))
                .distinct()
            )
        ).all()
    )
    names = await _names(session, {i for i in ids if i is not None})
    return [
        AdminBlogAuthor(id=i, name=n)
        for i, n in sorted(names.items(), key=lambda kv: kv[1].lower())
    ]


@admin_router.post(
    "/posts", response_model=AdminBlogPost, status_code=201, summary="New article"
)
async def admin_create_post(
    body: BlogPostWrite,
    request: Request,
    session: SessionDep,
    user: CurrentEditorialStaff,
) -> AdminBlogPost:
    """A new draft, written by the signed-in user."""
    slug = await _check(session, body, None)
    post = BlogPost(
        slug=slug,
        kind=body.kind.value,
        title=body.title,
        status=BlogPostStatus.DRAFT.value,
        author_id=user.id,
    )
    return await _save(
        session, post, body, slug, user, public_base_url(request_origin(request))
    )


@admin_router.get("/posts/{post_id}", response_model=AdminBlogPost, summary="Article")
async def admin_get_post(
    post_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    user: CurrentEditorialStaff,
) -> AdminBlogPost:
    post = await _get_post(session, post_id)
    return await _admin_view(
        session, post, user, public_base_url(request_origin(request))
    )


@admin_router.put("/posts/{post_id}", response_model=AdminBlogPost)
async def admin_update_post(
    post_id: uuid.UUID,
    body: BlogPostWrite,
    request: Request,
    session: SessionDep,
    user: CurrentEditorialStaff,
) -> AdminBlogPost:
    """Change an article: an editor any, a writer only their own draft."""
    post = await _get_post(session, post_id)
    if not blog_service.can_edit(user, post):
        raise _forbidden("edit")
    slug = await _check(session, body, post_id)
    if post.status == BlogPostStatus.PUBLISHED.value:
        # A published (or scheduled) article keeps what publication requires.
        missing = blog_service.missing_for_publication(body)
        if missing:
            raise _missing_fields(missing)
    return await _save(
        session, post, body, slug, user, public_base_url(request_origin(request))
    )


@admin_router.delete("/posts/{post_id}", status_code=204)
async def admin_delete_post(
    post_id: uuid.UUID, session: SessionDep, user: CurrentEditorialStaff
) -> None:
    """Delete an article: an editor any, a writer only their own draft."""
    post = await _get_post(session, post_id)
    if not blog_service.can_edit(user, post):
        raise _forbidden("delete")
    await session.delete(post)
    await session.commit()


@admin_router.post("/posts/{post_id}/submit", response_model=AdminBlogPost)
async def admin_submit_post(
    post_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    user: CurrentEditorialStaff,
) -> AdminBlogPost:
    """Draft → in review, by its author or an editor; the editors are told."""
    post = await _get_post(session, post_id)
    if post.status != BlogPostStatus.DRAFT.value:
        raise _forbidden("submit", 409)
    if not blog_service.can_submit(user, post):
        raise _forbidden("submit")
    post.status = BlogPostStatus.IN_REVIEW.value
    post.review_comment = None
    post.modify_at = utcnow()
    post.modify_by_id = user.id
    session.add(post)
    post = await _reload(session, post, user)
    await blog_service.notify_submitted(session, post, user)
    return await _admin_view(
        session, post, user, public_base_url(request_origin(request))
    )


@admin_router.post("/posts/{post_id}/publish", response_model=AdminBlogPost)
async def admin_publish_post(
    post_id: uuid.UUID,
    body: BlogPublish,
    request: Request,
    session: SessionDep,
    user: CurrentEditor,
) -> AdminBlogPost:
    """Publish now, or schedule (a future ``published_at``); also moves the
    date of a published article. Needs a title, an excerpt and a cover."""
    post = await _get_post(session, post_id)
    missing = blog_service.missing_for_publication(post)
    if missing:
        raise _missing_fields(missing)
    now = utcnow()
    if body.published_at is not None:
        published_at = as_utc(body.published_at)
    elif post.published_at is not None and post.published_at <= now:
        # A re-publication keeps the date of the first one.
        published_at = post.published_at
    else:
        published_at = now
    # The author is told once, on the first publication: an editor is set
    # by every publication and kept when the article is unpublished.
    first_publication = post.reviewed_by_id is None
    # The date to read the article again follows the publication date,
    # unless someone chose another one.
    automatic = post.review_after is None or (
        post.review_after == blog_service.default_review_after(post)
    )
    post.status = BlogPostStatus.PUBLISHED.value
    post.published_at = published_at
    post.reviewed_by_id = user.id
    post.review_comment = None
    if automatic:
        post.review_after = blog_service.default_review_after(post)
    post.modify_at = now
    post.modify_by_id = user.id
    session.add(post)
    post = await _reload(session, post, user)
    if first_publication:
        await blog_service.notify_published(session, post, user)
    return await _admin_view(
        session, post, user, public_base_url(request_origin(request))
    )


@admin_router.post("/posts/{post_id}/return-to-draft", response_model=AdminBlogPost)
async def admin_return_post(
    post_id: uuid.UUID,
    body: BlogReturnToDraft,
    request: Request,
    session: SessionDep,
    user: CurrentEditor,
) -> AdminBlogPost:
    """In review → draft, with a comment to the author (who is told)."""
    post = await _get_post(session, post_id)
    if post.status != BlogPostStatus.IN_REVIEW.value:
        raise _forbidden("return_to_draft", 409)
    comment = body.comment.strip()
    if not comment:
        raise _forbidden("return_to_draft", 422)
    post.status = BlogPostStatus.DRAFT.value
    post.review_comment = comment
    post.modify_at = utcnow()
    post.modify_by_id = user.id
    session.add(post)
    post = await _reload(session, post, user)
    await blog_service.notify_returned(session, post, user, comment)
    return await _admin_view(
        session, post, user, public_base_url(request_origin(request))
    )


@admin_router.post("/posts/{post_id}/unpublish", response_model=AdminBlogPost)
async def admin_unpublish_post(
    post_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    user: CurrentEditor,
) -> AdminBlogPost:
    """Published or scheduled → draft (the storefront answers 404 at once)."""
    post = await _get_post(session, post_id)
    if post.status != BlogPostStatus.PUBLISHED.value:
        raise _forbidden("unpublish", 409)
    post.status = BlogPostStatus.DRAFT.value
    post.modify_at = utcnow()
    post.modify_by_id = user.id
    session.add(post)
    post = await _reload(session, post, user)
    return await _admin_view(
        session, post, user, public_base_url(request_origin(request))
    )


@admin_router.post("/posts/{post_id}/preview-token", response_model=BlogPreviewLink)
async def admin_preview_token(
    post_id: uuid.UUID, session: SessionDep, user: CurrentEditorialStaff
) -> BlogPreviewLink:
    """A 15-minute link to see this article on the storefront, whatever its
    state (the review needs it)."""
    post = await _get_post(session, post_id)
    token, expires = create_preview_token(
        user.id, user.security_stamp, kind="blog_preview", target=str(post.id)
    )
    return BlogPreviewLink(
        token=token,
        expires_at=expires,
        storefront_url=settings.FRONTEND_HOST.rstrip("/"),
        path=f"/conseils/{post.slug}",
    )


__all__ = ["admin_router", "router"]
