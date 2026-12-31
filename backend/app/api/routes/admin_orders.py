"""Admin-facing client-order endpoints (superuser only).

Provides a list + rich detail view of customer orders for back-office use
(the payment-validation screen links here). The default CRUD `OrderPublic`
lacks client names, status names, lines and payments, so this module assembles
an enriched view.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlmodel import col, or_, select

from app.api.deps import (
    CurrentAccountant,
    CurrentOrderReader,
    CurrentPreparer,
    CurrentSuperUser,
    SessionDep,
)
from app.api.pagination import Pagination, fetch_page, pagination, sorting
from app.api.routes.admin_payments import ReceiptResult, receipt_result
from app.core.datetimes import as_utc
from app.core.errors import AppError
from app.core.i18n import request_locale
from app.features.base.crud import RecordNotFoundError
from app.features.base.page import Page
from app.features.departure.crud import DEAD_ORDER_STATUSES
from app.features.order.crud.order_crud import crud_order
from app.features.order.crud.order_line_crud import crud_order_line
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.fulfillment import supplier_quantity
from app.features.order.services.status import (
    ALL_ORDER_STATUSES,
    SUPPLIER_PURCHASE_STATUSES,
    OrderStatusTransitionError,
    set_order_status,
)
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_receipt import PaymentReceiptPublic
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.models.refund import Refund
from app.features.payment.providers import provider_supports_in_app_refund
from app.features.payment.providers.manual import MANUAL_STATUS_AWAITING_VALIDATION
from app.features.payment.services.deposit import PLAN_DEPOSIT, balance_amount
from app.features.payment.services.document_payment import DOCUMENT_PROVIDER_CODES
from app.features.payment.services.pending_validation import awaits_admin_decision
from app.features.payment.services.receipts import (
    next_part_due,
    order_payment_summary,
    received_by_payment,
    record_counter_payment,
)
from app.features.product.models.product import Product
from app.features.product.models.tax_rate import TaxRate
from app.features.product.services.margin import compute_margin, line_unit_cost
from app.features.product.services.pack_discounts import snapshot_name
from app.features.product.services.pricing import PricingContext
from app.features.shipping.services.import_routes import import_mode_labels
from app.features.user.models.user import User
from app.handlers.order import request_balance
from app.utils.csv_export import csv_amount, csv_response

router = APIRouter(prefix="/admin/orders", tags=["admin-order"])

#: Column titles of the CSV exports: a document, so in the language of the
#: administrator who downloads it (``Accept-Language``).
_ORDERS_CSV_HEADERS: dict[str, list[str]] = {
    "en": [
        "Number",
        "Date",
        "Customer",
        "E-mail",
        "Status",
        "Departure",
        "Currency",
        "Total",
    ],
    "fr": [
        "Numéro",
        "Date",
        "Client",
        "E-mail",
        "Statut",
        "Départ",
        "Devise",
        "Total",
    ],
}
_SKU_SUMMARY_CSV_HEADERS: dict[str, list[str]] = {
    "en": [
        "Supplier",
        "Supplier SKU",
        "Manufacturer ref.",
        "Product",
        "Quantity",
        "Orders",
        "Unit cost",
        "Cost currency",
        "Unit weight (kg)",
        "Total weight (kg)",
    ],
    "fr": [
        "Fournisseur",
        "SKU fournisseur",
        "Réf. fabricant",
        "Produit",
        "Quantité",
        "Commandes",
        "Coût unitaire",
        "Devise coût",
        "Poids unitaire (kg)",
        "Poids total (kg)",
    ],
}


def _csv_headers(titles: dict[str, list[str]]) -> list[str]:
    return titles.get(request_locale(), titles["en"])


class AdminOrderListItem(BaseModel):
    """Represents an admin order list row."""

    order_id: uuid.UUID
    order_number: str | None = None
    created_at: datetime | None = None
    user_id: uuid.UUID
    user_name: str | None = None
    user_email: str | None = None
    status: str | None = None
    total_amount: float
    currency: str | None = None
    grouped_departure_id: uuid.UUID | None = None


class AdminOrdersPage(Page[AdminOrderListItem]):
    """One page of the order list and the number of orders the filters match."""


#: Columns the list may be sorted on (``sort_by``); anything else is refused.
ORDER_SORTS: dict[str, Any] = {
    "created_at": Order.created_at,
    "order_number": Order.order_number,
    "total_amount": Order.total_amount,
}

#: The list's ``sort_by`` / ``descending``: most recent first by default.
order_sorting = sorting(ORDER_SORTS, default="created_at", tiebreak=col(Order.id))


class SkuSummaryRow(BaseModel):
    """One supplier SKU aggregated over the filtered orders (= purchase order line)."""

    product_id: uuid.UUID
    supplier_name: str | None = None
    supplier_sku: str | None = None
    vendor_part_number: str | None = None
    product_name: str
    #: Units to buy: those of the paid orders still standing.
    quantity: int
    orders_count: int
    #: Units of the orders not paid yet, for information: never in
    #: ``quantity``, nor in the CSV sent to the supplier.
    unpaid_quantity: int = 0
    unit_cost: float | None = None
    cost_currency: str | None = None
    unit_weight_kg: float | None = None
    total_weight_kg: float | None = None


class AdminOrderLineItem(BaseModel):
    """Represents an order line in the admin detail view."""

    product_id: uuid.UUID
    product_name: str | None = None
    quantity: int
    unit_price: float
    line_total: float
    #: Tax of the line (its snapshotted rate) and the line excl. tax.
    tax_rate_pct: float | None = None
    line_total_excl_tax: float | None = None
    #: Cost price of one unit at order time; None = cost unknown.
    unit_cost: float | None = None
    line_cost: float | None = None
    line_margin: float | None = None
    #: Margin / line excl. tax (taux de marque).
    margin_pct: float | None = None
    #: Import mode the customer paid for (ship by it) and its label; None =
    #: no import leg on the line.
    import_service_level: str | None = None
    import_mode_label: str | None = None


class OrderMarginSummary(BaseModel):
    """Gross margin on the goods of an order (fees and shipping excluded)."""

    goods_excl_tax: float
    goods_cost: float
    margin: float
    margin_pct: float | None = None
    #: False when a line has no known cost: the figures cover the others only.
    complete: bool = True
    lines_without_cost: int = 0


# Payment status names from which a refund can still be issued.
_REFUNDABLE_PAYMENT_STATUSES = {"Completed", "PartiallyRefunded"}


class AdminOrderPaymentItem(BaseModel):
    """Represents a payment attached to an order in the admin detail view."""

    payment_id: uuid.UUID
    provider_code: str | None = None
    provider_reference: str | None = None
    amount: float
    currency: str
    status: str | None = None
    kind: str = "full"
    created_at: datetime | None = None
    # True when the admin UI may initiate a refund: the provider supports an
    # in-app refund (card / PayZen) and the payment is in a refundable state.
    can_refund: bool = False
    #: Refunds recorded but still to be done at the provider (PayZen back
    #: office); the admin confirms them from the order.
    pending_refund_amount: float = 0.0
    #: Σ of the instalments received so far on a pending manual payment.
    received_amount: float = 0.0
    #: The admin can record instalments on it (pending manual payment).
    accepts_receipts: bool = False
    #: Validated on a document (purchase order) rather than by receipts.
    is_document: bool = False
    #: Waits for an admin decision (approve / collect, or reject), as listed
    #: in « Validation paiements ».
    awaiting_validation: bool = False


class AdminOrderPackDiscount(BaseModel):
    """A configuration bought whole and what it took off (lot D2)."""

    pack_id: uuid.UUID | None = None
    name: str
    times: int = 1
    discount_pct: float = 0.0
    amount: float = 0.0


def _pack_discounts(order: Order) -> list[AdminOrderPackDiscount]:
    """The configurations frozen on the order, named in the request's language."""
    lang = request_locale()
    out: list[AdminOrderPackDiscount] = []
    for entry in getattr(order, "pack_discounts", None) or []:
        out.append(
            AdminOrderPackDiscount(
                pack_id=entry.get("pack_id"),
                name=snapshot_name(entry, lang),
                times=int(entry.get("times") or 1),
                discount_pct=float(entry.get("discount_pct") or 0),
                amount=float(entry.get("amount") or 0),
            )
        )
    return out


class AdminOrderDetail(BaseModel):
    """Represents the enriched admin order detail."""

    order_id: uuid.UUID
    order_number: str | None = None
    created_at: datetime | None = None
    user_id: uuid.UUID
    user_name: str | None = None
    user_email: str | None = None
    status: str | None = None
    subtotal_amount: float
    shipping_fee_amount: float
    payment_fee_amount: float
    total_fees_amount: float
    discount_code: str | None = None
    #: Total discount: the promo code's part plus the configurations' part.
    discount_amount: float = 0.0
    pack_discount_amount: float = 0.0
    pack_discounts: list[AdminOrderPackDiscount] = Field(default_factory=list)
    total_amount: float
    #: Currency of every amount of the order (frozen at checkout).
    currency: str | None = None
    shipping_address: str | None = None
    #: Who receives the parcel and their phone, frozen at checkout (orders
    #: placed before 18/11/2026 carry them inside ``shipping_address``).
    shipping_recipient: str | None = None
    shipping_phone: str | None = None
    #: Billing identity chosen at checkout (None: billed at the shipping address).
    billing_name: str | None = None
    billing_address: str | None = None
    billing_tax_id: str | None = None
    delivery_type: str | None = None
    grouped_departure_id: uuid.UUID | None = None
    notes: str | None = None
    # Deposit order (« acompte ») : plan, amounts and where the balance stands.
    payment_plan: str = "full"
    deposit_amount: float = 0.0
    deposit_fee_amount: float = 0.0
    balance_amount: float = 0.0
    balance_requested_at: datetime | None = None
    balance_paid_at: datetime | None = None
    lines: list[AdminOrderLineItem]
    #: Gross margin on the goods (None: no line has a known cost).
    margin: OrderMarginSummary | None = None
    payments: list[AdminOrderPaymentItem]
    #: Money in (settled payments + instalments − refunds) and what is left.
    amount_paid: float = 0.0
    amount_due: float = 0.0
    #: Every instalment received on the order's manual payments, oldest first.
    receipts: list[PaymentReceiptPublic] = []
    #: The part payable now (full / deposit / balance) and what is left of it:
    #: the default amount of « Enregistrer un encaissement ».
    next_part_kind: str | None = None
    next_part_due: float = 0.0


def _order_filters(
    statement: Any,
    *,
    departure_id: uuid.UUID | None,
    unassigned: bool,
    status: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
    q: str | None = None,
) -> Any:
    """Shared WHERE clause of the list, the CSV export and the SKU summary.

    ``q`` searches the order number and the customer's name or e-mail.

    ``departure_id`` and ``unassigned`` are the two ways to work a grouped
    departure (its orders, or the orders still to attach); the dates cover
    the manual mode (« export d'une période ») when no departure is used.
    """
    if departure_id is not None:
        statement = statement.where(Order.grouped_departure_id == departure_id)
    if unassigned:
        statement = statement.where(col(Order.grouped_departure_id).is_(None))
    if status:
        statement = statement.where(
            col(Order.order_status_id).in_(
                select(OrderStatus.id).where(OrderStatus.name == status)
            )
        )
    if date_from is not None:
        statement = statement.where(col(Order.created_at) >= as_utc(date_from))
    if date_to is not None:
        statement = statement.where(col(Order.created_at) <= as_utc(date_to))
    if q and q.strip():
        like = f"%{q.strip()}%"
        statement = statement.where(
            or_(
                col(Order.order_number).ilike(like),
                col(Order.user_id).in_(
                    select(User.id).where(
                        or_(
                            col(User.email).ilike(like), col(User.full_name).ilike(like)
                        )
                    )
                ),
            )
        )
    return statement


async def _list_items(
    session: SessionDep, orders: list[Order]
) -> list[AdminOrderListItem]:
    """``orders`` as list rows, with their customer's and status's names."""
    user_ids = {o.user_id for o in orders}
    status_ids = {o.order_status_id for o in orders if o.order_status_id}

    users_by_id: dict[uuid.UUID, User] = {}
    if user_ids:
        users_res = await session.exec(select(User).where(col(User.id).in_(user_ids)))
        users_by_id = {u.id: u for u in users_res.all()}

    status_by_id: dict[uuid.UUID, str] = {}
    if status_ids:
        statuses_res = await session.exec(
            select(OrderStatus).where(col(OrderStatus.id).in_(status_ids))
        )
        status_by_id = {s.id: s.name for s in statuses_res.all()}

    items: list[AdminOrderListItem] = []
    for o in orders:
        user = users_by_id.get(o.user_id)
        items.append(
            AdminOrderListItem(
                order_id=o.id,
                order_number=o.order_number,
                created_at=o.created_at,
                user_id=o.user_id,
                user_name=user.full_name if user else None,
                user_email=user.email if user else None,
                status=status_by_id.get(o.order_status_id),
                total_amount=float(o.total_amount),
                currency=o.currency,
                grouped_departure_id=o.grouped_departure_id,
            )
        )
    return items


async def _list_order_rows(
    session: SessionDep,
    *,
    departure_id: uuid.UUID | None,
    unassigned: bool,
    status: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
    q: str | None = None,
) -> list[AdminOrderListItem]:
    """Every order the filters match, in the list's default order (the CSV
    export)."""
    statement = _order_filters(
        select(Order),
        departure_id=departure_id,
        unassigned=unassigned,
        status=status,
        date_from=date_from,
        date_to=date_to,
        q=q,
    ).order_by(*order_sorting())
    return await _list_items(session, list((await session.exec(statement)).all()))


# Query parameters shared by the three filtered endpoints.
_DepartureQ = Query(
    default=None, description="Orders attached to this grouped departure"
)
_UnassignedQ = Query(default=False, description="Orders without a grouped departure")
_StatusQ = Query(default=None, description="Name of the order status (e.g. Paid)")
_FromQ = Query(default=None, description="Orders created from this date onwards")
_ToQ = Query(default=None, description="Orders created up to this date")
_SearchQ = Query(
    default=None,
    max_length=120,
    description="Order number, customer name or e-mail (contains)",
)


@router.get("", response_model=AdminOrdersPage)
async def list_orders(
    session: SessionDep,
    _admin: CurrentOrderReader,
    page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
    order: Annotated[list[Any], Depends(order_sorting)],
    departure_id: uuid.UUID | None = _DepartureQ,
    unassigned: bool = _UnassignedQ,
    status: str | None = _StatusQ,
    date_from: datetime | None = _FromQ,
    date_to: datetime | None = _ToQ,
    q: str | None = _SearchQ,
) -> AdminOrdersPage:
    """One page of the customer orders with client and status names, and the
    number of orders the filters match (most recent first by default)."""
    statement = _order_filters(
        select(Order),
        departure_id=departure_id,
        unassigned=unassigned,
        status=status,
        date_from=date_from,
        date_to=date_to,
        q=q,
    )
    orders, count = await fetch_page(session, statement, page, order)
    return AdminOrdersPage(data=await _list_items(session, orders), count=count)


@router.get("/export.csv")
async def export_orders_csv(
    session: SessionDep,
    # The same columns as the list every team role reads (no cost, no margin).
    _admin: CurrentOrderReader,
    departure_id: uuid.UUID | None = _DepartureQ,
    unassigned: bool = _UnassignedQ,
    status: str | None = _StatusQ,
    date_from: datetime | None = _FromQ,
    date_to: datetime | None = _ToQ,
    q: str | None = _SearchQ,
) -> Response:
    """Raw export of the filtered orders (one row per order)."""
    rows = await _list_order_rows(
        session,
        departure_id=departure_id,
        unassigned=unassigned,
        status=status,
        date_from=date_from,
        date_to=date_to,
        q=q,
    )
    return csv_response(
        _csv_headers(_ORDERS_CSV_HEADERS),
        (
            [
                r.order_number or str(r.order_id),
                r.created_at.date().isoformat() if r.created_at else "",
                r.user_name or "",
                r.user_email or "",
                r.status or "",
                str(r.grouped_departure_id) if r.grouped_departure_id else "",
                r.currency or "",
                csv_amount(r.total_amount),
            ]
            for r in rows
        ),
        filename="commandes.csv",
    )


@dataclass
class _SkuLine:
    """The fields of an order line ``supplier_quantity`` reads."""

    quantity: int
    notes: str | None


@dataclass
class _SkuAccumulator:
    """One product of the purchase order, summed over the filtered lines."""

    supplier: str | None
    sku: str | None
    vpn: str | None
    name: str
    weight: float | None
    quantity: int = 0
    unpaid_quantity: int = 0
    orders: set[uuid.UUID] = field(default_factory=set)
    costs: list[Decimal] = field(default_factory=list)
    currency: str | None = None


async def _sku_summary_rows(
    session: SessionDep,
    *,
    departure_id: uuid.UUID | None,
    unassigned: bool,
    status: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> list[SkuSummaryRow]:
    """Order lines of the filtered orders aggregated per product = the supplier
    purchase order (quantity, cost snapshot, weight) — item B9 of the spec.

    Only the units the supplier has to provide count (``supplier_quantity``):
    the units the checkout served from the shop's own stock are not ordered
    again, a line served entirely from it is left out (and its order is not
    counted for that product). The split is read from each line's notes, so
    the aggregation is done here rather than in SQL.

    Only the paid orders are bought (``SUPPLIER_PURCHASE_STATUSES``, the set
    the close and the goods receipt read): the units of the unpaid ones are
    counted apart (``unpaid_quantity``), a cancelled or refunded order not at
    all. A product with unpaid units only has a row of quantity 0.
    """
    statement = (
        _order_filters(
            # sqlalchemy.select: sqlmodel's typed select stops at four columns,
            # so it runs on the session's connection (same transaction).
            sa_select(
                col(Product.id),
                col(Product.supplier_name),
                col(Product.supplier_sku),
                col(Product.vendor_part_number),
                col(Product.name),
                col(Product.weight),
                col(OrderLine.order_id),
                col(OrderLine.quantity),
                col(OrderLine.notes),
                col(OrderLine.cost_amount_snapshot),
                col(OrderLine.cost_currency_snapshot),
                col(OrderStatus.name),
            )
            .join(OrderLine, col(OrderLine.product_id) == col(Product.id))
            .join(Order, col(Order.id) == col(OrderLine.order_id))
            .outerjoin(OrderStatus, col(OrderStatus.id) == col(Order.order_status_id))
            # A service article is bought from no supplier.
            .where(
                col(Order.is_active).is_(True),
                col(OrderLine.is_active).is_(True),
                col(Product.is_service).is_(False),
                or_(
                    col(OrderStatus.name).is_(None),
                    col(OrderStatus.name).not_in(DEAD_ORDER_STATUSES),
                ),
            ),
            departure_id=departure_id,
            unassigned=unassigned,
            status=status,
            date_from=date_from,
            date_to=date_to,
        )
        # Products in purchase-order order; first appearance fixes the row order.
        .order_by(Product.supplier_name, Product.supplier_sku, Product.name, Product.id)
    )
    connection = await session.connection()
    rows = (await connection.execute(statement)).all()
    groups: dict[uuid.UUID, _SkuAccumulator] = {}
    for (
        pid,
        supplier,
        sku,
        vpn,
        name,
        weight,
        order_id,
        line_qty,
        notes,
        cost,
        currency,
        status_name,
    ) in rows:
        quantity = supplier_quantity(_SkuLine(int(line_qty or 0), notes))
        if quantity <= 0:
            continue
        acc = groups.get(pid)
        if acc is None:
            acc = groups[pid] = _SkuAccumulator(
                supplier=supplier, sku=sku, vpn=vpn, name=name, weight=weight
            )
        if status_name not in SUPPLIER_PURCHASE_STATUSES:
            acc.unpaid_quantity += quantity
            continue
        acc.quantity += quantity
        acc.orders.add(order_id)
        if cost is not None:
            acc.costs.append(Decimal(str(cost)))
        if currency is not None and (acc.currency is None or currency > acc.currency):
            acc.currency = currency
    summary: list[SkuSummaryRow] = []
    for pid, acc in groups.items():
        unit_cost = sum(acc.costs) / len(acc.costs) if acc.costs else None
        summary.append(
            SkuSummaryRow(
                product_id=pid,
                supplier_name=acc.supplier,
                supplier_sku=acc.sku,
                vendor_part_number=acc.vpn,
                product_name=acc.name,
                quantity=acc.quantity,
                orders_count=len(acc.orders),
                unpaid_quantity=acc.unpaid_quantity,
                unit_cost=float(unit_cost) if unit_cost is not None else None,
                cost_currency=acc.currency,
                unit_weight_kg=acc.weight,
                total_weight_kg=(
                    round(acc.weight * acc.quantity, 3) if acc.weight else None
                ),
            )
        )
    return summary


@router.get("/sku-summary", response_model=list[SkuSummaryRow])
async def sku_summary(
    session: SessionDep,
    _admin: CurrentPreparer,
    departure_id: uuid.UUID | None = _DepartureQ,
    unassigned: bool = _UnassignedQ,
    status: str | None = _StatusQ,
    date_from: datetime | None = _FromQ,
    date_to: datetime | None = _ToQ,
) -> list[SkuSummaryRow]:
    """Filtered orders aggregated by supplier × SKU (the purchase order).
    The preparer (§4) reads the quantities, not the purchase costs."""
    rows = await _sku_summary_rows(
        session,
        departure_id=departure_id,
        unassigned=unassigned,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    return rows if _admin.is_superuser else _without_costs(rows)


def _without_costs(rows: list[SkuSummaryRow]) -> list[SkuSummaryRow]:
    return [
        r.model_copy(update={"unit_cost": None, "cost_currency": None}) for r in rows
    ]


@router.get("/sku-summary.csv")
async def sku_summary_csv(
    session: SessionDep,
    _admin: CurrentPreparer,
    departure_id: uuid.UUID | None = _DepartureQ,
    unassigned: bool = _UnassignedQ,
    status: str | None = _StatusQ,
    date_from: datetime | None = _FromQ,
    date_to: datetime | None = _ToQ,
) -> Response:
    """The lines to buy of ``/sku-summary``, as a downloadable CSV."""
    rows = await _sku_summary_rows(
        session,
        departure_id=departure_id,
        unassigned=unassigned,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    if not _admin.is_superuser:
        rows = _without_costs(rows)
    return csv_response(
        _csv_headers(_SKU_SUMMARY_CSV_HEADERS),
        (
            [
                r.supplier_name or "",
                r.supplier_sku or "",
                r.vendor_part_number or "",
                r.product_name,
                r.quantity,
                r.orders_count,
                csv_amount(r.unit_cost),
                r.cost_currency or "",
                r.unit_weight_kg if r.unit_weight_kg is not None else "",
                r.total_weight_kg if r.total_weight_kg is not None else "",
            ]
            for r in rows
            # Only unpaid units: nothing to buy yet.
            if r.quantity > 0
        ),
        filename="bon-de-commande-par-sku.csv",
    )


class OrderStatusChangeRequest(BaseModel):
    """Represents order status change request."""

    status: str
    reason: str | None = None


class OrderStatusChangeResponse(BaseModel):
    """Represents order status change response."""

    order_id: uuid.UUID
    status: str
    changed: bool


@router.get("/statuses", response_model=list[str])
async def list_order_statuses(_admin: CurrentOrderReader) -> list[str]:
    """Every order status name, payment ones first then the fulfilment steps."""
    return list(ALL_ORDER_STATUSES)


@router.post("/{order_id}/status", response_model=OrderStatusChangeResponse)
async def change_order_status(
    order_id: uuid.UUID,
    body: OrderStatusChangeRequest,
    session: SessionDep,
    admin: CurrentSuperUser,
) -> OrderStatusChangeResponse:
    """Move one order to a status by hand (the bulk path is the departure)."""
    if body.status not in ALL_ORDER_STATUSES:
        raise AppError(
            code="order.status.unknown",
            status_code=400,
            message="Unknown status.",
            details={"status": body.status, "known": list(ALL_ORDER_STATUSES)},
        )
    order = await session.get(Order, order_id)
    if order is None:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    try:
        changed = await set_order_status(
            session,
            order=order,
            status_name=body.status,
            changed_by_id=admin.id,
            reason=body.reason,
        )
    except OrderStatusTransitionError as exc:
        await session.rollback()
        raise AppError(
            code="order.status.transition_refused",
            status_code=409,
            message=(
                "This order is cancelled or refunded: its status can no longer change."
                if exc.old in ("Cancelled", "Refunded")
                else "This order is already paid or shipped: it cannot go back "
                "to awaiting payment."
            ),
            details={"from": exc.old, "to": exc.new},
        ) from exc
    await session.commit()
    return OrderStatusChangeResponse(
        order_id=order_id, status=body.status, changed=changed
    )


@router.get("/{order_id}", response_model=AdminOrderDetail)
async def get_order_detail(
    order_id: uuid.UUID,
    session: SessionDep,
    _admin: CurrentOrderReader,
) -> AdminOrderDetail:
    """Return the enriched detail of one order: client, status, lines, payments."""
    # Lot ROLE: the team reads the order, not its purchase costs nor margins.
    sees_costs = bool(getattr(_admin, "is_superuser", False))
    try:
        order = await crud_order.read(session, id=order_id)
    except RecordNotFoundError as exc:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        ) from exc

    # Client
    user_result = await session.exec(select(User).where(col(User.id) == order.user_id))
    user = user_result.first()

    # Status name
    status_name: str | None = None
    if order.order_status_id:
        status_result = await session.exec(
            select(OrderStatus).where(col(OrderStatus.id) == order.order_status_id)
        )
        status_record = status_result.first()
        status_name = status_record.name if status_record else None

    # Lines (+ product names)
    lines = await crud_order_line.get_by_order(session, order_id)
    product_ids = {line.product_id for line in lines}
    products_by_id: dict[uuid.UUID, Product] = {}
    if product_ids:
        products_res = await session.exec(
            select(Product).where(col(Product.id).in_(product_ids))
        )
        products_by_id = {p.id: p for p in products_res.all()}

    tax_ids = {line.tax_rate_id for line in lines if line.tax_rate_id}
    tax_pct_by_id: dict[uuid.UUID, Decimal] = {}
    if tax_ids:
        tax_res = await session.exec(
            select(TaxRate).where(col(TaxRate.id).in_(tax_ids))
        )
        tax_pct_by_id = {r.id: Decimal(r.rate_pct) for r in tax_res.all()}

    # Same commission as the product margin (grossed into the price).
    try:
        commission_pct: Decimal | None = (
            await PricingContext.for_session(session)
        ).payment_commission_pct
    except Exception:  # noqa: BLE001 - a missing parameter never hides an order
        commission_pct = None

    mode_labels = await import_mode_labels(
        session, (line.import_service_level for line in lines)
    )
    line_items: list[AdminOrderLineItem] = []
    margin_totals = {"excl": Decimal("0"), "cost": Decimal("0"), "fees": Decimal("0")}
    lines_without_cost = 0
    for line in lines:
        total = line.unit_price * line.quantity - line.discount_amount
        tax_pct = tax_pct_by_id.get(line.tax_rate_id) if line.tax_rate_id else None
        unit_cost = line_unit_cost(line)
        figures = compute_margin(
            price_incl_tax=total,
            tax_rate_pct=tax_pct,
            unit_cost=unit_cost * line.quantity if unit_cost is not None else None,
            commission_pct=commission_pct,
        )
        if figures is None:
            lines_without_cost += 1
        else:
            margin_totals["excl"] += figures.price_excl_tax
            margin_totals["cost"] += figures.unit_cost
            margin_totals["fees"] += figures.commission_amount
        line_items.append(
            AdminOrderLineItem(
                product_id=line.product_id,
                product_name=(
                    products_by_id[line.product_id].name
                    if line.product_id in products_by_id
                    else None
                ),
                quantity=line.quantity,
                unit_price=float(line.unit_price),
                line_total=float(total),
                tax_rate_pct=float(tax_pct) if tax_pct is not None else None,
                line_total_excl_tax=(
                    float(figures.price_excl_tax) if figures is not None else None
                ),
                unit_cost=(
                    float(unit_cost) if sees_costs and unit_cost is not None else None
                ),
                line_cost=(
                    float(figures.unit_cost)
                    if sees_costs and figures is not None
                    else None
                ),
                line_margin=(
                    float(figures.margin_amount)
                    if sees_costs and figures is not None
                    else None
                ),
                margin_pct=(
                    float(figures.margin_pct)
                    if sees_costs
                    and figures is not None
                    and figures.margin_pct is not None
                    else None
                ),
                import_service_level=line.import_service_level,
                import_mode_label=mode_labels.get(line.import_service_level or ""),
            )
        )
    margin_summary: OrderMarginSummary | None = None
    if sees_costs and lines and lines_without_cost < len(lines):
        goods_margin = (
            margin_totals["excl"] - margin_totals["fees"] - margin_totals["cost"]
        )
        margin_summary = OrderMarginSummary(
            goods_excl_tax=float(margin_totals["excl"]),
            goods_cost=float(margin_totals["cost"]),
            margin=float(goods_margin),
            margin_pct=(
                float(round(goods_margin / margin_totals["excl"] * 100, 2))
                if margin_totals["excl"] > 0
                else None
            ),
            complete=lines_without_cost == 0,
            lines_without_cost=lines_without_cost,
        )

    # Payments (all of them — legacy orders may carry more than one)
    payments_result = await session.exec(
        select(Payment)
        .where(col(Payment.order_id) == order_id, col(Payment.is_active).is_(True))
        .order_by(col(Payment.created_at).asc())
    )
    payments = list(payments_result.all())
    pstatus_ids = {p.payment_status_id for p in payments if p.payment_status_id}
    pstatus_by_id: dict[uuid.UUID, str] = {}
    if pstatus_ids:
        pstatus_res = await session.exec(
            select(PaymentStatus).where(col(PaymentStatus.id).in_(pstatus_ids))
        )
        pstatus_by_id = {s.id: s.name for s in pstatus_res.all()}

    payment_items = []
    summary = await order_payment_summary(session, order=order)
    part_kind, part_due = await next_part_due(session, order=order)
    received = await received_by_payment(session, [p.id for p in payments])
    pending_refunds: dict[uuid.UUID, Decimal] = {}
    if payments:
        for refund_payment_id, pending_total in (
            await session.exec(
                select(Refund.payment_id, func.sum(Refund.amount))
                .where(
                    col(Refund.payment_id).in_([p.id for p in payments]),
                    col(Refund.status) == "pending",
                    # A return's transfer is confirmed from the return.
                    col(Refund.kind) != "manual",
                )
                .group_by(col(Refund.payment_id))
            )
        ).all():
            pending_refunds[refund_payment_id] = Decimal(pending_total or 0)
    for p in payments:
        payment_status_name = (
            pstatus_by_id.get(p.payment_status_id) if p.payment_status_id else None
        )
        payment_items.append(
            AdminOrderPaymentItem(
                payment_id=p.id,
                provider_code=p.provider_code,
                provider_reference=p.provider_reference,
                amount=float(p.amount),
                currency=p.currency,
                status=payment_status_name,
                kind=p.kind,
                created_at=p.created_at,
                can_refund=(
                    provider_supports_in_app_refund(p.provider_code)
                    and payment_status_name in _REFUNDABLE_PAYMENT_STATUSES
                ),
                pending_refund_amount=float(pending_refunds.get(p.id, 0)),
                received_amount=float(received.get(p.id, 0)),
                accepts_receipts=(
                    (p.provider_code or "").startswith("manual_")
                    and payment_status_name == MANUAL_STATUS_AWAITING_VALIDATION
                ),
                is_document=(p.provider_code or "") in DOCUMENT_PROVIDER_CODES,
                awaiting_validation=awaits_admin_decision(
                    p.provider_code,
                    payment_status_name,
                    is_admin_active=p.is_admin_active,
                ),
            )
        )

    return AdminOrderDetail(
        order_id=order.id,
        order_number=order.order_number,
        created_at=order.created_at,
        user_id=order.user_id,
        user_name=user.full_name if user else None,
        user_email=user.email if user else None,
        status=status_name,
        currency=getattr(order, "currency", None),
        subtotal_amount=float(order.subtotal_amount),
        shipping_fee_amount=float(order.shipping_fee_amount),
        payment_fee_amount=float(order.payment_fee_amount),
        total_fees_amount=float(order.total_fees_amount),
        discount_code=getattr(order, "discount_code", None),
        discount_amount=float(getattr(order, "discount_amount", None) or 0),
        pack_discount_amount=float(getattr(order, "pack_discount_amount", None) or 0),
        pack_discounts=_pack_discounts(order),
        total_amount=float(order.total_amount),
        shipping_address=order.shipping_address,
        shipping_recipient=order.shipping_recipient,
        shipping_phone=order.shipping_phone,
        billing_name=order.billing_name,
        billing_address=order.billing_address,
        billing_tax_id=order.billing_tax_id,
        delivery_type=getattr(order, "delivery_type", None),
        grouped_departure_id=order.grouped_departure_id,
        notes=order.notes,
        payment_plan=order.payment_plan,
        deposit_amount=float(order.deposit_amount),
        deposit_fee_amount=float(order.deposit_fee_amount),
        balance_amount=float(balance_amount(order)),
        balance_requested_at=order.balance_requested_at,
        balance_paid_at=order.balance_paid_at,
        lines=line_items,
        margin=margin_summary,
        payments=payment_items,
        amount_paid=float(summary.paid),
        amount_due=float(summary.due),
        next_part_kind=part_kind,
        next_part_due=float(part_due),
        receipts=[
            PaymentReceiptPublic.model_validate(r, from_attributes=True)
            for r in summary.receipts
        ],
    )


class CounterPaymentCreate(BaseModel):
    """Money handed over at the office for the part of the order now due."""

    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    method: str = Field(description="cash | check | transfer")
    received_at: datetime | None = None
    reference: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=500)


@router.post("/{order_id}/payments", response_model=ReceiptResult)
async def record_order_counter_payment(
    order_id: uuid.UUID,
    body: CounterPaymentCreate,
    session: SessionDep,
    admin: CurrentAccountant,
) -> ReceiptResult:
    """« Enregistrer un encaissement » : cash, cheque or transfer received for
    the part now due, on the customer's pending manual payment or a new one."""
    order = await session.get(Order, order_id)
    if order is None:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    try:
        outcome = await record_counter_payment(
            session,
            order=order,
            admin=admin,
            amount=body.amount,
            method=body.method,
            received_at=body.received_at,
            reference=body.reference,
            note=body.note,
        )
        result = receipt_result(outcome)
        await session.commit()
    except AppError:
        await session.rollback()
        raise
    return result


class RequestBalanceResponse(BaseModel):
    """Represents request balance response."""

    order_id: uuid.UUID
    balance_amount: float
    sent: bool


@router.post("/{order_id}/request-balance", response_model=RequestBalanceResponse)
async def request_order_balance(
    order_id: uuid.UUID, session: SessionDep, _admin: CurrentAccountant
) -> RequestBalanceResponse:
    """Send (or re-send) the balance request e-mail of a deposit order — the
    automatic one goes out when the order is received."""
    order = await session.get(Order, order_id)
    if order is None:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    due = balance_amount(order)
    if order.balance_cancelled_at is not None:
        raise AppError(
            code="order.balance_cancelled",
            status_code=409,
            message=(
                "The balance of this order is no longer due: the whole order "
                "was returned."
            ),
            details={"order_id": str(order_id)},
        )
    if order.payment_plan != PLAN_DEPOSIT or order.balance_paid_at is not None:
        raise AppError(
            code="order.balance.not_due",
            status_code=409,
            message="There is no balance to request on this order.",
            details={"order_id": str(order_id), "payment_plan": order.payment_plan},
        )
    sent = await request_balance(session, order)
    await session.commit()
    return RequestBalanceResponse(
        order_id=order_id, balance_amount=float(due), sent=sent
    )
