"""Rules of the blog « Conseils »: who may do what to an article, when an
article is visible, and the team's notifications (chantier blog, §8).

=========================  ===============================================
Role                       On articles
=========================  ===============================================
writer (« Rédacteur »)     creates; edits and deletes **their own drafts**
                           (returned ones included); submits them
editor (« Responsable      everything, on every article: edits, submits,
éditorial ») / superuser   publishes, schedules, returns to draft with a
                           comment, unpublishes, deletes
=========================  ===============================================

The server enforces it (a hidden button is not a rule): a writer never
touches an article in review or published.
"""

from __future__ import annotations

import datetime
import html
import uuid
from typing import Any

from sqlalchemy import ColumnElement, and_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import BLOG_POST_FIELDS, translated_values
from app.core.datetimes import utcnow
from app.core.i18n import default_locale
from app.core.operator_messages import operator_text
from app.features.blog.models import BlogPost, BlogPostStatus
from app.features.notification.mailer import queue_email
from app.features.system.modules import module_enabled
from app.features.user.models.user import User
from app.features.user.staff import has_role


def visible_condition(now: datetime.datetime | None = None) -> ColumnElement[bool]:
    """SQL: the articles the storefront shows (published and date reached)."""
    return and_(
        col(BlogPost.status) == BlogPostStatus.PUBLISHED.value,
        col(BlogPost.published_at).is_not(None),
        col(BlogPost.published_at) <= (now or utcnow()),
        col(BlogPost.is_active).is_(True),
    )


def served_texts(post: BlogPost, lang: str) -> tuple[dict[str, str], str]:
    """The translated texts of ``lang`` and the language served: a
    translation counts once it has a title, an excerpt and a body (English is
    optional per article; otherwise the article is served in the default
    language). The excerpt is required: a translated card or meta description
    never falls back on the default language's excerpt."""
    texts = translated_values(post.translations, BLOG_POST_FIELDS, lang)
    if texts.get("title") and texts.get("excerpt") and texts.get("body_html"):
        return texts, lang
    return {}, default_locale()


def served_title(post: BlogPost, lang: str) -> str:
    """The title a reader of ``lang`` sees on the article."""
    texts, _ = served_texts(post, lang)
    return texts.get("title") or post.title


async def quotable_post(session: AsyncSession, post_id: uuid.UUID) -> BlogPost | None:
    """An article the storefront shows with its quote block (a quote request
    can come from it), ``None`` when it is not published, its block is off
    or the blog is off."""
    if not await module_enabled(session, "blog"):
        return None
    rows = await session.exec(
        select(BlogPost).where(
            col(BlogPost.id) == post_id,
            visible_condition(),
            col(BlogPost.quote_cta).is_(True),
        )
    )
    return rows.first()


async def published_post_title(session: AsyncSession, post_id: uuid.UUID) -> str | None:
    """The (default-language) title of an article a quote request can come
    from (``quotable_post``), ``None`` otherwise."""
    post = await quotable_post(session, post_id)
    return post.title if post is not None else None


def state_of(post: BlogPost, now: datetime.datetime | None = None) -> str:
    """``draft`` / ``in_review`` / ``scheduled`` / ``published``."""
    if post.status == BlogPostStatus.PUBLISHED.value:
        if post.published_at is not None and post.published_at > (now or utcnow()):
            return "scheduled"
        return "published"
    return post.status


def is_editor(user: Any) -> bool:
    """A « Responsable éditorial » or a superuser."""
    return has_role(user, "editor")


def can_edit(user: Any, post: BlogPost) -> bool:
    """Change or delete the article: an editor always; a writer only their
    own draft (one returned to draft included)."""
    if is_editor(user):
        return True
    return (
        getattr(user, "staff_role", None) == "writer"
        and post.status == BlogPostStatus.DRAFT.value
        and post.author_id == getattr(user, "id", None)
    )


def can_submit(user: Any, post: BlogPost) -> bool:
    """Send a draft to review: its author or an editor."""
    return post.status == BlogPostStatus.DRAFT.value and (
        is_editor(user) or post.author_id == getattr(user, "id", None)
    )


def missing_for_publication(post: Any) -> list[str]:
    """The fields an article needs before it is published (``post``: an
    article, or the text an editor sends for a published one)."""
    missing: list[str] = []
    if not (post.title or "").strip():
        missing.append("title")
    if not (post.excerpt or "").strip():
        missing.append("excerpt")
    if post.cover_media_id is None:
        missing.append("cover_media_id")
    return missing


def default_review_after(post: BlogPost) -> datetime.date | None:
    """A guide is read again one year after its publication."""
    if post.kind != "guide" or post.published_at is None:
        return None
    published = post.published_at.date()
    try:
        return published.replace(year=published.year + 1)
    except ValueError:  # 29 February
        return published.replace(year=published.year + 1, day=28)


def admin_post_link(post: BlogPost) -> str:
    from app.features.messaging.notify import admin_link

    return admin_link(f"/blog/{post.id}") or "—"


def _name(user: User | None) -> str:
    if user is None:
        return "—"
    return str(user.full_name or user.email or "—")


async def _editors(session: AsyncSession) -> list[str]:
    """The active « Responsable éditorial » accounts, else the superusers."""
    for condition in (
        col(User.staff_role) == "editor",
        col(User.is_superuser).is_(True),
    ):
        rows = await session.exec(
            select(User).where(condition, col(User.is_active).is_(True))
        )
        emails = [str(u.email) for u in rows.all() if u.email]
        if emails:
            return emails
    return []


async def _send(
    session: AsyncSession,
    recipients: list[str],
    subject: str,
    body: str,
    event_type: str,
) -> None:
    for recipient in recipients:
        await queue_email(
            session,
            recipient=recipient,
            subject=subject,
            text=body,
            html=f"<p>{html.escape(body)}</p>",
            event_type=event_type,
        )


async def notify_submitted(session: AsyncSession, post: BlogPost, author: User) -> None:
    """Tell the editors an article waits for review (never its author)."""
    recipients = [
        email for email in await _editors(session) if email != str(author.email)
    ]
    values = {
        "title": post.title,
        "author": _name(author),
        "url": admin_post_link(post),
    }
    await _send(
        session,
        recipients,
        operator_text("blog.submitted_subject", **values),
        operator_text("blog.submitted_body", **values),
        "blog.submitted",
    )


async def _author_email(
    session: AsyncSession, post: BlogPost, actor: User
) -> list[str]:
    """The author's address, unless the author is the one acting."""
    if post.author_id is None or post.author_id == actor.id:
        return []
    author = await session.get(User, post.author_id)
    if author is None or not author.is_active or not author.email:
        return []
    return [str(author.email)]


async def notify_returned(
    session: AsyncSession, post: BlogPost, editor: User, comment: str
) -> None:
    """Tell the author their article went back to draft, and why."""
    values = {
        "title": post.title,
        "editor": _name(editor),
        "comment": comment,
        "url": admin_post_link(post),
    }
    await _send(
        session,
        await _author_email(session, post, editor),
        operator_text("blog.returned_subject", **values),
        operator_text("blog.returned_body", **values),
        "blog.returned",
    )


async def notify_published(session: AsyncSession, post: BlogPost, editor: User) -> None:
    """Tell the author their article is published (or scheduled)."""
    when = post.published_at or utcnow()
    values = {
        "title": post.title,
        "editor": _name(editor),
        "date": when.strftime("%d/%m/%Y %H:%M UTC"),
        "url": admin_post_link(post),
    }
    await _send(
        session,
        await _author_email(session, post, editor),
        operator_text("blog.published_subject", **values),
        operator_text("blog.published_body", **values),
        "blog.published",
    )


__all__ = [
    "admin_post_link",
    "can_edit",
    "can_submit",
    "default_review_after",
    "is_editor",
    "missing_for_publication",
    "notify_published",
    "notify_returned",
    "notify_submitted",
    "published_post_title",
    "quotable_post",
    "served_texts",
    "served_title",
    "state_of",
    "visible_condition",
]
