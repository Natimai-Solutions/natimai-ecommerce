"""Admin start-up checklist: what the shop still needs before its first order.

Each item is computed from the data, never ticked by hand: it is done when
the shop is actually ready on that point. ``check`` marks a value that is
legitimate at zero only when chosen on purpose (insurance rate, customs
declaration fees). The admin confirms it with ``POST /{key}/confirm``: what was
confirmed is stored as a fingerprint of the values (``setup_confirmed.<key>``
row of ``system_settings``), so the item turns ``check`` again once they change
(another rate, another place without a fee).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter
from fastapi import status as http_status
from pydantic import BaseModel
from sqlalchemy import distinct, exists, func
from sqlalchemy.orm import aliased
from sqlmodel import col, or_, select

from app.api.deps import CurrentSuperUser, SessionDep
from app.api.routes.admin_dashboard import _count
from app.core import runtime_settings
from app.core.errors import AppError
from app.features.payment.models.payment_method import PaymentMethod
from app.features.place.models import Place
from app.features.product.models.pack import Pack
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.publication import (
    content_ready_condition,
    customs_rate_condition,
    weight_condition,
)
from app.features.product.services.sale_mode import quote_condition
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.services.import_routes import (
    import_freight_rate,
    import_route_conditions,
)
from app.features.system.legal_identity import (
    load_legal_identity,
    missing_for_invoicing,
)
from app.features.system.models.system_setting import SystemSetting
from app.features.system.modules import enabled_modules

router = APIRouter(prefix="/admin/setup-checklist", tags=["admin-dashboard"])

ItemStatus = Literal["done", "todo", "check"]


class SetupChecklistItem(BaseModel):
    #: Stable key; the admin translates the label and the hint from it.
    key: str
    status: ItemStatus
    #: How many things are missing (fields, products, places), when it counts.
    count: int = 0
    #: Admin route where the item is settled.
    to: str
    #: A ``check`` item the admin may confirm as intended (``POST /{key}/confirm``).
    confirmable: bool = False


class SetupChecklist(BaseModel):
    items: list[SetupChecklistItem]
    done: int
    total: int
    #: Every item is done (``check`` items do not block).
    ready: bool


def _is_zero(value: object) -> bool:
    try:
        return Decimal(str(value or 0)) == 0
    except InvalidOperation:
        return True


#: Prefix of a legal value never typed (``frontend/src/config/legalEntity.ts``).
_LEGAL_PLACEHOLDER = "[À COMPLÉTER"


def _filled(value: object) -> str:
    text = str(value or "").strip()
    return "" if text.startswith(_LEGAL_PLACEHOLDER) else text


def _usable_email(value: object) -> bool:
    """The storefront writes a mailto: link to it (``utils/shopContact.ts``)."""
    return bool(_filled(value))


def _usable_phone(value: object) -> bool:
    """The storefront dials its digits only: a text without any (« n/a »,
    « à venir ») gives no tel: link (``utils/shopContact.ts``)."""
    return any(char in "0123456789" for char in _filled(value))


#: Row of ``system_settings`` holding what a ``check`` item was confirmed for.
CONFIRMED_PREFIX = "setup_confirmed."


async def _confirmations(session: SessionDep) -> dict[str, str]:
    rows = (
        await session.exec(
            select(SystemSetting).where(
                col(SystemSetting.key).startswith(CONFIRMED_PREFIX)
            )
        )
    ).all()
    return {row.key.removeprefix(CONFIRMED_PREFIX): row.value for row in rows}


async def _build(
    session: SessionDep,
) -> tuple[list[SetupChecklistItem], dict[str, str]]:
    """The items, and the fingerprint of every ``check`` item's values."""
    items: list[SetupChecklistItem] = []
    fingerprints: dict[str, str] = {}

    # Legal identity: printed on every invoice, refused when incomplete.
    identity = await load_legal_identity(session)
    missing_legal = missing_for_invoicing(identity)
    items.append(
        SetupChecklistItem(
            key="legal_identity",
            status="todo" if missing_legal else "done",
            count=len(missing_legal),
            to="/system-settings?category=legal",
        )
    )

    # Where the alerts go (manual payments, failures, amount mismatches).
    support_email = str(await runtime_settings.get("email_support", session) or "")
    items.append(
        SetupChecklistItem(
            key="support_email",
            status="done" if support_email.strip() else "todo",
            to="/system-settings?category=notifications",
        )
    )

    # At least one way to pay.
    active_methods = await _count(
        session,
        PaymentMethod,
        col(PaymentMethod.is_active).is_(True),
        col(PaymentMethod.is_admin_active).is_(True),
    )
    items.append(
        SetupChecklistItem(
            key="payment_methods",
            status="done" if active_methods else "todo",
            to="/payment-eligibility",
        )
    )

    # The catalogue, as the storefront sees it (publication.py): a product
    # with content (enriched, manual, or published as it stands) and not a
    # draft. The customs rate and the weight only block an imported product.
    catalogue = [
        col(Product.is_active).is_(True),
        col(Product.is_admin_active).is_(True),
        col(Product.is_draft).is_(False),
        content_ready_condition(),
    ]
    imported = [*catalogue, col(Product.pricing_mode) == PricingMode.IMPORT.value]
    with_content = await _count(session, Product, *catalogue)
    blocked_customs = await _count(
        session, Product, *imported, ~customs_rate_condition()
    )
    blocked_weight = await _count(session, Product, *imported, ~weight_condition())
    items.append(
        SetupChecklistItem(
            key="catalogue",
            status="done" if with_content else "todo",
            count=with_content,
            to="/products",
        )
    )
    items.append(
        SetupChecklistItem(
            key="customs_rates",
            status="todo" if blocked_customs else "done",
            count=blocked_customs,
            to="/customs-rates",
        )
    )
    items.append(
        SetupChecklistItem(
            key="weights",
            status="todo" if blocked_weight else "done",
            count=blocked_weight,
            to="/products",
        )
    )

    # The import freight is priced on the routes carrying a service level:
    # with none, an imported article's price holds no freight at all, and the
    # checkout skips the import leg as « already in the price » — the freight
    # was billed nowhere, without a word (review of 17/11/2026).
    import_route_on = import_route_conditions()
    imported_count = await _count(session, Product, *imported)
    import_routes_count = await _count(session, ShippingRoute, *import_route_on)
    items.append(
        SetupChecklistItem(
            key="import_routes",
            status="todo" if imported_count and not import_routes_count else "done",
            to="/logistics-routes",
        )
    )
    # A route into customs without a mode was billed nowhere (neither in the
    # price nor at checkout); saving one is refused now, those saved before
    # are listed here (decision of 18/11/2026).
    customs_place_ids = select(col(Place.id)).where(
        col(Place.customs_clearance).is_(True)
    )
    modeless_into_customs = await _count(
        session,
        ShippingRoute,
        col(ShippingRoute.is_active).is_(True),
        col(ShippingRoute.service_level).is_(None),
        col(ShippingRoute.is_to_customer).is_(False),
        col(ShippingRoute.to_place_id).in_(customs_place_ids),
    )
    items.append(
        SetupChecklistItem(
            key="import_routes_mode",
            status="todo" if modeless_into_customs else "done",
            count=modeless_into_customs,
            to="/logistics-routes",
        )
    )
    # Its fixed cost (the forwarder's fee per shipment) is spread per kg over
    # the weight of a departure at its threshold; without that weight it is
    # billed nowhere (decision of 18/11/2026).
    unspread_fixed = await _count(
        session,
        ShippingRoute,
        *import_route_on,
        col(ShippingRoute.base_price) > 0,
        or_(
            col(ShippingRoute.import_fixed_basis_kg).is_(None),
            col(ShippingRoute.import_fixed_basis_kg) <= 0,
        ),
    )
    items.append(
        SetupChecklistItem(
            key="import_fixed_cost",
            status="todo" if unspread_fixed else "done",
            count=unspread_fixed,
            to="/logistics-routes",
        )
    )

    # An import route with no freight at all (neither a price per kg nor a
    # spread fixed cost), or saved with a tariff the unit price does not read
    # (weight bands, free threshold: refused now), prices the imported
    # articles freight free.
    without_freight = sum(
        1
        for route in (
            await session.exec(select(ShippingRoute).where(*import_route_on))
        ).all()
        if import_freight_rate(route) <= 0
        or route.weight_bands
        or route.free_shipping_threshold is not None
    )
    items.append(
        SetupChecklistItem(
            key="import_freight_rate",
            status="todo" if without_freight else "done",
            count=without_freight,
            to="/logistics-routes",
        )
    )

    # Articles sold on quote (or configurations, which may need one) while
    # the quotes are off: the storefront offers « Contact us » instead, by
    # messaging, else the contact e-mail, else the contact phone. With none
    # of them, the page has no action at all.
    modules = await enabled_modules(session)
    contact_channel = (
        modules.get("quotes", False)
        or modules.get("messaging", False)
        or _usable_email(identity.get("legal_contact_email"))
        or _usable_phone(identity.get("legal_contact_phone"))
    )
    unreachable = 0
    if not contact_channel:
        # Storefront entries: a parent counts once, whether it is on quote
        # itself or only one of its variants is (the page of that variant
        # offers « Contact us » too).
        entry = func.coalesce(col(Product.parent_product_id), col(Product.id))
        listed_parent = aliased(Product, name="listed_parent")
        parent_listed = or_(
            col(Product.parent_product_id).is_(None),
            exists().where(
                col(listed_parent.id) == col(Product.parent_product_id),
                col(listed_parent.is_active).is_(True),
                col(listed_parent.is_admin_active).is_(True),
                col(listed_parent.is_draft).is_(False),
            ),
        )
        on_quote_entries = (
            await session.exec(
                select(func.count(distinct(entry))).where(
                    *catalogue, parent_listed, quote_condition()
                )
            )
        ).one()
        unreachable = int(on_quote_entries) + await _count(
            session, Pack, col(Pack.is_published).is_(True)
        )
    items.append(
        SetupChecklistItem(
            key="quote_contact",
            status="todo" if unreachable else "done",
            count=unreachable,
            to="/system-settings?category=legal",
        )
    )

    # Zero is legitimate here only when chosen on purpose.
    insurance = await runtime_settings.get("insurance_rate_pct", session)
    fingerprints["insurance_rate"] = f"rate={insurance or 0}"
    items.append(
        SetupChecklistItem(
            key="insurance_rate",
            status="check" if _is_zero(insurance) else "done",
            to="/system-settings?category=pricing",
        )
    )
    unpriced_ids = sorted(
        str(place_id)
        for place_id in (
            await session.exec(
                select(Place.id).where(
                    col(Place.is_active).is_(True),
                    col(Place.customs_clearance).is_(True),
                    col(Place.customs_declaration_fee).is_(None),
                )
            )
        ).all()
    )
    unpriced_clearance = len(unpriced_ids)
    fingerprints["customs_declaration_fees"] = "places=" + ",".join(unpriced_ids)
    items.append(
        SetupChecklistItem(
            key="customs_declaration_fees",
            status="check" if unpriced_clearance else "done",
            count=unpriced_clearance,
            to="/logistics-routes?view=places",
        )
    )

    return items, fingerprints


async def _checklist(session: SessionDep) -> SetupChecklist:
    items, fingerprints = await _build(session)
    confirmed = await _confirmations(session)
    for item in items:
        if item.status != "check":
            continue
        if confirmed.get(item.key) == fingerprints[item.key]:
            item.status = "done"
        else:
            item.confirmable = True
    done = sum(1 for item in items if item.status == "done")
    return SetupChecklist(
        items=items,
        done=done,
        total=len(items),
        ready=all(item.status != "todo" for item in items),
    )


@router.get("", response_model=SetupChecklist)
async def get_setup_checklist(
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> SetupChecklist:
    """The start-up checklist, computed from the current data."""
    return await _checklist(session)


@router.post("/{key}/confirm", response_model=SetupChecklist)
async def confirm_setup_item(
    key: str,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> SetupChecklist:
    """Mark a ``check`` item as intended, for its current values only."""
    items, fingerprints = await _build(session)
    item = next((entry for entry in items if entry.key == key), None)
    if item is None or item.status != "check":
        raise AppError(
            code="setup_checklist.not_confirmable",
            status_code=http_status.HTTP_409_CONFLICT,
            message="This item cannot be confirmed.",
            details={"key": key},
        )
    row_key = CONFIRMED_PREFIX + key
    row = (
        await session.exec(select(SystemSetting).where(SystemSetting.key == row_key))
    ).first()
    if row is None:
        row = SystemSetting(key=row_key, value="")
    row.value = fingerprints[key]
    session.add(row)
    await session.commit()
    return await _checklist(session)
