"""Blog « Conseils » (chantier blog, lot 3): every day, the published
articles are checked (cited products no longer shown, articles to read
again, stale translations); one alert a week sums it up."""

from __future__ import annotations

from typing import Any

from arq import cron
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import engine
from app.features.blog.maintenance import check_posts


async def check_blog_posts_task(_ctx: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
    async with AsyncSession(engine) as session:
        return await check_posts(session)


def get_blog_cron_jobs() -> list[Any]:
    """Daily at 05:43 UTC; the weekly alert goes out on Mondays."""
    return [
        cron(
            check_blog_posts_task,  # type: ignore[arg-type]
            hour=5,
            minute=43,
            second=0,
            name="check_blog_posts",
        )
    ]
