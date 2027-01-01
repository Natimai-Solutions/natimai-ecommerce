"""Order creation: the checkout of a customer's cart (``POST /cart/checkout``).

``place_order`` turns the cart into an order in one transaction. Its steps,
in order:

1. replay of a submission already placed (``idempotency_key``);
2. before the transaction: the cart (rebuilt from an issued quote when one is
   ordered) locked, its lines and products, the supplier's live quantities,
   price revalidation, promo code and the amounts of ``checkout_pricing``,
   the terms of sale accepted;
3. the transaction: the order (and its key, which catches a concurrent retry),
   the promo code's use, stock reservation (``stock_reservation``) and order
   lines, the journey (``shipping/services/order_journey.py``), the payment,
   the cart closed and the ``order.created`` event, then the commit;
4. after the commit: the provider's call, out of the stock locks.

The router only declares the endpoint.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from time import perf_counter
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.errors import AppError
from app.core.i18n import request_locale
from app.core.observability import log_structured_event, observe_checkout_result
from app.features.base.status import get_or_create_status
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.models.cart import (
    Cart,
    CartItem,
    CheckoutRequest,
    CheckoutResponse,
)
from app.features.cart.models.quote_request import QuoteRequest, QuoteRequestStatus
from app.features.cart.services.line_pricing import (
    get_active_product_or_404,
    line_level,
)
from app.features.cart.services.quote import (
    QuotedDelivery,
    quoted_delivery,
    quoted_levels,
    quoted_prices,
)
from app.features.cart.services.quote_cart import (
    install_quote_in_cart,
    load_convertible_quote,
)
from app.features.departure.crud import crud_grouped_departure
from app.features.departure.models import GroupedDeparture
from app.features.discount.services.checkout_discount import (
    AppliedDiscount,
    DiscountRefused,
    consume_coupon,
)
from app.features.integrations.services.checkout_availability import (
    refresh_supplier_availability,
    settle_live_supplier_quantities,
)
from app.features.inventory.services.stock_release import lock_stock_rows
from app.features.order.crud.order_crud import crud_order
from app.features.order.crud.order_line_crud import crud_order_line
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.events import EVENT_ORDER_CREATED
from app.features.order.models.order import Order, OrderCreate
from app.features.order.models.order_line import OrderLine, OrderLineCreate
from app.features.order.services.checkout_pricing import (
    CheckoutQuote,
    deposit_policy_for,
    quote_checkout,
    resolve_checkout_discount,
    settle_discounts,
)
from app.features.order.services.checkout_shipping import (
    DeliveryOffer,
    check_quoted_delivery,
    delivery_offer_for_address,
    destination_chain_for_address,
    load_user_address,
)
from app.features.order.services.customer_kind import customer_kind_for
from app.features.order.services.fulfillment import (
    FulfillmentAllocation,
    FulfillmentSegment,
    format_fulfillment_segments_note,
)
from app.features.order.services.order_number import allocate_order_number
from app.features.order.services.stock_reservation import reserve_stock_for_checkout
from app.features.payment.crud.payment import crud_payment
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment import Payment, PaymentCreate
from app.features.payment.services import store_credit
from app.features.payment.services.deposit import KIND_DEPOSIT, KIND_FULL, PLAN_DEPOSIT
from app.features.payment.services.payment_initiation import (
    PaymentInitiationResult,
    complete_api_initiation,
    initiate_payment_for_method,
)
from app.features.payment.services.status_token import payment_status_token
from app.features.product.models.price_group import PriceGroup
from app.features.product.models.product import PricingMode, Product, is_service_product
from app.features.product.services.group_pricing import resolve_customer_group
from app.features.product.services.pack_discounts import (
    PackDiscounts,
    cart_pack_discounts,
)
from app.features.product.services.pricing import (
    PricingContext,
    resolve_default_price_group,
    resolve_effective_customs_rate_pct,
    resolve_margin_rate_pct,
    resolve_tax_rate,
)
from app.features.shipping.services.import_routes import import_route_for_level
from app.features.shipping.services.order_journey import (
    JourneyKey,
    link_fulfillment_segments_to_tracking,
)
from app.features.system.modules import module_enabled
from app.features.user.models.address import Address
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry
from app.utils.money import quantize_amount

logger = logging.getLogger(__name__)

_PENDING_ORDER_STATUS = "Pending"
_PENDING_PAYMENT_STATUS = "Pending"


def address_text(address: Any) -> str:
    """The postal part of a saved address, as the order keeps it."""
    parts = [
        getattr(address, "company", None),
        getattr(address, "street", None),
        " ".join(
            p
            for p in (
                getattr(address, "postal_code", None),
                getattr(address, "city", None),
            )
            if p
        ),
        getattr(address, "state", None),
        getattr(address, "country", None),
    ]
    return ", ".join(str(p).strip() for p in parts if p and str(p).strip())


async def _order_address_snapshot(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
    typed: str | None,
) -> tuple[str | None, str | None, str | None]:
    """``(address, recipient, phone)`` frozen on the order.

    Built here from the customer's saved address: the storefront used to
    compose the text (recipient and phone included, capped at 500 characters)
    and the invoice took it, as is, for the buyer's address (review of
    17/11/2026). The typed text stays for a caller without a saved address.
    """
    if address_id is not None:
        address = await session.get(Address, address_id)
        if address is not None and address.user_id == user_id:
            return (
                address_text(address)[:500] or None,
                address.recipient_name or None,
                address.phone or None,
            )
    return (typed, None, None)


async def _billing_snapshot(
    session: AsyncSession, *, user_id: uuid.UUID, address_id: uuid.UUID | None
) -> tuple[str | None, str | None, str | None]:
    """``(name, address, tax_id)`` billed when the customer chose a billing
    address of their own; all None otherwise (the invoice then bills the
    account at the shipping address)."""
    if address_id is None:
        return (None, None, None)
    address = await session.get(Address, address_id)
    if address is None or address.user_id != user_id:
        raise AppError(
            code="checkout.billing_address.not_found",
            status_code=400,
            message="Billing address not found.",
            details={"billing_address_id": str(address_id)},
        )
    postal = ", ".join(
        str(p).strip()
        for p in (
            address.street,
            " ".join(p for p in (address.postal_code, address.city) if p),
            address.state,
            address.country,
        )
        if p and str(p).strip()
    )
    return (
        address.company or address.recipient_name or None,
        postal[:500] or None,
        address.tax_id or None,
    )


async def _revalidate_checkout_prices(
    session: AsyncSession,
    *,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
) -> None:
    """Refuse to bill a stale price, and refresh the cart so the client sees why.

    ``CartItem.unit_price`` is snapshotted when the line is added, but the
    catalog moves under it: a supplier sync every two hours rewrites the cost,
    and FX or customs changes re-derive the sale price. The checkout used to
    sum those snapshots and bill them, discarding the freshly computed price it
    had just resolved for every product.

    Billing more than the displayed price is not something the customer agreed
    to; billing less quietly loses margin. So any drift, in either direction,
    stops the checkout — the cart is updated first, so the customer sees the
    new price and re-confirms.
    """
    drifted: list[dict[str, str]] = []
    for item in items:
        product = products_by_id[item.product_id]
        # base_price was recomputed by get_active_product_or_404.
        current = quantize_amount(product.base_price, currency)
        snapshot = quantize_amount(item.unit_price, currency)
        if current == snapshot:
            continue

        drifted.append(
            {
                "product_id": str(item.product_id),
                "product_name": product.name,
                "previous_unit_price": str(snapshot),
                "current_unit_price": str(current),
            }
        )
        item.unit_price = current
        session.add(item)

    if not drifted:
        return

    # Persist the refreshed prices before bailing out: the client re-reads the
    # cart on this error, and must be shown the price it is being asked to
    # accept, not the stale one it just tried to pay.
    await session.commit()

    raise AppError(
        code="cart.price.changed",
        status_code=409,
        message=(
            "The price of some items changed since they were added to the cart. Check the new total before confirming."
        ),
        details={"currency": currency, "items": drifted},
    )


async def _unit_cost_snapshot(
    session: AsyncSession, product: Product | None, service_level: str | None = None
) -> Decimal | None:
    """Cost price excl. tax of one unit at order time (margin of the line),
    freight of the line's import mode included."""
    if product is None:
        return None
    try:
        context = await PricingContext.for_session(session)
        return context.unit_cost(
            product,
            import_route=await import_route_for_level(session, service_level),
        )
    except Exception as exc:  # noqa: BLE001 - a missing figure never blocks an order
        logger.warning("Unit cost not snapshotted for product %s: %s", product.id, exc)
        return None


async def _order_for_checkout_key(
    session: AsyncSession, *, user_id: uuid.UUID, key: str | None
) -> uuid.UUID | None:
    """The order a previous attempt of this submission created, if any."""
    if not key:
        return None
    found = (
        await session.exec(
            select(Order.id).where(
                col(Order.user_id) == user_id, col(Order.checkout_key) == key
            )
        )
    ).first()
    return found if isinstance(found, uuid.UUID) else None


async def _replay_checkout(
    session: AsyncSession, *, user_id: uuid.UUID, order_id: uuid.UUID
) -> CheckoutResponse:
    """What a retry of an already placed order gets back: the order, no new
    one, no new payment form (the customer pays from the order page).

    The retry rebuilt the server cart from the browser before asking: that
    cart holds the articles just ordered, so it is emptied — left full, it
    came back at the next sign-in as if nothing had been ordered.
    """
    # populate_existing: after a rollback the instances in the session are
    # expired, and reading one would lazy-load (MissingGreenlet).
    order = (
        await session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if order is None:  # pragma: no cover - the key was just read
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    payment = (
        await session.exec(
            select(Payment)
            .where(col(Payment.order_id) == order_id)
            .order_by(col(Payment.created_at).desc().nulls_last())
            .execution_options(populate_existing=True)
        )
    ).first()
    item_count = (
        await session.exec(
            select(func.count())
            .select_from(OrderLine)
            .where(
                col(OrderLine.order_id) == order_id,
                col(OrderLine.is_active).is_(True),
            )
        )
    ).one()
    deposit = order.payment_plan == "deposit"
    response = CheckoutResponse(
        payment_plan=order.payment_plan or "full",
        deposit_amount=order.deposit_amount or Decimal("0.00"),
        deposit_fee_amount=order.deposit_fee_amount or Decimal("0.00"),
        balance_amount=(
            order.total_amount - (order.deposit_amount or Decimal("0.00"))
            if deposit
            else Decimal("0.00")
        ),
        amount_due_now=(order.deposit_amount if deposit else order.total_amount)
        or Decimal("0.00"),
        order_id=order.id,
        order_number=order.order_number,
        grouped_departure_id=order.grouped_departure_id,
        payment_id=payment.id if payment is not None else order.id,
        payment_status_token=(
            payment_status_token(payment.id) if payment is not None else None
        ),
        cart_id=order.id,
        subtotal_amount=order.subtotal_amount,
        discount_code=order.discount_code,
        discount_amount=order.discount_amount or Decimal("0.00"),
        shipping_fee_amount=order.shipping_fee_amount or Decimal("0.00"),
        payment_fee_amount=order.payment_fee_amount or Decimal("0.00"),
        total_fees_amount=order.total_fees_amount or Decimal("0.00"),
        total_amount=order.total_amount,
        currency=order.currency or settings.REFERENCE_CURRENCY,
        item_count=int(item_count or 0),
        shipping_cost_breakdown=order.shipping_cost_breakdown,
        provider_code=payment.provider_code if payment is not None else None,
        replayed=True,
        message="Order already placed",
    )
    cart = await crud_cart.get_active_cart_by_user(session=session, user_id=user_id)
    if cart is not None:
        cart_id = cart.id
        await crud_cart_item.replace_cart_items(
            session=session, cart_id=cart_id, entries=[]
        )
        await crud_cart.sync_total(session=session, cart_id=cart_id)
        response.cart_id = cart_id
    log_structured_event(
        logger,
        level="info",
        event="checkout_replayed",
        order_id=order_id,
        user_id=user_id,
    )
    return response


#: Reserved quantities keyed by (segment, origin place), so each distinct
#: origin (own warehouse, supplier A, supplier B…) gets its own tracking with
#: its own first leg.
_SegmentTotals = dict[JourneyKey, Decimal]


@dataclass(frozen=True)
class _IssuedQuote:
    """The issued quote ordered (``quote_request_id``), read before the cart
    rebuild commits and expires the row."""

    id: uuid.UUID
    #: The quote's own shipping fee, billed instead of a priced delivery.
    shipping_fee: Decimal
    #: The delivery that fee pays for (None: issued before it was recorded).
    delivery: QuotedDelivery | None


@dataclass(frozen=True)
class _Pricing:
    """What the order bills, settled before its transaction opens."""

    applied_discount: AppliedDiscount | None
    quote: CheckoutQuote
    #: The customer's group, snapshotted on the lines.
    price_group: PriceGroup | None
    #: The default group, whose margin the reference price carries.
    reference_group: PriceGroup | None


@dataclass(frozen=True)
class _Checkout:
    """What the steps of the order transaction work from: who orders, the
    locked cart with its lines and products, the amounts and the terms of
    sale accepted."""

    #: Read before any commit expires ``current_user``.
    user_id: uuid.UUID
    current_user: User
    payload: CheckoutRequest
    cart: Cart
    items: list[CartItem]
    products_by_id: dict[uuid.UUID, Product]
    issued_quote_id: uuid.UUID | None
    #: The supplier's answer before the stock locks, by SKU.
    live_supplier_quantities: dict[str, Decimal]
    pricing: _Pricing
    cgv_version: str
    cgv_accepted_at: datetime
    #: An issued quote whose delivery the shop arranges: no last-leg mode.
    delivery_arranged: bool = False


@dataclass(frozen=True)
class _PlacedOrder:
    """The committed order as the response and the log report it."""

    order_id: uuid.UUID
    order_number: str | None
    grouped_departure_id: uuid.UUID | None
    payment_id: uuid.UUID
    cart_id: uuid.UUID
    currency: str
    applied_shipping_route_ids: list[uuid.UUID]
    shipping_eta_days: int | None
    shipping_carbon_footprint_kg_co2e: float | None


async def place_order(
    session: AsyncSession,
    *,
    current_user: User,
    payload: CheckoutRequest,
) -> CheckoutResponse:
    """Place the order of ``current_user``'s cart (``POST /cart/checkout``).

    The amounts are ``quote_checkout``'s, the ones the checkout quote showed.
    Commits the order with its lines, reservations, journey and payment, then
    starts the provider's call outside the stock locks. A retry of the same
    submission gets the order already placed (``replayed``). Inside the order
    transaction an ``AppError`` rolls back and is raised as is; any other
    error rolls back and is raised as ``cart.checkout.failed`` (500).
    """
    checkout_started = perf_counter()
    # session.commit() below expires every instance bound to the session,
    # including current_user. Capture the id up-front so the post-commit logging
    # and error paths don't trigger a sync lazy-load (MissingGreenlet).
    user_id = current_user.id
    checkout_key = payload.idempotency_key
    # A retry of a submission whose order went through (a timeout, a lost
    # response): that order, not a second one (D5, review of 17/11/2026).
    placed = await _order_for_checkout_key(session, user_id=user_id, key=checkout_key)
    if placed is not None:
        return await _replay_checkout(session, user_id=user_id, order_id=placed)

    # Settled before the order transaction: a refusal here is raised as is,
    # neither rolled back here nor counted as a failed checkout.
    cart, issued_quote = await _cart_to_order(
        session,
        current_user=current_user,
        user_id=user_id,
        quote_request_id=payload.quote_request_id,
    )
    replayed = await _lock_cart(
        session, cart, user_id=user_id, checkout_key=checkout_key
    )
    if replayed is not None:
        return replayed
    items, products_by_id = await _cart_lines(
        session,
        cart,
        current_user=current_user,
        quote_ordered=issued_quote is not None,
    )
    # Ask the supplier what it actually has, rather than trusting a snapshot
    # that can be two hours old. Best-effort: an unreachable supplier leaves
    # the snapshot in place instead of refusing the sale.
    live_supplier_quantities = await refresh_supplier_availability(
        session, list(products_by_id.values())
    )
    pricing = await _price_checkout(
        session,
        current_user=current_user,
        user_id=user_id,
        payload=payload,
        cart=cart,
        items=items,
        products_by_id=products_by_id,
        issued_quote=issued_quote,
    )
    cgv_version = await _accepted_cgv_version(
        session, cgv_accepted=payload.cgv_accepted, cart=cart
    )
    checkout = _Checkout(
        user_id=user_id,
        current_user=current_user,
        payload=payload,
        cart=cart,
        items=items,
        products_by_id=products_by_id,
        issued_quote_id=issued_quote.id if issued_quote is not None else None,
        delivery_arranged=(
            issued_quote is not None
            and issued_quote.delivery is not None
            and issued_quote.delivery.delivery_type is None
        ),
        live_supplier_quantities=live_supplier_quantities,
        pricing=pricing,
        cgv_version=cgv_version,
        cgv_accepted_at=datetime.now(UTC),
    )

    try:
        order, order_number = await _draft_order(session, checkout)
        replayed = await _claim_checkout_key(
            session, user_id=user_id, checkout_key=checkout_key
        )
        if replayed is not None:
            return replayed
        await _consume_discount(session, pricing.applied_discount)
        segment_totals = await _reserve_and_write_lines(session, checkout, order)
        _detach_local_order_from_departure(session, order, segment_totals)
        await _link_tracking(session, checkout, order, segment_totals)
        payment, payment_init = await _create_payment(session, checkout, order)
        await _close_cart(session, checkout, order)
        await _publish_order_created(
            session,
            checkout,
            order=order,
            order_number=order_number,
            payment=payment,
            payment_init=payment_init,
        )
        placed_order = await _commit_order(
            session, checkout, order=order, payment=payment
        )
        payment_init, payment_start_failed = await _start_deferred_payment(
            session, payment_init, order_id=placed_order.order_id
        )
        await _checkout_completed(checkout_started, checkout, placed_order)
        return _checkout_response(
            checkout,
            placed_order,
            payment_init=payment_init,
            payment_start_failed=payment_start_failed,
        )

    except AppError as exc:
        await _checkout_failed(
            checkout_started, user_id=user_id, error_code=exc.code, level="warning"
        )
        await session.rollback()
        raise
    except Exception as exc:
        await _checkout_failed(
            checkout_started,
            user_id=user_id,
            error_code="internal_error",
            level="error",
            error=str(exc),
        )
        await session.rollback()
        raise AppError(
            code="cart.checkout.failed",
            status_code=500,
            message="The order could not be placed. Try again in a moment.",
            details={"reason": type(exc).__name__},
        ) from exc


# --- Before the order transaction -------------------------------------------


async def _cart_to_order(
    session: AsyncSession,
    *,
    current_user: User,
    user_id: uuid.UUID,
    quote_request_id: uuid.UUID | None,
) -> tuple[Cart, _IssuedQuote | None]:
    """The customer's active cart, and the issued quote ordered if any.

    Ordering an issued quote: the cart is rebuilt from the quote, at the
    quoted prices, whatever the browser or the catalogue say.
    """
    cart = await crud_cart.get_active_cart_by_user(
        session=session,
        user_id=user_id,
    )
    if cart is None:
        raise AppError(
            code="cart.active.not_found",
            status_code=400,
            message="Your cart is empty.",
            details={"user_id": str(current_user.id)},
        )
    if quote_request_id is None:
        return cart, None

    issued_quote = await load_convertible_quote(session, quote_request_id, current_user)
    # Read everything now: the cart rebuild commits and expires the row.
    ordered = _IssuedQuote(
        id=issued_quote.id,
        shipping_fee=Decimal(
            str((issued_quote.quote_snapshot or {}).get("shipping_fee_amount") or 0)
        ),
        delivery=quoted_delivery(issued_quote),
    )
    cart_id = cart.id
    await install_quote_in_cart(
        session,
        cart_id=cart_id,
        prices=quoted_prices(issued_quote),
        levels=quoted_levels(issued_quote),
    )
    cart = await crud_cart.get_or_create_active_cart(session=session, user_id=user_id)
    # The rebuild committed, which expired the account the authentication
    # loaded on this session: the order below reads it again.
    if isinstance(current_user, User):
        await session.refresh(current_user)
    return cart, ordered


async def _lock_cart(
    session: AsyncSession,
    cart: Cart,
    *,
    user_id: uuid.UUID,
    checkout_key: str | None,
) -> CheckoutResponse | None:
    """Lock the cart row until the order commits: one checkout per cart.

    Two submissions at once (double click, two tabs, a retry after a timeout)
    both read the same open cart and each created an order, its reservations
    and a payment. The second request now finds the cart ordered: the replay
    of the order when it was the same submission, ``cart.already_checked_out``
    otherwise. None when the cart is still open.
    """
    locked_cart = (
        await session.exec(
            select(Cart)
            .where(col(Cart.id) == cart.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if not (
        isinstance(locked_cart, Cart)
        and (locked_cart.is_checked_out or not locked_cart.is_active)
    ):
        return None
    # The other request was the same submission (a double click): its order
    # is the answer.
    placed = await _order_for_checkout_key(session, user_id=user_id, key=checkout_key)
    if placed is not None:
        await session.rollback()
        return await _replay_checkout(session, user_id=user_id, order_id=placed)
    raise AppError(
        code="cart.already_checked_out",
        status_code=409,
        message="This order has just been placed.",
        details={"cart_id": str(cart.id)},
    )


async def _cart_lines(
    session: AsyncSession,
    cart: Cart,
    *,
    current_user: User,
    quote_ordered: bool,
) -> tuple[list[CartItem], dict[uuid.UUID, Product]]:
    """The cart's lines and their products, each still on sale to the
    customer and priced afresh (``get_active_product_or_404``)."""
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    if not items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"cart_id": str(cart.id)},
        )

    products_by_id: dict[uuid.UUID, Product] = {}
    for item in items:
        product = await get_active_product_or_404(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            # Only the lines of the accepted quote are in the cart now.
            allow_quote_only=quote_ordered,
        )
        products_by_id[item.product_id] = product
    return items, products_by_id


async def _price_checkout(
    session: AsyncSession,
    *,
    current_user: User,
    user_id: uuid.UUID,
    payload: CheckoutRequest,
    cart: Cart,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    issued_quote: _IssuedQuote | None,
) -> _Pricing:
    """The amounts of the order: ``quote_checkout``'s, on server prices."""
    # Server-authoritative amounts: a line whose price moved since it was
    # added stops the checkout (the cart is refreshed so the client sees why).
    # A quote is the price the customer was promised: it is billed as is.
    if issued_quote is None:
        await _revalidate_checkout_prices(
            session,
            items=items,
            products_by_id=products_by_id,
            currency=cart.currency,
        )

    applied_discount, pack_discount = await _checkout_discounts(
        session,
        code=payload.discount_code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=cart.currency,
        quote_ordered=issued_quote is not None,
    )
    fixed_shipping_fee = issued_quote.shipping_fee if issued_quote is not None else None
    if not all(is_service_product(p) for p in products_by_id.values()):
        await _require_delivery(
            session, payload=payload, user_id=user_id, issued_quote=issued_quote
        )
    price_group = await resolve_customer_group(session, current_user)
    # The reference price's margin comes from the default group.
    reference_group = await resolve_default_price_group(session)
    quote = await quote_checkout(
        session,
        user_id=user_id,
        currency=cart.currency,
        items=items,
        products_by_id=products_by_id,
        shipping_address_id=payload.shipping_address_id,
        delivery_type=payload.delivery_type,
        payment_method_id=payload.payment_method_id,
        pickup_place_id=payload.pickup_place_id,
        discount=applied_discount,
        pack_discount=pack_discount,
        deposit_policy=await deposit_policy_for(session, price_group),
        payment_plan=payload.payment_plan,
        fixed_shipping_fee=fixed_shipping_fee,
        delivery_quoted=issued_quote.delivery if issued_quote is not None else None,
        store_credit_available=(
            await store_credit.balance(session, user_id)
            if payload.use_store_credit
            else Decimal("0.00")
        ),
        use_store_credit=payload.use_store_credit,
    )

    total_amount = quote.total_amount
    if total_amount <= 0:
        raise AppError(
            code="cart.total.invalid",
            status_code=400,
            message="The cart total is zero.",
            details={
                "cart_id": str(cart.id),
                "total_amount": str(total_amount),
                "currency": cart.currency,
            },
        )
    return _Pricing(
        applied_discount=applied_discount,
        quote=quote,
        price_group=price_group,
        reference_group=reference_group,
    )


async def _checkout_discounts(
    session: AsyncSession,
    *,
    code: str | None,
    user_id: uuid.UUID,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
    quote_ordered: bool,
) -> tuple[AppliedDiscount | None, PackDiscounts | None]:
    """The promo code (a refusal is a 400) and the configurations' discounts,
    each line given to the one that wins it."""
    applied_discount, _ = await resolve_checkout_discount(
        session,
        code=code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=currency,
        strict=True,
    )
    # A code the configurations beat on every line is neither recorded nor
    # consumed; one that wins some lines is credited with those only. An
    # issued quote is billed at its prices: no configuration discount.
    applied_discount, pack_discount, _ = settle_discounts(
        applied_discount,
        None if quote_ordered else await cart_pack_discounts(session, items, currency),
    )
    return applied_discount, pack_discount


async def _require_delivery(
    session: AsyncSession,
    *,
    payload: CheckoutRequest,
    user_id: uuid.UUID,
    issued_quote: _IssuedQuote | None,
) -> None:
    """What ships has a delivery that was priced for its destination.

    A mode is chosen whenever one is offered: when the storefront failed to
    load the modes, the order left with no delivery_type — no last leg
    billed, no mode to deliver by (functional audit, November 2026). A
    destination no mode serves, or an address without a zone, has no price:
    it is quoted, not delivered free of charge. An issued quote is ordered
    with the delivery it was made for."""
    if issued_quote is not None:
        if issued_quote.delivery is not None:
            address = await load_user_address(
                session, user_id=user_id, address_id=payload.shipping_address_id
            )
            check_quoted_delivery(
                issued_quote.delivery,
                delivery_type=payload.delivery_type or None,
                pickup_place_id=payload.pickup_place_id,
                destination_chain=await destination_chain_for_address(
                    session, address=address
                ),
            )
        return
    if payload.delivery_type:
        return  # checked against the destination when it is priced
    offer = await delivery_offer_for_address(
        session, user_id=user_id, address_id=payload.shipping_address_id
    )
    if offer is DeliveryOffer.OFFERED:
        raise AppError(
            code="checkout.delivery_type.required",
            status_code=400,
            message="Choose a delivery mode.",
            details={},
        )
    if offer is DeliveryOffer.NOT_SERVED:
        raise AppError(
            code="checkout.destination.not_served",
            status_code=409,
            message=("No delivery mode serves this destination: ask for a quote."),
            details={"shipping_address_id": str(payload.shipping_address_id)},
        )
    if offer is DeliveryOffer.ZONE_MISSING:
        raise AppError(
            code="checkout.address_zone.required",
            status_code=400,
            message="Choose the delivery zone (island) of this address.",
            details={"shipping_address_id": str(payload.shipping_address_id)},
        )


async def _accepted_cgv_version(
    session: AsyncSession, *, cgv_accepted: bool, cart: Cart
) -> str:
    """The version of the terms of sale in force, which the customer must have
    accepted: refused here and not only greyed out in the storefront, or a
    direct call to the order API skipped them. Read without cache: the
    version frozen on the order is the one in force."""
    cgv_version = str(await runtime_settings.get("cgv_version", session, fresh=True))
    if not cgv_accepted:
        raise AppError(
            code="cart.cgv.not_accepted",
            status_code=400,
            message="The terms and conditions of sale must be accepted.",
            details={"cart_id": str(cart.id), "cgv_version": cgv_version},
        )
    return cgv_version


# --- The order transaction ---------------------------------------------------


async def _draft_order(session: AsyncSession, checkout: _Checkout) -> tuple[Order, str]:
    """The order, drafted in the transaction (not committed), and the number
    allocated to it. The submission's key is set, written by
    ``_claim_checkout_key``."""
    current_user = checkout.current_user
    payload = checkout.payload
    quote = checkout.pricing.quote
    applied_discount = checkout.pricing.applied_discount
    departure = await _next_departure(session, checkout)

    order_status = await get_or_create_status(
        session, crud_order_status, _PENDING_ORDER_STATUS
    )
    address_snapshot, recipient, recipient_phone = await _order_address_snapshot(
        session,
        user_id=checkout.user_id,
        address_id=payload.shipping_address_id,
        typed=payload.shipping_address,
    )
    billing_name, billing_address, billing_tax_id = await _billing_snapshot(
        session, user_id=checkout.user_id, address_id=payload.billing_address_id
    )
    # Human-readable reference allocated up-front (server-side only — the
    # field is not part of OrderCreate, cf. Order.order_number).
    order_number = await allocate_order_number(session)
    order = await crud_order.create_draft(
        session=session,
        data=OrderCreate(
            user_id=current_user.id,
            order_status_id=order_status.id,
            total_amount=quote.total_amount,
            subtotal_amount=quote.subtotal_amount,
            shipping_fee_amount=quote.shipping_fee_amount,
            payment_fee_amount=quote.payment_fee_amount,
            total_fees_amount=quote.total_fees_amount,
            discount_id=applied_discount.discount_id if applied_discount else None,
            discount_code=applied_discount.code if applied_discount else None,
            discount_amount=quote.discount_amount,
            pack_discount_amount=quote.pack_discount_amount,
            pack_discounts=quote.pack_snapshot(),
            currency=checkout.cart.currency,
            shipping_address=address_snapshot,
            shipping_recipient=recipient,
            shipping_phone=recipient_phone,
            billing_name=billing_name,
            billing_address=billing_address,
            billing_tax_id=billing_tax_id,
            shipping_cost_breakdown=quote.shipping_cost_breakdown,
            notes=payload.notes,
            delivery_type=payload.delivery_type,
            grouped_departure_id=departure.id if departure else None,
            cgv_accepted_at=checkout.cgv_accepted_at,
            cgv_version=checkout.cgv_version,
            locale=request_locale(),
            payment_plan=quote.payment_plan,
            deposit_amount=quote.deposit_amount,
            deposit_fee_amount=quote.deposit_fee_amount,
        ),
        user=current_user,
    )
    order.order_number = order_number
    order.checkout_key = payload.idempotency_key
    order.customer_kind = (
        await customer_kind_for(
            session, user_id=current_user.id, billing_tax_id=billing_tax_id
        )
    ).value
    session.add(order)
    return order, order_number


async def _next_departure(
    session: AsyncSession, checkout: _Checkout
) -> GroupedDeparture | None:
    """The nearest open grouped departure (None for a classic shop, or with
    the « Départs groupés » module off), of the order's import mode when all
    its lines carry a single one (functional audit, D1).

    Service articles travel with no departure: an order of services only is
    attached to none (nor, once the stock is reserved, an order served
    entirely from local stock: ``_detach_local_order_from_departure``).
    """
    shipped_items = [
        item
        for item in checkout.items
        if not is_service_product(checkout.products_by_id[item.product_id])
    ]
    order_modes = {
        level
        for level in (
            getattr(item, "import_service_level", None) for item in shipped_items
        )
        if level
    }
    return (
        await crud_grouped_departure.get_next_open(
            session,
            service_level=order_modes.pop() if len(order_modes) == 1 else None,
        )
        if shipped_items and await module_enabled(session, "grouped_departures")
        else None
    )


async def _claim_checkout_key(
    session: AsyncSession, *, user_id: uuid.UUID, checkout_key: str | None
) -> CheckoutResponse | None:
    """Write the submission's key with the order, before any stock or payment
    is touched.

    An attempt of the same submission still running holds the key, so the
    flush waits for it and, once it has committed, fails: the replay of its
    order is returned. None when the key is new (or there is none).
    """
    if not checkout_key:
        return None
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        placed = await _order_for_checkout_key(
            session, user_id=user_id, key=checkout_key
        )
        if placed is None:
            raise
        return await _replay_checkout(session, user_id=user_id, order_id=placed)
    return None


async def _consume_discount(
    session: AsyncSession, applied_discount: AppliedDiscount | None
) -> None:
    """Take the code's use now, inside the transaction: a refusal (the last
    use just went to someone else) rolls the whole order back."""
    if applied_discount is None:
        return
    try:
        await consume_coupon(session, discount_id=applied_discount.discount_id)
    except DiscountRefused as exc:
        raise AppError(
            code="checkout.discount.refused",
            status_code=409,
            message=exc.message,
            details={
                "discount_code": applied_discount.code,
                "reason": exc.reason,
                **exc.params,
            },
        ) from exc


async def _reserve_and_write_lines(
    session: AsyncSession, checkout: _Checkout, order: Order
) -> _SegmentTotals:
    """Reserve each line's stock, under the stock locks, and write its order
    line; return the quantities reserved per segment and origin."""
    line_discounts = checkout.pricing.quote.line_discounts()
    segment_totals: _SegmentTotals = {}

    # Reserve on quantities no concurrent checkout is changing.
    await lock_stock_rows(session, checkout.products_by_id)
    # The live supplier answer, less the reservations committed meanwhile.
    await settle_live_supplier_quantities(
        session,
        list(checkout.products_by_id.values()),
        checkout.live_supplier_quantities,
    )

    for item in checkout.items:
        line_segments = await _write_order_line(
            session, checkout, order=order, item=item, line_discounts=line_discounts
        )
        for segment in line_segments:
            key = JourneyKey(
                segment.segment,
                segment.origin_place_id,
                await _paid_import_route_id(session, checkout, item, segment.segment),
            )
            segment_totals[key] = (
                segment_totals.get(key, Decimal("0.00")) + segment.quantity
            )
    return segment_totals


async def _paid_import_route_id(
    session: AsyncSession,
    checkout: _Checkout,
    item: CartItem,
    segment: FulfillmentSegment,
) -> uuid.UUID | None:
    """The import route the line's price was computed on, for the units it
    carries: the order is then followed on the route that was paid. None for
    goods whose price holds no import freight."""
    if segment is not FulfillmentSegment.VIA_MAIN_WAREHOUSE:
        return None
    context = await PricingContext.for_session(session)
    product = checkout.products_by_id[item.product_id]
    if context.effective_mode(product) is not PricingMode.IMPORT:
        return None
    route = await import_route_for_level(
        session, getattr(item, "import_service_level", None)
    )
    return route.id if route is not None else None


async def _write_order_line(
    session: AsyncSession,
    checkout: _Checkout,
    *,
    order: Order,
    item: CartItem,
    line_discounts: dict[uuid.UUID, Decimal],
) -> list[FulfillmentAllocation]:
    """Reserve one cart line's stock and write its order line, with the
    rates, costs and margin frozen at order time; return its allocations."""
    current_user = checkout.current_user
    product = checkout.products_by_id[item.product_id]
    resolved_tax_rate = await resolve_tax_rate(session, product)
    # Snapshot the *effective* rate: it may come from the category, in
    # which case the product column is NULL and would freeze a wrong 0 —
    # and it is 0 for a domestic origin, whatever the category says.
    resolved_customs_rate_pct = await resolve_effective_customs_rate_pct(
        session, product
    )

    # A service article has no stock to reserve and no supplier to
    # buy from: no allocation, no tracking segment.
    service_line = is_service_product(product)
    line_segments = (
        []
        if service_line
        else await reserve_stock_for_checkout(
            session=session,
            order_id=order.id,
            product=product,
            quantity=item.quantity,
            current_user=current_user,
        )
    )
    line_segments = line_segments or []

    line_notes = format_fulfillment_segments_note(line_segments)

    await crud_order_line.create_draft(
        session=session,
        data=OrderLineCreate(
            order_id=order.id,
            product_id=item.product_id,
            quantity=item.quantity,
            unit_price=item.unit_price,
            discount_amount=line_discounts.get(item.id, Decimal("0.00")),
            notes=line_notes,
            tax_rate_id=(
                resolved_tax_rate.id if resolved_tax_rate is not None else None
            ),
            cost_amount_snapshot=getattr(product, "cost_amount", None),
            cost_currency_snapshot=getattr(product, "cost_currency", None)
            or settings.REFERENCE_CURRENCY,
            fx_rate_used=getattr(item, "fx_rate_used", None),
            customs_rate_pct_snapshot=resolved_customs_rate_pct,
            # The margin of the reference price (product → category
            # → default group); the customer's group then applies its
            # discount or typed price (see group_pricing.py).
            margin_rate_pct_snapshot=await resolve_margin_rate_pct(
                session, product, group=checkout.pricing.reference_group
            ),
            price_group_id_snapshot=getattr(checkout.pricing.price_group, "id", None),
            unit_cost_snapshot=await _unit_cost_snapshot(
                session, product, getattr(item, "import_service_level", None)
            ),
            # The mode the line is really priced on: the one asked may
            # no longer be on offer (the price then falls back on the
            # default route, and the customer re-confirmed it).
            import_service_level=(
                None
                if service_line
                else await line_level(
                    session, getattr(item, "import_service_level", None)
                )
            ),
        ),
        user=current_user,
    )
    return line_segments


def _detach_local_order_from_departure(
    session: AsyncSession, order: Order, segment_totals: _SegmentTotals
) -> None:
    """An order served entirely from the shop's own stock: nothing is bought
    from the supplier, nothing travels with the departure."""
    if getattr(order, "grouped_departure_id", None) is not None and all(
        key.segment is FulfillmentSegment.LOCAL for key in segment_totals
    ):
        order.grouped_departure_id = None
        session.add(order)


async def _link_tracking(
    session: AsyncSession,
    checkout: _Checkout,
    order: Order,
    segment_totals: _SegmentTotals,
) -> None:
    """The order's journey: one tracking per segment and origin, ending on the
    chosen last leg. Best effort, in a savepoint (audit 2026-11): a
    failure used to leave the transaction aborted and the checkout answered
    500."""
    current_user = checkout.current_user
    payload = checkout.payload
    last_leg_route = checkout.pricing.quote.last_leg_route
    if segment_totals:
        try:
            async with session.begin_nested():
                await link_fulfillment_segments_to_tracking(
                    session=session,
                    order_id=order.id,
                    current_user=current_user,
                    shipping_address=payload.shipping_address,
                    shipping_address_id=payload.shipping_address_id,
                    segment_totals=segment_totals,
                    last_leg_route=last_leg_route,
                    last_leg_arranged=checkout.delivery_arranged,
                )
        except Exception as tracking_exc:
            log_structured_event(
                logger,
                level="warning",
                event="checkout_tracking_linkage_failed",
                order_id=order.id,
                error=str(tracking_exc),
            )


async def _create_payment(
    session: AsyncSession, checkout: _Checkout, order: Order
) -> tuple[Payment, PaymentInitiationResult | None]:
    """The payment of the part due now, and the provider's initiation when a
    method was chosen (its API call deferred until after the commit)."""
    current_user = checkout.current_user
    payload = checkout.payload
    quote = checkout.pricing.quote
    payment_kind = KIND_DEPOSIT if quote.payment_plan == PLAN_DEPOSIT else KIND_FULL
    payment_init: PaymentInitiationResult | None = None
    credit_payment = None
    if quote.store_credit_applied > 0:
        # The avoir settles its share of the part due now as a payment of
        # its own; its capture event drives the order once the part is
        # fully covered (right away when nothing is left to charge).
        credit_payment = await store_credit.apply_to_order(
            session,
            order=order,
            user=current_user,
            amount=quote.store_credit_applied,
            kind=payment_kind,
        )
    if credit_payment is not None and quote.amount_due_now <= 0:
        payment = credit_payment
    elif payload.payment_method_id is not None:
        # Single-payment flow: create the payment AND run the provider
        # initiation (CB SmartForm / manual / document) in this same
        # transaction. No separate POST /payments/initiate is needed.
        # On a deposit order only the deposit is charged now; the balance
        # is a second payment asked for at reception.
        payment_init = await initiate_payment_for_method(
            session,
            payment_method_id=payload.payment_method_id,
            amount=quote.amount_due_now,
            currency=checkout.cart.currency,
            order_id=order.id,
            return_url=payload.return_url,
            metadata=None,
            current_user=current_user,
            kind=payment_kind,
            # The card / PayPal call runs after the commit, out of the
            # stock locks (functional audit, D5): a slow provider held
            # every other checkout of the same products.
            defer_api_call=True,
        )
        payment = payment_init.payment
    else:
        # Backward-compatible fallback: a pending placeholder payment to be
        # initiated later via POST /payments/initiate.
        payment_status = await get_or_create_status(
            session, crud_payment_status, _PENDING_PAYMENT_STATUS
        )
        payment = await crud_payment.create_draft(
            session=session,
            data=PaymentCreate(
                amount=quote.amount_due_now,
                currency=checkout.cart.currency,
                order_id=order.id,
                user_id=current_user.id,
            ),
            user=current_user,
        )
        payment.payment_status_id = payment_status.id
        payment.kind = payment_kind
        session.add(payment)
    return payment, payment_init


async def _close_cart(session: AsyncSession, checkout: _Checkout, order: Order) -> None:
    """The cart is ordered: checked out, its lines retired, and the issued
    quote it was rebuilt from won."""
    cart = checkout.cart
    cart.is_checked_out = True
    cart.total_amount = checkout.pricing.quote.total_amount
    session.add(cart)

    if checkout.issued_quote_id is not None:
        # The quote is won: it points at its order and cannot be ordered twice.
        won_quote = await session.get(QuoteRequest, checkout.issued_quote_id)
        if won_quote is not None:
            won_quote.order_id = order.id
            won_quote.status = QuoteRequestStatus.WON.value
            won_quote.handled_at = datetime.now(UTC)
            session.add(won_quote)

    for item in checkout.items:
        item.is_active = False
        session.add(item)


async def _publish_order_created(
    session: AsyncSession,
    checkout: _Checkout,
    *,
    order: Order,
    order_number: str,
    payment: Payment,
    payment_init: PaymentInitiationResult | None,
) -> None:
    """``order.created`` in the outbox, committed with the order."""
    quote = checkout.pricing.quote
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_ORDER_CREATED,
        payload={
            "order_id": str(order.id),
            "order_number": order_number,
            "user_id": str(checkout.current_user.id),
            "payment_id": str(payment.id),
            "total_amount": str(quote.total_amount),
            "currency": checkout.cart.currency,
            "item_count": len(checkout.items),
            # How to pay a manual method (cash at the office, cheque,
            # transfer): repeated in the « commande reçue » e-mail.
            "amount_due_now": str(quote.amount_due_now),
            "payment_instructions": (
                payment_init.instructions if payment_init is not None else None
            ),
        },
        correlation_id=order.id,
    )


async def _commit_order(
    session: AsyncSession, checkout: _Checkout, *, order: Order, payment: Payment
) -> _PlacedOrder:
    """Commit the order transaction; what the response reports of it."""
    cart = checkout.cart
    quote = checkout.pricing.quote
    # Capture ORM-derived values for the response/log BEFORE the commit
    # expires these instances (post-commit attribute access triggers a sync
    # lazy-load → MissingGreenlet). last_leg_route / shipping_cost_summary
    # are not refreshed below, so they must be read here.
    shipping_cost_summary = quote.shipping_cost_summary
    applied_shipping_route_ids = [route.id for route in quote.priced_routes]
    shipping_eta_days = (
        shipping_cost_summary.eta_days if shipping_cost_summary else None
    )
    shipping_carbon_footprint_kg_co2e = (
        shipping_cost_summary.carbon_footprint_kg_co2e
        if shipping_cost_summary
        else None
    )

    await session.commit()

    await session.refresh(order)
    await session.refresh(payment)
    await session.refresh(cart)

    # Read once, while the instances are fresh: the commit and the rollback
    # after it expire them, and reading an expired attribute under asyncio is
    # a lazy load that raises (MissingGreenlet) — a 500 on an order that
    # is already committed.
    return _PlacedOrder(
        order_id=order.id,
        order_number=order.order_number,
        # getattr: the mocked checkouts of the unit suite build a bare order.
        grouped_departure_id=getattr(order, "grouped_departure_id", None),
        payment_id=payment.id,
        cart_id=cart.id,
        currency=cart.currency,
        applied_shipping_route_ids=applied_shipping_route_ids,
        shipping_eta_days=shipping_eta_days,
        shipping_carbon_footprint_kg_co2e=shipping_carbon_footprint_kg_co2e,
    )


# --- After the commit --------------------------------------------------------


async def _start_deferred_payment(
    session: AsyncSession,
    payment_init: PaymentInitiationResult | None,
    *,
    order_id: uuid.UUID,
) -> tuple[PaymentInitiationResult | None, bool]:
    """Run the provider's call deferred out of the stock locks; return the
    initiation and whether the start failed.

    The order and its reservations are committed: a provider that fails now
    leaves an unpaid order the customer pays from its page (« Payer »), never
    a rolled-back checkout with an orphan form.
    """
    if (
        payment_init is None
        or getattr(payment_init, "pending_api_request", None) is None
    ):
        return payment_init, False
    try:
        payment_init = await complete_api_initiation(session, payment_init)
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - the order stands
        await session.rollback()
        logger.warning(
            "Payment start failed for order %s after checkout: %s",
            order_id,
            exc,
        )
        return payment_init, True
    return payment_init, False


async def _checkout_completed(
    started: float, checkout: _Checkout, placed: _PlacedOrder
) -> None:
    """Report a placed order to the checkout metrics and the log."""
    checkout_duration_ms = int((perf_counter() - started) * 1000)
    await observe_checkout_result(
        success=True,
        duration_ms=checkout_duration_ms,
    )
    log_structured_event(
        logger,
        level="info",
        event="checkout_completed",
        order_id=placed.order_id,
        payment_id=placed.payment_id,
        payment_status_token=payment_status_token(placed.payment_id),
        user_id=checkout.user_id,
        amount=checkout.pricing.quote.total_amount,
        currency=placed.currency,
        item_count=len(checkout.items),
        duration_ms=checkout_duration_ms,
    )


async def _checkout_failed(
    started: float,
    *,
    user_id: uuid.UUID,
    error_code: str,
    level: str,
    **fields: Any,
) -> None:
    """Report a checkout that failed inside the order transaction."""
    checkout_duration_ms = int((perf_counter() - started) * 1000)
    await observe_checkout_result(
        success=False,
        duration_ms=checkout_duration_ms,
        error_code=error_code,
    )
    log_structured_event(
        logger,
        level=level,
        event="checkout_failed",
        user_id=user_id,
        error_code=error_code,
        duration_ms=checkout_duration_ms,
        **fields,
    )


def _checkout_response(
    checkout: _Checkout,
    placed: _PlacedOrder,
    *,
    payment_init: PaymentInitiationResult | None,
    payment_start_failed: bool,
) -> CheckoutResponse:
    """The checkout's answer: the amounts, the order, and how to pay it."""
    quote = checkout.pricing.quote
    applied_discount = checkout.pricing.applied_discount
    return CheckoutResponse(
        **quote.deposit_terms(),
        order_id=placed.order_id,
        order_number=placed.order_number,
        grouped_departure_id=placed.grouped_departure_id,
        payment_id=placed.payment_id,
        cart_id=placed.cart_id,
        subtotal_amount=quote.subtotal_amount,
        discount_code=applied_discount.code if applied_discount else None,
        discount_amount=quote.discount_amount,
        shipping_fee_amount=quote.shipping_fee_amount,
        payment_fee_amount=quote.payment_fee_amount,
        total_fees_amount=quote.total_fees_amount,
        total_amount=quote.total_amount,
        currency=placed.currency,
        item_count=len(checkout.items),
        applied_shipping_route_ids=placed.applied_shipping_route_ids,
        shipping_eta_days=placed.shipping_eta_days,
        shipping_carbon_footprint_kg_co2e=placed.shipping_carbon_footprint_kg_co2e,
        shipping_cost_breakdown=quote.shipping_cost_breakdown,
        provider_code=payment_init.provider_code if payment_init else None,
        provider_reference=(payment_init.provider_reference if payment_init else None),
        form_token=payment_init.form_token if payment_init else None,
        server_url=payment_init.server_url if payment_init else None,
        public_key=payment_init.public_key if payment_init else None,
        redirect_url=payment_init.redirect_url if payment_init else None,
        instructions=payment_init.instructions if payment_init else None,
        payment_start_failed=payment_start_failed,
        message="Checkout completed",
    )
