"""Admin endpoints for catalog fiscality — consumption tax and customs duty.

GET  /admin/tax-rates                      — list rates (filters: territory_code, valid)
POST /admin/tax-rates                      — create a new rate (never mutates existing)
PUT  /admin/tax-rates/{id}                 — update label or set valid_until (close)
PUT  /admin/products/{id}/tax-rate         — assign a tax rate to a product
PUT  /admin/categories/{id}/tax-rate       — assign a tax rate to a category
PUT  /admin/products/{id}/customs-rate     — set/clear a product's customs rate
PUT  /admin/categories/{id}/customs-rate   — set/clear a category's default customs rate
GET  /admin/catalog/publication-report     — what blocks products from the storefront
GET  /admin/tax-settings                   — default rate and fees rate (codes)
PUT  /admin/tax-settings                   — choose them among today's rates

Invariant: rate_pct is immutable once created. To change a rate create a new one
and set valid_until on the old one to close it.

Customs rates follow the same product → category resolution as tax rates, but
are plain percentages rather than dated records: they are an input of the CAF
price, not a fiscal document line. A product whose rate resolves nowhere is not
publishable (see product/services/publication.py) — the report endpoint exists
to size that backlog before opening the storefront.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import col, select

from app.api.deps import CurrentSuperUser, SessionDep, module_required
from app.core.config import settings
from app.core.errors import AppError
from app.features.base.crud import RecordNotFoundError
from app.features.product.crud.category import crud_category
from app.features.product.crud.product import crud_product
from app.features.product.models.category import Category, CategoryPublic
from app.features.product.models.product import Product, ProductPublic
from app.features.product.models.tax_rate import (
    TaxRate,
    TaxRateCreate,
    TaxRatePublic,
    TaxRatesPublic,
    TaxRateUpdate,
)
from app.features.product.services.category_guard import ensure_not_mirror
from app.features.product.services.publication import (
    customs_rate_condition,
    publication_conditions,
    weight_condition,
)
from app.features.product.services.tax_settings import (
    load_tax_codes,
    normalize_code,
    save_tax_codes,
)
from app.tasks.pricing_tasks import schedule_price_refresh

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin-tax-rates"])


class TaxRateAssignBody(BaseModel):
    """Assign (or clear) a tax rate by id."""

    tax_rate_id: uuid.UUID | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_active_tax_rate(session: SessionDep, tax_rate_id: uuid.UUID) -> TaxRate:
    rate = await session.get(TaxRate, tax_rate_id)
    if rate is None or not rate.is_active:
        raise AppError(
            code="tax_rate.not_found",
            status_code=404,
            message="Tax rate not found.",
            details={"tax_rate_id": str(tax_rate_id)},
        )
    return rate


# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------


@router.get("/tax-rates", response_model=TaxRatesPublic)
async def list_tax_rates(
    session: SessionDep,
    _current_user: CurrentSuperUser,
    territory_code: str | None = Query(
        default=None, description="Filter by territory (ex: PF)"
    ),
    valid: bool | None = Query(
        default=None, description="true → active today, false → already expired"
    ),
) -> TaxRatesPublic:
    """List tax rates with optional filters."""
    today = date.today()
    stmt = select(TaxRate).where(col(TaxRate.is_active).is_(True))

    if territory_code:
        stmt = stmt.where(TaxRate.territory_code == territory_code.upper())

    if valid is True:
        stmt = stmt.where(
            TaxRate.valid_from <= today,
            col(TaxRate.valid_until).is_(None) | (col(TaxRate.valid_until) >= today),
        )
    elif valid is False:
        stmt = stmt.where(
            col(TaxRate.valid_until).is_not(None),
            col(TaxRate.valid_until) < today,
        )

    stmt = stmt.order_by(
        col(TaxRate.territory_code).asc(), col(TaxRate.valid_from).desc()
    )
    result = await session.exec(stmt)
    rates = list(result.all())
    return TaxRatesPublic(
        data=[TaxRatePublic.model_validate(r) for r in rates],
        count=len(rates),
    )


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


@router.post(
    "/tax-rates", response_model=TaxRatePublic, status_code=status.HTTP_201_CREATED
)
async def create_tax_rate(
    payload: TaxRateCreate,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> TaxRatePublic:
    """Create a new tax rate (never modifies an existing one)."""
    code = payload.code.strip().upper()
    if not code:
        raise AppError(
            code="tax_rate.code_required",
            status_code=400,
            message="The rate code is required.",
        )
    rate = TaxRate(
        id=uuid.uuid4(),
        code=code,
        label=payload.label.strip(),
        rate_pct=payload.rate_pct,
        territory_code=payload.territory_code.strip().upper(),
        valid_from=payload.valid_from,
        valid_until=payload.valid_until,
        is_active=True,
        is_admin_active=True,
        created_by_id=current_user.id,
    )
    session.add(rate)
    await session.commit()
    await session.refresh(rate)
    logger.info(
        "Tax rate created: code=%s rate_pct=%s territory=%s created_by=%s",
        rate.code,
        rate.rate_pct,
        rate.territory_code,
        current_user.id,
    )
    # A new rate may supersede the one products resolve to: refresh list prices.
    await schedule_price_refresh(reason=f"tax_rate_created:{rate.code}")
    return TaxRatePublic.model_validate(rate)


# ---------------------------------------------------------------------------
# Update (label or valid_until only — rate_pct is immutable)
# ---------------------------------------------------------------------------


@router.put("/tax-rates/{tax_rate_id}", response_model=TaxRatePublic)
async def update_tax_rate(
    tax_rate_id: uuid.UUID,
    payload: TaxRateUpdate,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> TaxRatePublic:
    """Update label or set valid_until to close a tax rate.

    Modifying rate_pct is forbidden — create a new rate with a new valid_from instead.
    """
    rate = await _get_active_tax_rate(session, tax_rate_id)

    if payload.label is not None:
        rate.label = payload.label
    if payload.valid_until is not None:
        if payload.valid_until < rate.valid_from:
            raise AppError(
                code="tax_rate.invalid_valid_until",
                status_code=400,
                message="The end date cannot be before the start date.",
                details={
                    "tax_rate_id": str(tax_rate_id),
                    "valid_from": str(rate.valid_from),
                    "valid_until": str(payload.valid_until),
                },
            )
        rate.valid_until = payload.valid_until

    session.add(rate)
    await session.commit()
    await session.refresh(rate)
    if payload.valid_until is not None:
        # Closing a rate changes which one applies: refresh list prices.
        await schedule_price_refresh(reason=f"tax_rate_closed:{rate.code}")
    return TaxRatePublic.model_validate(rate)


# ---------------------------------------------------------------------------
# Shop choices: default rate and fees rate (stored in base, editable)
# ---------------------------------------------------------------------------


class TaxSettingsPublic(BaseModel):
    """The shop's default rate and fees rate, by code, with today's rate."""

    default_code: str
    fees_code: str
    #: The rate each code resolves to today (None: no active rate under it).
    default_rate: TaxRatePublic | None
    fees_rate: TaxRatePublic | None
    territory_code: str


class TaxSettingsUpdate(BaseModel):
    default_code: str = Field(min_length=1, max_length=50)
    fees_code: str = Field(min_length=1, max_length=50)


async def _current_rate(session: SessionDep, code: str) -> TaxRate | None:
    today = date.today()
    statement = (
        select(TaxRate)
        .where(
            TaxRate.code == code,
            TaxRate.territory_code == settings.TAX_TERRITORY_CODE,
            col(TaxRate.is_active).is_(True),
            TaxRate.valid_from <= today,
            col(TaxRate.valid_until).is_(None) | (col(TaxRate.valid_until) >= today),
        )
        .order_by(col(TaxRate.valid_from).desc())
        .limit(1)
    )
    return (await session.exec(statement)).first()


async def _tax_settings(session: SessionDep) -> TaxSettingsPublic:
    # fresh : la réponse suit toujours la base. Avec plusieurs workers, celui
    # qui répond au GET du rechargement n'est pas celui qui a reçu le PUT et
    # peut encore servir son instantané (jusqu'à VERSION_CHECK_SECONDS).
    codes = await load_tax_codes(session, fresh=True)
    default_rate = await _current_rate(session, codes.default_code)
    fees_rate = await _current_rate(session, codes.fees_code)
    return TaxSettingsPublic(
        default_code=codes.default_code,
        fees_code=codes.fees_code,
        default_rate=TaxRatePublic.model_validate(default_rate)
        if default_rate
        else None,
        fees_rate=TaxRatePublic.model_validate(fees_rate) if fees_rate else None,
        territory_code=settings.TAX_TERRITORY_CODE,
    )


@router.get("/tax-settings", response_model=TaxSettingsPublic)
async def get_tax_settings(
    session: SessionDep, _current_user: CurrentSuperUser
) -> TaxSettingsPublic:
    """Which rate applies by default, and which one taxes the fees."""
    return await _tax_settings(session)


@router.put("/tax-settings", response_model=TaxSettingsPublic)
async def update_tax_settings(
    payload: TaxSettingsUpdate,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> TaxSettingsPublic:
    """Choose the default rate and the fees rate among today's rates."""
    for field, code in (
        ("default_code", payload.default_code),
        ("fees_code", payload.fees_code),
    ):
        if await _current_rate(session, normalize_code(code)) is None:
            raise AppError(
                code="tax_rate.code_not_active",
                status_code=400,
                message="No rate is currently in force under this code.",
                details={"field": field, "code": code},
            )
    before = await load_tax_codes(session, fresh=True)
    saved = await save_tax_codes(
        session, default_code=payload.default_code, fees_code=payload.fees_code
    )
    await session.commit()
    if saved.default_code != before.default_code:
        # Products without a rate of their own now resolve to another one.
        await schedule_price_refresh(reason=f"tax_default:{saved.default_code}")
    return await _tax_settings(session)


# ---------------------------------------------------------------------------
# Assign to product
# ---------------------------------------------------------------------------


@router.put("/products/{product_id}/tax-rate", response_model=ProductPublic)
async def assign_tax_rate_to_product(
    product_id: uuid.UUID,
    payload: TaxRateAssignBody,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> ProductPublic:
    """Assign (or clear) the tax rate on a product."""
    if payload.tax_rate_id is not None:
        await _get_active_tax_rate(session, payload.tax_rate_id)

    try:
        product = await crud_product.read(session, id=product_id, user=current_user)
    except RecordNotFoundError as exc:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        ) from exc

    # Through the CRUD: its update hook re-materializes ``sale_price_cached``.
    product = await crud_product.update(
        session,
        id=product_id,
        data={"tax_rate_id": payload.tax_rate_id},
        record=product,
        user=current_user,
    )
    return ProductPublic.model_validate(product)


# ---------------------------------------------------------------------------
# Assign to category
# ---------------------------------------------------------------------------


@router.put("/categories/{category_id}/tax-rate", response_model=CategoryPublic)
async def assign_tax_rate_to_category(
    category_id: uuid.UUID,
    payload: TaxRateAssignBody,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> CategoryPublic:
    """Assign (or clear) the default tax rate on a category."""
    if payload.tax_rate_id is not None:
        await _get_active_tax_rate(session, payload.tax_rate_id)
    try:
        category = await crud_category.read(session, id=category_id, user=current_user)
    except RecordNotFoundError as exc:
        raise AppError(
            code="category.not_found",
            status_code=404,
            message="Unknown category.",
            details={"category_id": str(category_id)},
        ) from exc
    # After the 404: an unknown category is unknown, not « a mirror ».
    await ensure_not_mirror(session, category_id)

    category.default_tax_rate_id = payload.tax_rate_id
    session.add(category)
    await session.commit()
    await session.refresh(category)
    await schedule_price_refresh(reason="category_tax_rate", category_id=category_id)
    return CategoryPublic.model_validate(category)


# ---------------------------------------------------------------------------
# Customs rates (CAF price input — see product/services/publication.py)
# ---------------------------------------------------------------------------


class CustomsRateAssignBody(BaseModel):
    """Set (or clear, with null) a customs rate percentage."""

    customs_rate_pct: Decimal | None = Field(default=None, ge=0)


@router.put("/products/{product_id}/customs-rate", response_model=ProductPublic)
async def assign_customs_rate_to_product(
    product_id: uuid.UUID,
    payload: CustomsRateAssignBody,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> ProductPublic:
    """Set the product's own customs rate; null falls back to its category."""
    try:
        product = await crud_product.read(session, id=product_id, user=current_user)
    except RecordNotFoundError as exc:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        ) from exc

    # Through the CRUD: its update hook re-materializes ``sale_price_cached``.
    product = await crud_product.update(
        session,
        id=product_id,
        data={"customs_rate_pct": payload.customs_rate_pct},
        record=product,
        user=current_user,
    )
    return ProductPublic.model_validate(product)


@router.put(
    "/categories/{category_id}/customs-rate",
    response_model=CategoryPublic,
    dependencies=[Depends(module_required("customs"))],
)
async def assign_customs_rate_to_category(
    category_id: uuid.UUID,
    payload: CustomsRateAssignBody,
    session: SessionDep,
    current_user: CurrentSuperUser,
) -> CategoryPublic:
    """Set the default customs rate inherited by the category's products."""
    await ensure_not_mirror(session, category_id)
    try:
        category = await crud_category.read(session, id=category_id, user=current_user)
    except RecordNotFoundError as exc:
        raise AppError(
            code="category.not_found",
            status_code=404,
            message="Unknown category.",
            details={"category_id": str(category_id)},
        ) from exc

    category.default_customs_rate_pct = payload.customs_rate_pct
    session.add(category)
    await session.commit()
    await session.refresh(category)
    await schedule_price_refresh(
        reason="category_customs_rate", category_id=category_id
    )
    return CategoryPublic.model_validate(category)


# ---------------------------------------------------------------------------
# Publication report
# ---------------------------------------------------------------------------


class CategoryPublicationRow(BaseModel):
    """Per-category publication readiness."""

    category_id: uuid.UUID | None = None
    category_name: str | None = None
    default_customs_rate_pct: Decimal | None = None
    default_tax_rate_id: uuid.UUID | None = None
    product_count: int = 0
    blocked_count: int = 0


class PublicationReport(BaseModel):
    """How much of the enriched catalog is publishable, and what blocks the rest."""

    enriched_count: int = 0
    publishable_count: int = 0
    blocked_customs_rate_unresolved: int = 0
    blocked_weight_missing: int = 0
    categories: list[CategoryPublicationRow] = Field(default_factory=list)


@router.get("/catalog/publication-report", response_model=PublicationReport)
async def get_publication_report(
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> PublicationReport:
    """Size the pre-opening backlog: which products the storefront hides, and why.

    Counts the enriched, active catalog only — a product still waiting for Icecat
    is invisible for an unrelated reason and would drown the signal.
    """
    base_conditions = [
        col(Product.is_active).is_(True),
        col(Product.is_admin_active).is_(True),
        col(Product.is_enriched).is_(True),
    ]

    async def _count(*extra: Any) -> int:
        stmt = select(func.count()).select_from(Product).where(*base_conditions, *extra)
        return int((await session.exec(stmt)).one())

    customs_ok = customs_rate_condition()
    weight_ok = weight_condition()

    enriched_count = await _count()
    publishable_count = await _count(*publication_conditions())
    blocked_customs = await _count(~customs_ok)
    blocked_weight = await _count(~weight_ok)

    category_rows = (
        await session.exec(
            select(
                col(Product.category_id),
                func.count(),
            )
            .where(*base_conditions)
            .group_by(col(Product.category_id))
        )
    ).all()
    blocked_rows = dict(
        (
            await session.exec(
                select(col(Product.category_id), func.count())
                .where(*base_conditions)
                .where(~customs_ok | ~weight_ok)
                .group_by(col(Product.category_id))
            )
        ).all()
    )

    categories: list[CategoryPublicationRow] = []
    for category_id, product_count in category_rows:
        category = (
            await session.get(Category, category_id)
            if category_id is not None
            else None
        )
        categories.append(
            CategoryPublicationRow(
                category_id=category_id,
                category_name=category.name if category is not None else None,
                default_customs_rate_pct=(
                    category.default_customs_rate_pct if category is not None else None
                ),
                default_tax_rate_id=(
                    category.default_tax_rate_id if category is not None else None
                ),
                product_count=int(product_count),
                blocked_count=int(blocked_rows.get(category_id, 0)),
            )
        )

    categories.sort(key=lambda row: (-row.blocked_count, row.category_name or ""))

    return PublicationReport(
        enriched_count=enriched_count,
        publishable_count=publishable_count,
        blocked_customs_rate_unresolved=blocked_customs,
        blocked_weight_missing=blocked_weight,
        categories=categories,
    )
