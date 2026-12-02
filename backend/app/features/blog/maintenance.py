"""Upkeep of the blog « Conseils » (chantier blog, lot 3).

A blog lives on after its articles are written: a cited product leaves the
catalogue, a guide grows old, a French text is edited and its English
translation no longer says the same. Every day ``check_posts`` finds:

- the **cited products no longer shown** by the storefront (archived,
  unpublished, never priced…): the article's « Produits cités » loses a card;
- the articles whose **date to read them again** (``review_after``) is
  reached;
- the **stale translations** (the source text changed since the
  translation; a missing translation is not a problem, English is optional).

The admin list shows the same flags (and filters on them); once a week the
operator gets one alert summing them up — never one per article and per day.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import BLOG_POST_FIELDS, translation_status
from app.core.datetimes import utcnow
from app.core.operator_messages import alert
from app.features.blog.models import BlogPost, BlogPostProduct, BlogPostStatus
from app.features.invoice.services.numbering import shop_local
from app.features.product.models.product import Product
from app.features.product.services.packs import component_shown_condition
from app.features.system.modules import module_enabled

logger = logging.getLogger(__name__)

#: The day of the weekly alert (``date.weekday()``: Monday).
ALERT_WEEKDAY = 0


@dataclass
class PostIssues:
    """What needs doing on one article."""

    hidden_products: int = 0
    review_due: bool = False
    #: Languages whose translation is out of date.
    stale_langs: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.hidden_products or self.review_due or self.stale_langs)


async def hidden_product_counts(
    session: AsyncSession, post_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """For each article, the cited products the storefront no longer shows."""
    if not post_ids:
        return {}
    shown = select(col(Product.id)).where(component_shown_condition())
    rows = (
        await session.exec(
            select(col(BlogPostProduct.post_id), func.count())
            .where(
                col(BlogPostProduct.post_id).in_(post_ids),
                col(BlogPostProduct.product_id).not_in(shown),
            )
            .group_by(col(BlogPostProduct.post_id))
        )
    ).all()
    return {post_id: int(count) for post_id, count in rows}


def post_translation_status(post: BlogPost) -> dict[str, str]:
    """``{"en": "ok" | "stale" | "missing"}`` of an article's texts."""
    return translation_status(
        post.translations,
        {f: getattr(post, f, None) for f in BLOG_POST_FIELDS},
        BLOG_POST_FIELDS,
    )


def shop_today(now: datetime.datetime | None = None) -> datetime.date:
    """Today on the shop's clock (``SHOP_TIMEZONE``): at Tahiti (UTC−10) the
    UTC date is already tomorrow every afternoon, so a date to read an article
    again — and the Monday of the weekly alert — follow the local date."""
    return shop_local(now or utcnow()).date()


def review_due(post: BlogPost, today: datetime.date) -> bool:
    """The date to read the article again is reached."""
    return bool(post.review_after and post.review_after <= today)


async def issues_of(
    session: AsyncSession,
    posts: list[BlogPost],
    today: datetime.date,
    hidden: dict[uuid.UUID, int] | None = None,
) -> dict[uuid.UUID, PostIssues]:
    """What needs doing on each of ``posts`` (``hidden``: counts already read)."""
    if hidden is None:
        hidden = await hidden_product_counts(session, [p.id for p in posts])
    return {
        post.id: PostIssues(
            hidden_products=hidden.get(post.id, 0),
            review_due=review_due(post, today),
            stale_langs=sorted(
                lang
                for lang, status in post_translation_status(post).items()
                if status == "stale"
            ),
        )
        for post in posts
    }


def _admin_link() -> str:
    from app.features.messaging.notify import admin_link

    return admin_link("/blog?issues=1") or "—"


async def check_posts(
    session: AsyncSession,
    *,
    now: datetime.datetime | None = None,
    send: bool | None = None,
) -> dict[str, Any]:
    """The daily check of the published articles (scheduled ones included).

    ``send``: post the summary alert — by default on the weekly day only,
    and only when something needs doing.
    """
    if not await module_enabled(session, "blog"):
        return {"status": "skipped", "reason": "module_off"}
    today = shop_today(now)
    posts = list(
        (
            await session.exec(
                select(BlogPost).where(
                    col(BlogPost.status) == BlogPostStatus.PUBLISHED.value,
                    col(BlogPost.is_active).is_(True),
                )
            )
        ).all()
    )
    issues = await issues_of(session, posts, today)
    hidden = sum(1 for i in issues.values() if i.hidden_products)
    review = sum(1 for i in issues.values() if i.review_due)
    stale = sum(1 for i in issues.values() if i.stale_langs)
    flagged = sum(1 for i in issues.values() if i.any)
    if send is None:
        send = today.weekday() == ALERT_WEEKDAY
    alerted = False
    if send and flagged:
        alerted = await alert(
            "blog.maintenance",
            source="blog",
            count=flagged,
            hidden=hidden,
            review=review,
            stale=stale,
            url=_admin_link(),
        )
    result = {
        "status": "ok",
        "checked": len(posts),
        "flagged": flagged,
        "hidden_products": hidden,
        "review_due": review,
        "stale_translations": stale,
        "alerted": alerted,
    }
    if flagged:
        logger.info("Blog upkeep: %s", result)
    return result


__all__ = [
    "ALERT_WEEKDAY",
    "PostIssues",
    "check_posts",
    "hidden_product_counts",
    "issues_of",
    "post_translation_status",
    "review_due",
    "shop_today",
]
