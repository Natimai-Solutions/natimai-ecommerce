"""Readiness report before opening the shop (PP-F).

The work plan lists the checks "to be recorded as done before opening". An
instruction nobody knows today's value of is not a check: this script measures
them, and exits with a non-zero code when a threshold is crossed.

    docker compose exec -T api python -m app.scripts.release_readiness

It changes nothing. Each check says what it measures and why the threshold is
there, because the figure alone does not say what to do with it. The report is
read by the operator: it is worded in the operator's language
(``app/core/operator_messages.py``, keys ``readiness.*``).
"""

from __future__ import annotations

import asyncio
import datetime
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import engine
from app.core.operator_messages import operator_text
from app.features.payment.models.payment_attachment import PaymentAttachment
from app.features.place.models import Place
from app.features.product.models.currency_rate import CurrencyRate
from app.features.product.models.product import Product
from app.features.product.services.publication import (
    customs_rate_condition,
    publication_conditions,
    weight_condition,
)

#: Below this rate, the storefront's ``is_enriched`` filter empties the
#: catalogue: the plan then widens Icecat or shows products without specs.
MIN_ENRICHMENT_PCT = 80.0
#: An exchange rate typed by hand and forgotten skews every selling price.
MAX_FX_AGE_DAYS = 30

#: ``text(key, **values)``: a message of the report in the operator's language.
Text = Callable[..., str]


@dataclass
class Check:
    """One check and its verdict."""

    name: str
    value: str
    ok: bool
    hint: str


async def _check_enrichment(session: AsyncSession, text: Text) -> Check:
    """Share of the catalogue the storefront really shows.

    The public search filters on ``is_enriched``: a product that is not
    enriched is invisible, whatever its stock.
    """
    name = text("readiness.enrichment.name")
    total = (
        await session.exec(
            select(func.count())
            .select_from(Product)
            .where(col(Product.is_active).is_(True))
        )
    ).one()
    if not total:
        return Check(
            name,
            text("readiness.enrichment.none"),
            False,
            text("readiness.enrichment.none_hint"),
        )

    enriched = (
        await session.exec(
            select(func.count())
            .select_from(Product)
            .where(
                col(Product.is_active).is_(True),
                col(Product.is_enriched).is_(True),
            )
        )
    ).one()
    pct = 100.0 * enriched / total
    return Check(
        name,
        text(
            "readiness.enrichment.value",
            enriched=enriched,
            total=total,
            pct=f"{pct:.1f}",
        ),
        pct >= MIN_ENRICHMENT_PCT,
        text("readiness.enrichment.hint", threshold=f"{MIN_ENRICHMENT_PCT:.0f}"),
    )


async def _check_categories(session: AsyncSession, text: Text) -> Check:
    """Products without a category: neither filterable nor attached to a
    default tax rate."""
    missing = (
        await session.exec(
            select(func.count())
            .select_from(Product)
            .where(
                col(Product.is_active).is_(True),
                col(Product.category_id).is_(None),
            )
        )
    ).one()
    return Check(
        text("readiness.categories.name"),
        text("readiness.categories.value", count=missing),
        missing == 0,
        text("readiness.categories.hint"),
    )


async def _check_fx_rates(session: AsyncSession, text: Text) -> Check:
    """Age of the exchange rates typed by hand.

    The supplier cost is converted with these rates: a rate frozen for months
    shows in every displayed price.
    """
    name = text("readiness.fx.name")
    rows = (
        await session.exec(
            select(CurrencyRate.currency_code, func.max(CurrencyRate.valid_from))
            .where(col(CurrencyRate.is_active).is_(True))
            .group_by(col(CurrencyRate.currency_code))
        )
    ).all()
    if not rows:
        return Check(
            name,
            text("readiness.fx.none"),
            False,
            text("readiness.fx.none_hint"),
        )

    today = datetime.date.today()
    stale = [
        (code, (today - valid_from).days)
        for code, valid_from in rows
        if (today - valid_from).days > MAX_FX_AGE_DAYS
    ]
    detail = ", ".join(
        text("readiness.fx.stale_item", code=code, days=days) for code, days in stale
    ) or text("readiness.fx.all_recent")
    return Check(
        name,
        text("readiness.fx.value", count=len(rows), detail=detail),
        not stale,
        text("readiness.fx.hint", days=MAX_FX_AGE_DAYS),
    )


async def _check_publication(session: AsyncSession, text: Text) -> Check:
    """Enriched products the publication guard still hides (F1 / F5).

    A product whose customs rate resolves nowhere, or that has no weight,
    would sell below its cost price: the storefront hides it rather than show
    a wrong price. While this count is not zero, part of the enriched
    catalogue stays invisible, and that is data to enter, not a bug.
    """
    name = text("readiness.publication.name")
    base = [
        col(Product.is_active).is_(True),
        col(Product.is_admin_active).is_(True),
        col(Product.is_enriched).is_(True),
    ]

    async def _count(*extra: Any) -> int:
        return int(
            (
                await session.exec(
                    select(func.count()).select_from(Product).where(*base, *extra)
                )
            ).one()
        )

    enriched = await _count()
    if not enriched:
        return Check(
            name,
            text("readiness.publication.none"),
            False,
            text("readiness.publication.none_hint"),
        )

    no_customs = await _count(~customs_rate_condition())
    no_weight = await _count(~weight_condition())
    blocked = enriched - await _count(*publication_conditions())

    return Check(
        name,
        text(
            "readiness.publication.value",
            blocked=blocked,
            enriched=enriched,
            no_customs=no_customs,
            no_weight=no_weight,
        ),
        blocked == 0,
        text("readiness.publication.hint"),
    )


async def _check_import_cost_parameters(session: AsyncSession, text: Text) -> Check:
    """Import cost parameters that do not show when left at zero (F3 / F4).

    The fees due per declaration and the insurance premium are paid whether
    one thinks of charging them or not: at zero, they simply come out of the
    margin without any error being raised. Informative: zero remains a
    legitimate choice (fees included by the forwarder, no policy taken out),
    but a choice to make knowingly, not a default to discover afterwards.
    """
    customs_places = (
        await session.exec(select(Place).where(col(Place.customs_clearance).is_(True)))
    ).all()
    configured = [
        place
        for place in customs_places
        if place.customs_declaration_fee and place.customs_declaration_fee > 0
    ]

    from app.core import runtime_settings

    insurance = await runtime_settings.get("insurance_rate_pct", session)
    return Check(
        text("readiness.import_costs.name"),
        text(
            "readiness.import_costs.value",
            configured=len(configured),
            places=len(customs_places),
            insurance=insurance,
        ),
        True,
        text("readiness.import_costs.hint"),
    )


async def _check_storage(session: AsyncSession, text: Text) -> Check:
    """Volume of attachments: informative, not blocking."""
    count = (
        await session.exec(select(func.count()).select_from(PaymentAttachment))
    ).one()
    total_bytes = (
        await session.exec(select(func.coalesce(func.sum(PaymentAttachment.size), 0)))
    ).one()
    megabytes = (total_bytes or 0) / (1024 * 1024)
    return Check(
        text("readiness.storage.name"),
        text("readiness.storage.value", count=count, megabytes=f"{megabytes:.1f}"),
        True,
        text("readiness.storage.hint"),
    )


async def _operator_language(session: AsyncSession) -> str:
    """The operator's language, read from the database: a script has no
    settings snapshot to peek at."""
    from app.core import runtime_settings

    for key in ("operator_locale", "shop_default_locale"):
        value = await runtime_settings.get(key, session)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()[:2]
    return "fr"


async def main() -> None:
    """Run every check and return an exit code."""
    async with AsyncSession(engine) as session:
        language = await _operator_language(session)

        def text(key: str, **values: Any) -> str:
            return operator_text(key, language, **values)

        checks = [
            await _check_enrichment(session, text),
            await _check_categories(session, text),
            await _check_publication(session, text),
            await _check_fx_rates(session, text),
            await _check_import_cost_parameters(session, text),
            await _check_storage(session, text),
        ]

    print(text("readiness.title") + "\n")
    for check in checks:
        marker = "OK  " if check.ok else "!!  "
        print(text("readiness.line", marker=marker, name=check.name, value=check.value))
        if not check.ok:
            print(f"      → {check.hint}")

    failed = [check for check in checks if not check.ok]
    print()
    if failed:
        print(text("readiness.failed", count=len(failed)), file=sys.stderr)
        raise SystemExit(1)
    print(text("readiness.passed"))


if __name__ == "__main__":
    asyncio.run(main())
