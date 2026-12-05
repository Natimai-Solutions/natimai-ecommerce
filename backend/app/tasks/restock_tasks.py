"""ARQ task: the daily restock digest of the warehouse stock
(``app/features/inventory/services/restock.py``)."""

from __future__ import annotations

import logging
from typing import Any

from arq import cron
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import engine
from app.features.inventory.services.restock import send_restock_digest

logger = logging.getLogger(__name__)


async def restock_digest_task(_ctx: dict[str, Any], **_kwargs: Any) -> dict[str, int]:
    """Cron entry point: one digest, only when a product newly needs restocking."""
    async with AsyncSession(engine) as session:
        result = await send_restock_digest(session)
    logger.info("Restock digest: %s", result)
    return result


def get_restock_cron_jobs() -> list[Any]:
    """Once a day, 17:37 UTC (early morning in French Polynesia, before the
    preparers start). A second run the same day sends nothing: each product
    is listed once per crossing of its threshold."""
    return [
        cron(
            restock_digest_task,  # type: ignore[arg-type]
            hour=17,
            minute=37,
            second=0,
            name="restock_digest",
        )
    ]
