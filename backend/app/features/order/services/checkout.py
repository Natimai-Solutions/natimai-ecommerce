"""Order creation: the checkout of a customer's cart (``POST /cart/checkout``).

``place_order`` turns the cart into an order in one transaction: replay of a
submission already placed (``idempotency_key``), price revalidation, promo
code, the amounts of ``checkout_pricing``, stock reservation
(``stock_reservation``), order lines, the journey
(``shipping/services/order_journey.py``), the payment and the
``order.created`` event. The router only declares the endpoint.
"""

import logging
import uuid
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
from app.features.cart.services.quote import quoted_levels, quoted_prices
from app.features.cart.services.quote_cart import (
    install_quote_in_cart,
    load_convertible_quote,
)
from app.features.departure.crud import crud_grouped_departure
from app.features.discount.services.checkout_discount import (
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
from app.features.order.models.order_status import OrderStatus, OrderStatusCreate
from app.features.order.services.checkout_pricing import (
    deposit_policy_for,
    quote_checkout,
    resolve_checkout_discount,
    settle_discounts,
)
from app.features.order.services.checkout_shipping import delivery_modes_offered
from app.features.order.services.customer_kind import customer_kind_for
from app.features.order.services.fulfillment import (
    FulfillmentSegment,
    format_fulfillment_segments_note,
)
from app.features.order.services.order_number import allocate_order_number
from app.features.order.services.stock_reservation import reserve_stock_for_checkout
from app.features.payment.crud.payment import crud_payment
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment import Payment, PaymentCreate
from app.features.payment.models.payment_status import (
    PaymentStatus,
    PaymentStatusCreate,
)
from app.features.payment.services import store_credit
from app.features.payment.services.deposit import KIND_DEPOSIT, KIND_FULL, PLAN_DEPOSIT
from app.features.payment.services.payment_initiation import (
    PaymentInitiationResult,
    complete_api_initiation,
    initiate_payment_for_method,
)
from app.features.payment.services.status_token import payment_status_token
from app.features.product.models.product import Product, is_service_product
from app.features.product.services.group_pricing import resolve_customer_group
from app.features.product.services.pack_discounts import cart_pack_discounts
from app.features.product.services.pricing import (
    PricingContext,
    resolve_default_price_group,
    resolve_effective_customs_rate_pct,
    resolve_margin_rate_pct,
    resolve_tax_rate,
)
from app.features.shipping.services.import_routes import import_route_for_level
from app.features.shipping.services.order_journey import (
    link_fulfillment_segments_to_tracking,
    link_selected_routes_to_tracking,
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


async def _get_or_create_order_pending_status(session: AsyncSession) -> OrderStatus:
    """Get or create order pending status."""
    status_record = await crud_order_status.get_by_name(
        session,
        name=_PENDING_ORDER_STATUS,
    )
    if status_record is not None:
        return status_record

    return await crud_order_status.create_draft(
        session=session,
        data=OrderStatusCreate(name=_PENDING_ORDER_STATUS),
        user=None,
    )


async def _get_or_create_payment_pending_status(
    session: AsyncSession,
) -> PaymentStatus:
    """Get or create payment pending status."""
    status_record = await crud_payment_status.get_by_name(
        session,
        name=_PENDING_PAYMENT_STATUS,
    )
    if status_record is not None:
        return status_record

    return await crud_payment_status.create_draft(
        session=session,
        data=PaymentStatusCreate(
            name=_PENDING_PAYMENT_STATUS,
            description="Payment created at checkout and awaiting processing",
        ),
        user=None,
    )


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

    # Ordering an issued quote: the cart is rebuilt from the quote, at the
    # quoted prices, whatever the browser or the catalogue say.
    issued_quote_id: uuid.UUID | None = None
    fixed_shipping_fee: Decimal | None = None
    if payload.quote_request_id is not None:
        issued_quote = await load_convertible_quote(
            session, payload.quote_request_id, current_user
        )
        # Read everything now: the cart rebuild commits and expires the row.
        issued_quote_id = issued_quote.id
        fixed_shipping_fee = Decimal(
            str((issued_quote.quote_snapshot or {}).get("shipping_fee_amount") or 0)
        )
        cart_id = cart.id
        await install_quote_in_cart(
            session,
            cart_id=cart_id,
            prices=quoted_prices(issued_quote),
            levels=quoted_levels(issued_quote),
        )
        cart = await crud_cart.get_or_create_active_cart(
            session=session, user_id=user_id
        )
        # The rebuild committed, which expired the account the authentication
        # loaded on this session: the order below reads it again.
        if isinstance(current_user, User):
            await session.refresh(current_user)

    # One checkout per cart. Two submissions at once (double click, two tabs,
    # a retry after a timeout) both read the same open cart and each created
    # an order, its reservations and a payment. The cart row is locked until
    # the order commits; the second request then finds the cart ordered.
    locked_cart = (
        await session.exec(
            select(Cart)
            .where(col(Cart.id) == cart.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    if isinstance(locked_cart, Cart) and (
        locked_cart.is_checked_out or not locked_cart.is_active
    ):
        # The other request was the same submission (a double click): its
        # order is the answer.
        placed = await _order_for_checkout_key(
            session, user_id=user_id, key=checkout_key
        )
        if placed is not None:
            await session.rollback()
            return await _replay_checkout(session, user_id=user_id, order_id=placed)
        raise AppError(
            code="cart.already_checked_out",
            status_code=409,
            message="This order has just been placed.",
            details={"cart_id": str(cart.id)},
        )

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
            allow_quote_only=issued_quote_id is not None,
        )
        products_by_id[item.product_id] = product

    # Ask the supplier what it actually has, rather than trusting a snapshot
    # that can be two hours old. Best-effort: an unreachable supplier leaves
    # the snapshot in place instead of refusing the sale.
    live_supplier_quantities = await refresh_supplier_availability(
        session, list(products_by_id.values())
    )

    # Server-authoritative amounts: a line whose price moved since it was
    # added stops the checkout (the cart is refreshed so the client sees why).
    # A quote is the price the customer was promised: it is billed as is.
    if issued_quote_id is None:
        await _revalidate_checkout_prices(
            session,
            items=items,
            products_by_id=products_by_id,
            currency=cart.currency,
        )

    applied_discount, _ = await resolve_checkout_discount(
        session,
        code=payload.discount_code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=cart.currency,
        strict=True,
    )
    # A code the configurations beat on every line is neither recorded nor
    # consumed; one that wins some lines is credited with those only. An
    # issued quote is billed at its prices: no configuration discount.
    applied_discount, pack_discount, _ = settle_discounts(
        applied_discount,
        None
        if issued_quote_id is not None
        else await cart_pack_discounts(session, items, cart.currency),
    )
    # A delivery is chosen whenever one is offered: when the storefront failed
    # to load the modes, the order left with no delivery_type — no last leg
    # billed, no mode to deliver by (functional audit, November 2026). A
    # quote carries its own shipping fee; an API client names its routes.
    if (
        not payload.delivery_type
        and not payload.shipping_route_ids
        and fixed_shipping_fee is None
        and await delivery_modes_offered(
            session, user_id=user_id, address_id=payload.shipping_address_id
        )
    ):
        raise AppError(
            code="checkout.delivery_type.required",
            status_code=400,
            message="Choose a delivery mode.",
            details={},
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
        shipping_route_ids=payload.shipping_route_ids,
        shipping_preference=payload.shipping_preference,
        discount=applied_discount,
        pack_discount=pack_discount,
        deposit_policy=await deposit_policy_for(session, price_group),
        payment_plan=payload.payment_plan,
        fixed_shipping_fee=fixed_shipping_fee,
        store_credit_available=(
            await store_credit.balance(session, user_id)
            if payload.use_store_credit
            else Decimal("0.00")
        ),
        use_store_credit=payload.use_store_credit,
    )
    selected_routes = quote.selected_routes
    priced_routes = quote.priced_routes
    last_leg_route = quote.last_leg_route
    shipping_cost_summary = quote.shipping_cost_summary
    shipping_cost_breakdown_payload = quote.shipping_cost_breakdown
    subtotal_amount = quote.subtotal_amount
    shipping_fee_amount = quote.shipping_fee_amount
    payment_fee_amount = quote.payment_fee_amount
    total_fees_amount = quote.total_fees_amount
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

    # Acceptation des CGV : refusée ici et pas seulement grisée dans le front,
    # sinon un appel direct à l'API commande sans jamais les accepter.
    # Lue sans cache : la version figée sur la commande est celle en vigueur.
    cgv_version = str(await runtime_settings.get("cgv_version", session, fresh=True))
    if not payload.cgv_accepted:
        raise AppError(
            code="cart.cgv.not_accepted",
            status_code=400,
            message="The terms and conditions of sale must be accepted.",
            details={"cart_id": str(cart.id), "cgv_version": cgv_version},
        )
    cgv_accepted_at = datetime.now(UTC)

    try:
        # Départ groupé ouvert le plus proche (None = boutique classique, ou
        # module « Départs groupés » éteint), du mode d'import de la commande
        # quand toutes ses lignes en portent un seul (audit fonctionnel, D1).
        # Service articles travel with no departure: an order of services
        # only is attached to none (nor, once the stock is reserved below,
        # an order served entirely from local stock).
        shipped_items = [
            item
            for item in items
            if not is_service_product(products_by_id[item.product_id])
        ]
        order_modes = {
            level
            for level in (
                getattr(item, "import_service_level", None) for item in shipped_items
            )
            if level
        }
        departure = (
            await crud_grouped_departure.get_next_open(
                session,
                service_level=order_modes.pop() if len(order_modes) == 1 else None,
            )
            if shipped_items and await module_enabled(session, "grouped_departures")
            else None
        )

        order_status = await _get_or_create_order_pending_status(session)
        address_snapshot, recipient, recipient_phone = await _order_address_snapshot(
            session,
            user_id=user_id,
            address_id=payload.shipping_address_id,
            typed=payload.shipping_address,
        )
        billing_name, billing_address, billing_tax_id = await _billing_snapshot(
            session, user_id=user_id, address_id=payload.billing_address_id
        )
        # Human-readable reference allocated up-front (server-side only — the
        # field is not part of OrderCreate, cf. Order.order_number).
        order_number = await allocate_order_number(session)
        order = await crud_order.create_draft(
            session=session,
            data=OrderCreate(
                user_id=current_user.id,
                order_status_id=order_status.id,
                total_amount=total_amount,
                subtotal_amount=subtotal_amount,
                shipping_fee_amount=shipping_fee_amount,
                payment_fee_amount=payment_fee_amount,
                total_fees_amount=total_fees_amount,
                discount_id=applied_discount.discount_id if applied_discount else None,
                discount_code=applied_discount.code if applied_discount else None,
                discount_amount=quote.discount_amount,
                pack_discount_amount=quote.pack_discount_amount,
                pack_discounts=quote.pack_snapshot(),
                currency=cart.currency,
                shipping_address=address_snapshot,
                shipping_recipient=recipient,
                shipping_phone=recipient_phone,
                billing_name=billing_name,
                billing_address=billing_address,
                billing_tax_id=billing_tax_id,
                shipping_cost_breakdown=shipping_cost_breakdown_payload,
                notes=payload.notes,
                delivery_type=payload.delivery_type,
                grouped_departure_id=departure.id if departure else None,
                cgv_accepted_at=cgv_accepted_at,
                cgv_version=cgv_version,
                locale=request_locale(),
                payment_plan=quote.payment_plan,
                deposit_amount=quote.deposit_amount,
                deposit_fee_amount=quote.deposit_fee_amount,
            ),
            user=current_user,
        )
        order.order_number = order_number
        order.checkout_key = checkout_key
        order.customer_kind = (
            await customer_kind_for(
                session, user_id=current_user.id, billing_tax_id=billing_tax_id
            )
        ).value
        session.add(order)
        if checkout_key:
            # Written now: an attempt of the same submission still running
            # holds the key, so this waits for it and, once it has committed,
            # fails here — before any stock or payment is touched.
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

        # Take the use now, inside the transaction: a refusal (the last use
        # just went to someone else) rolls the whole order back.
        if applied_discount is not None:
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
        line_discounts = quote.line_discounts()

        # Keyed by (segment, origin place) so each distinct origin (own warehouse,
        # supplier A, supplier B…) gets its own tracking with its own first leg.
        segment_totals: dict[tuple[FulfillmentSegment, uuid.UUID | None], Decimal] = {}

        # Reserve on quantities no concurrent checkout is changing.
        await lock_stock_rows(session, products_by_id)
        # The live supplier answer, less the reservations committed meanwhile.
        await settle_live_supplier_quantities(
            session, list(products_by_id.values()), live_supplier_quantities
        )

        for item in items:
            product = products_by_id[item.product_id]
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

            for segment in line_segments:
                key = (segment.segment, segment.origin_place_id)
                segment_totals[key] = (
                    segment_totals.get(key, Decimal("0.00")) + segment.quantity
                )

            line_notes = format_fulfillment_segments_note(line_segments or [])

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
                        session, product, group=reference_group
                    ),
                    price_group_id_snapshot=getattr(price_group, "id", None),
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

        if getattr(order, "grouped_departure_id", None) is not None and all(
            segment is FulfillmentSegment.LOCAL for segment, _place in segment_totals
        ):
            # Served entirely from the shop's own stock: nothing is bought
            # from the supplier, nothing travels with the departure.
            order.grouped_departure_id = None
            session.add(order)

        if selected_routes:
            # The journey ends on the chosen last leg (once), whatever the
            # explicit / preference-selected upstream legs.
            tracking_routes = list(selected_routes)
            if last_leg_route is not None and all(
                route.id != last_leg_route.id for route in tracking_routes
            ):
                tracking_routes.append(last_leg_route)
            # Best effort, in a savepoint (audit 2026-11): a failure used to
            # leave the transaction aborted and the checkout answered 500.
            try:
                async with session.begin_nested():
                    await link_selected_routes_to_tracking(
                        session=session,
                        order_id=order.id,
                        current_user=current_user,
                        shipping_address=payload.shipping_address,
                        shipping_address_id=payload.shipping_address_id,
                        selected_routes=tracking_routes,
                    )
            except Exception as tracking_exc:
                log_structured_event(
                    logger,
                    level="warning",
                    event="checkout_selected_routes_tracking_linkage_failed",
                    order_id=order.id,
                    error=str(tracking_exc),
                )
        elif segment_totals:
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
                    )
            except Exception as tracking_exc:
                log_structured_event(
                    logger,
                    level="warning",
                    event="checkout_tracking_linkage_failed",
                    order_id=order.id,
                    error=str(tracking_exc),
                )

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
                currency=cart.currency,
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
            payment_status = await _get_or_create_payment_pending_status(session)
            payment = await crud_payment.create_draft(
                session=session,
                data=PaymentCreate(
                    amount=quote.amount_due_now,
                    currency=cart.currency,
                    order_id=order.id,
                    user_id=current_user.id,
                ),
                user=current_user,
            )
            payment.payment_status_id = payment_status.id
            payment.kind = payment_kind
            session.add(payment)

        cart.is_checked_out = True
        cart.total_amount = total_amount
        session.add(cart)

        if issued_quote_id is not None:
            # The quote is won: it points at its order and cannot be ordered twice.
            won_quote = await session.get(QuoteRequest, issued_quote_id)
            if won_quote is not None:
                won_quote.order_id = order.id
                won_quote.status = QuoteRequestStatus.WON.value
                won_quote.handled_at = datetime.now(UTC)
                session.add(won_quote)

        for item in items:
            item.is_active = False
            session.add(item)

        await outbox_registry.publish(
            session=session,
            event_type=EVENT_ORDER_CREATED,
            payload={
                "order_id": str(order.id),
                "order_number": order_number,
                "user_id": str(current_user.id),
                "payment_id": str(payment.id),
                "total_amount": str(total_amount),
                "currency": cart.currency,
                "item_count": len(items),
                # How to pay a manual method (cash at the office, cheque,
                # transfer): repeated in the « commande reçue » e-mail.
                "amount_due_now": str(quote.amount_due_now),
                "payment_instructions": (
                    payment_init.instructions if payment_init is not None else None
                ),
            },
            correlation_id=order.id,
        )

        # Capture ORM-derived values for the response/log BEFORE the commit
        # expires these instances (post-commit attribute access triggers a sync
        # lazy-load → MissingGreenlet). selected_routes / shipping_cost_summary
        # are not refreshed below, so they must be read here.
        applied_shipping_route_ids = [route.id for route in priced_routes]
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
        # below expire them, and reading an expired attribute under asyncio is
        # a lazy load that raises (MissingGreenlet) — a 500 on an order that
        # is already committed.
        order_id = order.id
        order_number_out = order.order_number
        # getattr: the mocked checkouts of the unit suite build a bare order.
        grouped_departure_id = getattr(order, "grouped_departure_id", None)
        payment_id = payment.id
        cart_id = cart.id
        cart_currency = cart.currency

        payment_start_failed = False
        if (
            payment_init is not None
            and getattr(payment_init, "pending_api_request", None) is not None
        ):
            # The order and its reservations are committed: a provider that
            # fails now leaves an unpaid order the customer pays from its page
            # (« Payer »), never a rolled-back checkout with an orphan form.
            try:
                payment_init = await complete_api_initiation(session, payment_init)
                await session.commit()
            except Exception as exc:  # noqa: BLE001 - the order stands
                await session.rollback()
                payment_start_failed = True
                logger.warning(
                    "Payment start failed for order %s after checkout: %s",
                    order_id,
                    exc,
                )

        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=True,
            duration_ms=checkout_duration_ms,
        )
        log_structured_event(
            logger,
            level="info",
            event="checkout_completed",
            order_id=order_id,
            payment_id=payment_id,
            payment_status_token=payment_status_token(payment_id),
            user_id=user_id,
            amount=total_amount,
            currency=cart_currency,
            item_count=len(items),
            duration_ms=checkout_duration_ms,
        )

        return CheckoutResponse(
            **quote.deposit_terms(),
            order_id=order_id,
            order_number=order_number_out,
            grouped_departure_id=grouped_departure_id,
            payment_id=payment_id,
            cart_id=cart_id,
            subtotal_amount=subtotal_amount,
            discount_code=applied_discount.code if applied_discount else None,
            discount_amount=quote.discount_amount,
            shipping_fee_amount=shipping_fee_amount,
            payment_fee_amount=payment_fee_amount,
            total_fees_amount=total_fees_amount,
            total_amount=total_amount,
            currency=cart_currency,
            item_count=len(items),
            applied_shipping_route_ids=applied_shipping_route_ids,
            shipping_eta_days=shipping_eta_days,
            shipping_carbon_footprint_kg_co2e=shipping_carbon_footprint_kg_co2e,
            shipping_cost_breakdown=shipping_cost_breakdown_payload,
            provider_code=payment_init.provider_code if payment_init else None,
            provider_reference=(
                payment_init.provider_reference if payment_init else None
            ),
            form_token=payment_init.form_token if payment_init else None,
            server_url=payment_init.server_url if payment_init else None,
            public_key=payment_init.public_key if payment_init else None,
            redirect_url=payment_init.redirect_url if payment_init else None,
            instructions=payment_init.instructions if payment_init else None,
            payment_start_failed=payment_start_failed,
            message="Checkout completed",
        )

    except AppError as exc:
        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=False,
            duration_ms=checkout_duration_ms,
            error_code=exc.code,
        )
        log_structured_event(
            logger,
            level="warning",
            event="checkout_failed",
            user_id=user_id,
            error_code=exc.code,
            duration_ms=checkout_duration_ms,
        )
        await session.rollback()
        raise
    except Exception as exc:
        checkout_duration_ms = int((perf_counter() - checkout_started) * 1000)
        await observe_checkout_result(
            success=False,
            duration_ms=checkout_duration_ms,
            error_code="internal_error",
        )
        log_structured_event(
            logger,
            level="error",
            event="checkout_failed",
            user_id=user_id,
            error_code="internal_error",
            error=str(exc),
            duration_ms=checkout_duration_ms,
        )
        await session.rollback()
        raise AppError(
            code="cart.checkout.failed",
            status_code=500,
            message="The order could not be placed. Try again in a moment.",
            details={"reason": type(exc).__name__},
        ) from exc
