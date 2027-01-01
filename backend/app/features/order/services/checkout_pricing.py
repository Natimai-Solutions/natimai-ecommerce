"""What a checkout bills (``CheckoutQuote``), computed once for the recap and
the order.

``quote_checkout`` resolves the routes and the amounts of a cart (shipping,
customs declaration, payment fee, deposit, store credit) without writing;
``cart_checkout_quote`` answers ``GET /cart/me/checkout-quote`` with it and
``place_order`` bills it, so the recap the customer reads is the debit. The
promo code is priced here too: strictly at the checkout, with a limit on
refusals for the recap.
"""

import logging
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.rate_limit import hit_rate_limit, release_rate_limit_hit, shared_redis
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.models.cart import (
    CartItem,
    CheckoutPackDiscount,
    CheckoutQuoteResponse,
)
from app.features.cart.services.line_pricing import get_active_product_or_404
from app.features.cart.services.quote import QuotedDelivery, quoted_delivery
from app.features.cart.services.quote_cart import (
    load_convertible_quote,
    quote_lines_as_items,
)
from app.features.discount.services.checkout_discount import (
    AppliedDiscount,
    DiscountRefused,
    resolve_coupon,
)
from app.features.order.services.checkout_shipping import (
    check_quoted_delivery,
    compute_checkout_declared_value_and_weight,
    customs_declaration_fees,
    destination_chain_for_address,
    lines_of,
    load_user_address,
    resolve_last_leg_route,
)
from app.features.payment.models.payment_method import PaymentMethod
from app.features.payment.services import store_credit
from app.features.payment.services.deposit import (
    PLAN_DEPOSIT,
    PLAN_FULL,
    DepositPolicy,
    choose_plan,
    deposit_fee,
    deposit_split,
)
from app.features.product.models.product import Product, is_service_product
from app.features.product.services.group_pricing import resolve_customer_group
from app.features.product.services.pack_discounts import (
    PackDiscounts,
    cart_pack_discounts,
    combine_line_discounts,
    settle_line_discounts,
)
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.services import (
    CustomsDeclarationFee,
    ShippingCostSummary,
    calculate_shipping_for_routes,
    fixed_fee_summary,
    serialize_shipping_cost_summary,
)
from app.features.system.modules import module_enabled
from app.features.user.models.user import User
from app.utils.money import quantize_amount

logger = logging.getLogger(__name__)


def _snapshot_checkout_amounts(
    *,
    items: list[CartItem],
    currency: str,
    shipping_fee_amount: Decimal,
    payment_fee_amount: Decimal,
    discount_amount: Decimal = Decimal("0.00"),
    deposit_fee_amount: Decimal = Decimal("0.00"),
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Subtotal (gross lines), fees, and the total net of the promo discount.

    The deposit fee, when any, is part of the fees total and so of the total;
    the promo discount comes off the lines only, never off the fees.
    """
    subtotal_amount = sum(
        (item.unit_price * item.quantity for item in items),
        Decimal("0.00"),
    )
    subtotal_amount = quantize_amount(subtotal_amount, currency)

    shipping_fee = quantize_amount(shipping_fee_amount, currency)
    payment_fee = quantize_amount(payment_fee_amount, currency)
    total_fees_amount = quantize_amount(
        shipping_fee + payment_fee + quantize_amount(deposit_fee_amount, currency),
        currency,
    )
    discount = min(quantize_amount(discount_amount, currency), subtotal_amount)
    total_amount = quantize_amount(
        subtotal_amount - discount + total_fees_amount, currency
    )

    return (
        subtotal_amount,
        shipping_fee,
        payment_fee,
        total_fees_amount,
        total_amount,
    )


async def _resolve_payment_fee(
    session: AsyncSession,
    *,
    payment_method_id: uuid.UUID | None,
    currency: str,
) -> Decimal:
    """Read the payment fee from the chosen method, never from the client.

    The storefront used to send ``payment_fee_amount`` and the backend took it
    at face value, so the amount charged for the payment method was decided by
    the caller. The fee is a property of the method — it is read here.
    """
    if payment_method_id is None:
        return Decimal("0.00")

    method = await session.get(PaymentMethod, payment_method_id)
    if method is None:
        # Not our error to raise: initiate_payment_for_method reports the
        # unknown/ineligible method with its own contract.
        return Decimal("0.00")
    return quantize_amount(method.fee, currency)


async def deposit_policy_for(session: AsyncSession, group: Any) -> DepositPolicy:
    """The group's deposit policy — none while the deposits module is off."""
    if not await module_enabled(session, "deposits"):
        return DepositPolicy()
    return DepositPolicy.of(group)


@dataclass(frozen=True)
class CheckoutQuote:
    """Everything the checkout bills, computed once and shared with the quote
    endpoint so the recap the customer reads is the amount debited."""

    currency: str
    declared_value: Decimal
    total_weight_kg: Decimal
    last_leg_route: ShippingRoute | None
    priced_routes: list[ShippingRoute]
    declaration_fees: list[CustomsDeclarationFee]
    shipping_cost_summary: ShippingCostSummary | None
    shipping_cost_breakdown: dict[str, Any] | None
    subtotal_amount: Decimal
    shipping_fee_amount: Decimal
    payment_fee_amount: Decimal
    total_fees_amount: Decimal
    total_amount: Decimal
    #: Promo code applied (validated and priced server-side), if any.
    discount: AppliedDiscount | None = None
    #: Configurations the cart holds whole (lot D2), and what they take off.
    pack_discount: PackDiscounts | None = None

    def line_discounts(self) -> dict[uuid.UUID, Decimal]:
        """Per cart line, the promo code's or the configuration's discount,
        whichever is larger (they never stack)."""
        return combine_line_discounts(
            self.discount.line_amounts if self.discount is not None else None,
            self.pack_discount.lines if self.pack_discount is not None else None,
        )

    @property
    def discount_amount(self) -> Decimal:
        """What the promo code and the configurations take off the lines."""
        return sum(self.line_discounts().values(), Decimal("0.00"))

    @property
    def pack_discount_amount(self) -> Decimal:
        """The configurations' part of ``discount_amount`` (once settled by
        :func:`settle_discounts`, the rest is the promo code's)."""
        return (
            self.pack_discount.amount
            if self.pack_discount is not None
            else Decimal("0.00")
        )

    def pack_snapshot(self) -> list[dict[str, Any]] | None:
        """The configurations frozen on the order (``orders.pack_discounts``)."""
        if self.pack_discount is None or not self.pack_discount.packs:
            return None
        return [applied.snapshot() for applied in self.pack_discount.packs]

    def pack_lines(self) -> list[CheckoutPackDiscount]:
        """The configurations of the quote's response, what each takes off."""
        return [
            CheckoutPackDiscount(
                pack_id=applied.pack_id,
                name=applied.name,
                slug=applied.slug,
                times=applied.times,
                discount_pct=applied.discount_pct,
                amount=applied.amount,
            )
            for applied in (self.pack_discount.packs if self.pack_discount else [])
        ]

    # Deposit terms (all zero / "full" when the customer pays everything now).
    payment_plan: str = PLAN_FULL
    deposit_policy: DepositPolicy = DepositPolicy()
    deposit_fee_amount: Decimal = Decimal("0.00")
    deposit_amount: Decimal = Decimal("0.00")
    balance_amount: Decimal = Decimal("0.00")
    # Store credit: the balance, and the share of the part due now it settles.
    store_credit_available: Decimal = Decimal("0.00")
    store_credit_applied: Decimal = Decimal("0.00")

    def deposit_terms(self) -> dict[str, Any]:
        """The ``DepositTerms`` fields of the quote / checkout responses."""
        return {
            "payment_plan": self.payment_plan,
            "deposit_available": self.deposit_policy.available,
            "deposit_required": self.deposit_policy.required,
            "deposit_pct": self.deposit_policy.pct,
            "deposit_fee_amount": self.deposit_fee_amount,
            "deposit_amount": self.deposit_amount,
            "balance_amount": self.balance_amount,
            "store_credit_available": self.store_credit_available,
            "store_credit_applied": self.store_credit_applied,
            "amount_due_now": self.amount_due_now,
        }

    @property
    def part_due_now(self) -> Decimal:
        """The part settled at checkout: the deposit, or the total."""
        return (
            self.deposit_amount
            if self.payment_plan == PLAN_DEPOSIT
            else self.total_amount
        )

    @property
    def amount_due_now(self) -> Decimal:
        """What the payment initiated at checkout must carry, credit deducted."""
        return self.part_due_now - self.store_credit_applied

    @property
    def customs_declaration_fee_total(self) -> Decimal:
        """Part of the shipping fee owed to the customs declaration."""
        if self.shipping_cost_summary is None:
            return Decimal("0.00")
        return quantize_amount(
            sum(
                (
                    fee.amount
                    for fee in self.shipping_cost_summary.customs_declaration_fees
                ),
                Decimal("0"),
            ),
            self.currency,
        )

    @property
    def free_shipping_applied(self) -> bool:
        """The franco zeroed the last leg."""
        return bool(
            self.last_leg_route is not None
            and self.shipping_cost_summary is not None
            and any(
                segment.route_id == self.last_leg_route.id
                and segment.free_shipping_applied
                for segment in self.shipping_cost_summary.breakdown
            )
        )

    @property
    def shipping_eta_days(self) -> int | None:
        """Summed ETA of the priced legs, when every leg has one."""
        return (
            self.shipping_cost_summary.eta_days
            if self.shipping_cost_summary is not None
            else None
        )


#: The promo code gives nothing once the configurations are taken into
#: account (each line it covers is won by a configuration): not applied, not
#: consumed, and the quote says so (``discount_notice_code``).
DISCOUNT_OVERRIDDEN_BY_CONFIGURATION = "overridden_by_configuration"


def settle_discounts(
    discount: AppliedDiscount | None, packs: PackDiscounts | None
) -> tuple[AppliedDiscount | None, PackDiscounts | None, bool]:
    """Give each line to the promo code or the configuration that wins it.

    Returns the code reduced to what it really takes off (``None`` when it
    takes nothing off), the configurations reduced likewise, and whether the
    code was dropped because the configurations beat it on every line.
    """
    if discount is None or packs is None:
        return discount, packs, False
    code_lines, settled = settle_line_discounts(discount.line_amounts, packs)
    amount = sum(code_lines.values(), Decimal("0.00"))
    if amount <= Decimal("0"):
        return None, settled, True
    return replace(discount, amount=amount, line_amounts=code_lines), settled, False


async def quote_checkout(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    currency: str,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    shipping_address_id: uuid.UUID | None,
    delivery_type: str | None,
    payment_method_id: uuid.UUID | None,
    pickup_place_id: uuid.UUID | None = None,
    discount: AppliedDiscount | None = None,
    deposit_policy: DepositPolicy | None = None,
    payment_plan: str | None = None,
    fixed_shipping_fee: Decimal | None = None,
    delivery_quoted: QuotedDelivery | None = None,
    store_credit_available: Decimal = Decimal("0.00"),
    use_store_credit: bool = False,
    pack_discount: PackDiscounts | None = None,
) -> CheckoutQuote:
    """Resolve the routes and the amounts of a checkout (no writes).

    One function for the quote (``GET /cart/me/checkout-quote``) and the
    order (``POST /cart/checkout``): the storefront recap can only differ from
    the debited amount if they diverge, so they cannot.

    Raises ``checkout.delivery_type.unavailable`` when the chosen delivery
    mode does not serve the address' destination, ``quote.delivery_mismatch``
    when it is not the one the issued quote was made for, and
    ``checkout.deposit.unavailable`` when a deposit is asked for outside the
    customer's policy.
    """
    policy = deposit_policy or DepositPolicy()
    plan = choose_plan(policy, payment_plan)
    declared_value, total_weight_kg = compute_checkout_declared_value_and_weight(
        items=items,
        products_by_id=products_by_id,
    )

    # The last leg (zone C) is the route behind the customer's delivery_type. It
    # must serve the shipping address' destination (île → archipel → pays) or be
    # always_available; a delivery_type that does not resolve is rejected
    # instead of silently skipping the tariff.
    checkout_address = await load_user_address(
        session, user_id=user_id, address_id=shipping_address_id
    )
    destination_chain = await destination_chain_for_address(
        session, address=checkout_address
    )
    ships_nothing = bool(items) and all(
        is_service_product(products_by_id[item.product_id]) for item in items
    )
    # Only once chosen: the recap renders before the address and the mode are
    # (the order itself requires them, ``_require_delivery``).
    if delivery_quoted is not None and delivery_type and not ships_nothing:
        check_quoted_delivery(
            delivery_quoted,
            delivery_type=delivery_type,
            pickup_place_id=pickup_place_id,
            destination_chain=destination_chain,
        )
    last_leg_route = await resolve_last_leg_route(
        session,
        delivery_type=delivery_type,
        destination_chain=destination_chain,
        pickup_place_id=pickup_place_id,
    )
    if delivery_type and last_leg_route is None:
        raise AppError(
            code="checkout.delivery_type.unavailable",
            status_code=400,
            message=("This delivery mode is not offered for this destination."),
            details={
                "delivery_type": delivery_type,
                "pickup_place_id": str(pickup_place_id) if pickup_place_id else None,
                "shipping_address_id": (
                    str(shipping_address_id) if shipping_address_id else None
                ),
            },
        )

    # The last leg is the only route billed here: the import leg is in the unit
    # price, the legs in between are the shop's. Services only (installation,
    # configuration…): nothing ships, so no route is billed nor tracked.
    priced_routes = (
        [last_leg_route] if last_leg_route is not None and not ships_nothing else []
    )

    # Per-declaration customs charges: once per shipment, whatever the routing
    # and the number of lines (F3) — none when nothing crosses customs.
    # An issued quote's fee is the whole delivery, the declaration included.
    declaration_fees = (
        await customs_declaration_fees(session, lines_of(items, products_by_id))
        if fixed_shipping_fee is None
        else []
    )

    shipping_cost_summary: ShippingCostSummary | None = None
    shipping_cost_breakdown: dict[str, Any] | None = None
    # Nothing to price (no route, no customs): the delivery is free. Never a
    # fee the caller sends — that would let it set its own shipping price.
    shipping_fee_input = Decimal("0.00")
    if priced_routes or declaration_fees:
        shipping_cost_summary = calculate_shipping_for_routes(
            routes=priced_routes,
            total_weight_kg=total_weight_kg,
            declared_value=declared_value,
            currency=currency,
            customs_declaration_fees=declaration_fees,
        )
        shipping_fee_input = shipping_cost_summary.total_fee
        shipping_cost_breakdown = serialize_shipping_cost_summary(shipping_cost_summary)
    # An issued quote names its own delivery fee: the route is still resolved
    # (tracking, pickup place, delay), its tariff is not billed, and the
    # recap shows the fee billed.
    if fixed_shipping_fee is not None:
        shipping_fee_input = fixed_shipping_fee
        shipping_cost_summary = fixed_fee_summary(
            calculate_shipping_for_routes(
                routes=priced_routes,
                total_weight_kg=total_weight_kg,
                declared_value=declared_value,
                currency=currency,
            ),
            fixed_shipping_fee,
        )
        shipping_cost_breakdown = serialize_shipping_cost_summary(shipping_cost_summary)

    # The fee belongs to the payment method, never to the caller.
    resolved_payment_fee = await _resolve_payment_fee(
        session,
        payment_method_id=payment_method_id,
        currency=currency,
    )
    discount_amount = sum(
        combine_line_discounts(
            discount.line_amounts if discount is not None else None,
            pack_discount.lines if pack_discount is not None else None,
        ).values(),
        Decimal("0.00"),
    )
    # The deposit fee is a share of what the order would cost without it
    # (promo discount included: the fee follows what is actually billed).
    deposit_fee_amount = Decimal("0.00")
    if plan == PLAN_DEPOSIT:
        base_total = _snapshot_checkout_amounts(
            items=items,
            currency=currency,
            shipping_fee_amount=shipping_fee_input,
            payment_fee_amount=resolved_payment_fee,
            discount_amount=discount_amount,
        )[4]
        deposit_fee_amount = deposit_fee(policy, base_total, currency)
    (
        subtotal_amount,
        shipping_fee_amount,
        payment_fee_amount,
        total_fees_amount,
        total_amount,
    ) = _snapshot_checkout_amounts(
        items=items,
        currency=currency,
        shipping_fee_amount=shipping_fee_input,
        payment_fee_amount=resolved_payment_fee,
        discount_amount=discount_amount,
        deposit_fee_amount=deposit_fee_amount,
    )
    deposit_amount = balance_amount = Decimal("0.00")
    if plan == PLAN_DEPOSIT:
        deposit_amount, balance_amount = deposit_split(policy, total_amount, currency)
    # The credit settles the part due now, up to what the customer has; the
    # rest of the credit stays on the account.
    part_due_now = deposit_amount if plan == PLAN_DEPOSIT else total_amount
    credit_applied = (
        min(quantize_amount(store_credit_available, currency), part_due_now)
        if use_store_credit
        else Decimal("0.00")
    )

    return CheckoutQuote(
        payment_plan=plan,
        deposit_policy=policy,
        deposit_fee_amount=deposit_fee_amount,
        deposit_amount=deposit_amount,
        balance_amount=balance_amount,
        store_credit_available=quantize_amount(store_credit_available, currency),
        store_credit_applied=credit_applied,
        currency=currency,
        declared_value=declared_value,
        total_weight_kg=total_weight_kg,
        last_leg_route=last_leg_route,
        priced_routes=priced_routes,
        declaration_fees=declaration_fees,
        shipping_cost_summary=shipping_cost_summary,
        shipping_cost_breakdown=shipping_cost_breakdown,
        subtotal_amount=subtotal_amount,
        shipping_fee_amount=shipping_fee_amount,
        payment_fee_amount=payment_fee_amount,
        total_fees_amount=total_fees_amount,
        total_amount=total_amount,
        discount=discount,
        pack_discount=pack_discount,
    )


async def resolve_checkout_discount(
    session: AsyncSession,
    *,
    code: str | None,
    user_id: uuid.UUID,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
    strict: bool,
) -> tuple[AppliedDiscount | None, str | None]:
    """Price the promo code for this cart.

    ``strict`` (the checkout) turns a refusal into a 400; the quote keeps the
    reason as text so the recap can say why the code was not applied.
    """
    if not code or not code.strip():
        return None, None
    if strict:
        # The checkout serialises a customer's orders with a code (audit
        # 2026-11): two checkouts at once each counted the other's use as not
        # there yet, and « one per customer » was used twice. The lock holds
        # until the order is committed, then the next one counts it.
        await session.exec(
            select(User.id).where(col(User.id) == user_id).with_for_update()
        )
    try:
        applied = await resolve_coupon(
            session,
            code=code,
            user_id=user_id,
            items=items,
            products_by_id=products_by_id,
            currency=currency,
        )
    except DiscountRefused as exc:
        if strict:
            raise AppError(
                code="checkout.discount.refused",
                status_code=400,
                message=exc.message,
                details={"discount_code": code, "reason": exc.reason, **exc.params},
            ) from exc
        return None, exc.message
    return applied, None


#: Refused promo codes a customer may try through the quote per window
#: (audit 2026-11, S7). The quote is re-requested on every checkout change,
#: so only the refusals count: a customer re-pricing a valid code is never
#: throttled, while guessing codes (each answer says unknown / expired /
#: exhausted) stops after a few attempts.
QUOTE_COUPON_FAILURES_LIMIT = 10


#: Refusals that tell an existing code from a made-up one.
QUOTE_COUPON_GUESS_REASONS: frozenset[str] = frozenset(
    {"unknown", "expired", "exhausted", "not_started"}
)


QUOTE_COUPON_FAILURES_WINDOW_SECONDS = 600


QUOTE_COUPON_THROTTLED_MESSAGE = (
    "Too many promo codes refused: try again in a few minutes."
)


async def _quote_discount_throttled(
    session: AsyncSession,
    *,
    code: str | None,
    user_id: uuid.UUID,
    items: list[CartItem],
    products_by_id: dict[uuid.UUID, Product],
    currency: str,
) -> tuple[AppliedDiscount | None, DiscountRefused | None]:
    """``resolve_checkout_discount`` for the quote, with a limit on refusals.

    Over the limit the code is not looked up at all: the quote is priced
    without it and says why, so it no longer tells a valid code from an
    unknown one. ``POST /cart/checkout`` keeps its own per-IP limit.
    """
    if not code or not code.strip():
        return None, None
    key = f"coupon_quote:{user_id}"
    # Distinct codes are counted, not answers: the quote is re-asked at every
    # change of the checkout, and ten re-quotes of the same expired code
    # locked every code out for 10 minutes (review of 17/11/2026). A code
    # already refused tells nothing new: looked up again, not counted.
    refused_key = f"coupon_quote_refused:{user_id}"
    normalized = code.strip().upper()
    already_refused = await _code_refused_before(refused_key, normalized)
    # Counted before the lookup, given back unless the code was a guess: read
    # first and counted after, a burst of parallel quotes all passed the
    # check and tried hundreds of codes in one window.
    if not already_refused and await hit_rate_limit(
        key,
        limit=QUOTE_COUPON_FAILURES_LIMIT,
        window_seconds=QUOTE_COUPON_FAILURES_WINDOW_SECONDS,
    ):
        return None, DiscountRefused("throttled", QUOTE_COUPON_THROTTLED_MESSAGE)
    reason: str | None = None
    refusal: DiscountRefused | None = None
    try:
        applied = await resolve_coupon(
            session,
            code=code,
            user_id=user_id,
            items=items,
            products_by_id=products_by_id,
            currency=currency,
        )
    except DiscountRefused as exc:
        applied, refusal, reason = None, exc, exc.reason
    if already_refused:
        return applied, refusal
    if reason not in QUOTE_COUPON_GUESS_REASONS:
        # A valid code, or one refused for this cart (minimum not reached,
        # already used…): the customer re-quotes at every change of the cart
        # and must not be locked out of their own code.
        await release_rate_limit_hit(key)
    else:
        await _remember_refused_code(refused_key, normalized)
    return applied, refusal


async def _code_refused_before(key: str, code: str) -> bool:
    try:
        return bool(await shared_redis().sismember(key, code))  # type: ignore[misc]
    except Exception:  # noqa: BLE001 - unknown: counted, the safe side
        return False


async def _remember_refused_code(key: str, code: str) -> None:
    try:
        async with shared_redis().pipeline(transaction=True) as pipe:
            pipe.sadd(key, code)
            pipe.expire(key, QUOTE_COUPON_FAILURES_WINDOW_SECONDS)
            await pipe.execute()
    except Exception:  # noqa: BLE001 - not remembered: counted again
        logger.warning("refused promo code not remembered", exc_info=True)


async def cart_checkout_quote(
    session: AsyncSession,
    *,
    current_user: User,
    address_id: uuid.UUID | None,
    delivery_type: str | None,
    payment_method_id: uuid.UUID | None,
    pickup_place_id: uuid.UUID | None = None,
    discount_code: str | None = None,
    payment_plan: str | None = None,
    quote_request_id: uuid.UUID | None = None,
    use_store_credit: bool = False,
) -> CheckoutQuoteResponse:
    """The amounts ``POST /cart/checkout`` will bill for the current backend
    cart and these choices — same computation, so the recap is the debit.

    Read-only: nothing is reserved, revalidated or written. An empty cart
    quotes zero rather than failing, so the recap can render early.
    """
    user_id = current_user.id
    cart = await crud_cart.get_active_cart_by_user(session=session, user_id=user_id)
    currency = cart.currency if cart is not None else settings.REFERENCE_CURRENCY
    zero = quantize_amount(Decimal("0"), currency)
    policy = await deposit_policy_for(
        session, await resolve_customer_group(session, current_user)
    )
    credit_available = await store_credit.balance(session, user_id)
    if cart is None:
        return CheckoutQuoteResponse(
            currency=currency,
            subtotal_amount=zero,
            shipping_fee_amount=zero,
            payment_fee_amount=zero,
            total_fees_amount=zero,
            total_amount=zero,
            delivery_type=delivery_type,
            payment_plan=choose_plan(policy, payment_plan),
            deposit_available=policy.available,
            deposit_required=policy.required,
            deposit_pct=policy.pct,
            store_credit_available=credit_available,
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    fixed_shipping_fee: Decimal | None = None
    delivery_quoted: QuotedDelivery | None = None
    # isinstance: called directly (tests) the FastAPI defaults are Query objects.
    if isinstance(quote_request_id, uuid.UUID):
        issued = await load_convertible_quote(session, quote_request_id, current_user)
        fixed_shipping_fee = Decimal(
            str((issued.quote_snapshot or {}).get("shipping_fee_amount") or 0)
        )
        delivery_quoted = quoted_delivery(issued)
        # The checkout rebuilds the cart from the quote: the recap prices the
        # quote's lines, not the cart's (a quantity or a mode changed on the
        # cart page since does not reach the debit, so not the recap either).
        items = await quote_lines_as_items(session, cart_id=cart.id, quote=issued)
    products_by_id: dict[uuid.UUID, Product] = {}
    for item in items:
        products_by_id[item.product_id] = await get_active_product_or_404(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            # The recap of an issued quote: its articles may be sold on quote.
            allow_quote_only=isinstance(quote_request_id, uuid.UUID),
        )

    applied_discount, refusal = await _quote_discount_throttled(
        session,
        code=discount_code,
        user_id=user_id,
        items=items,
        products_by_id=products_by_id,
        currency=currency,
    )
    # An issued quote is billed at its prices: no configuration discount.
    applied_discount, pack_discount, overridden = settle_discounts(
        applied_discount,
        None
        if fixed_shipping_fee is not None
        else await cart_pack_discounts(session, items, cart.currency),
    )
    quote = await quote_checkout(
        session,
        user_id=user_id,
        currency=currency,
        items=items,
        products_by_id=products_by_id,
        shipping_address_id=address_id,
        delivery_type=delivery_type,
        payment_method_id=payment_method_id,
        # isinstance: called directly (tests) the FastAPI default is a Query.
        pickup_place_id=(
            pickup_place_id if isinstance(pickup_place_id, uuid.UUID) else None
        ),
        discount=applied_discount,
        deposit_policy=policy,
        payment_plan=payment_plan,
        fixed_shipping_fee=fixed_shipping_fee,
        delivery_quoted=delivery_quoted,
        store_credit_available=credit_available,
        use_store_credit=use_store_credit is True,
        pack_discount=pack_discount,
    )
    return CheckoutQuoteResponse(
        **quote.deposit_terms(),
        currency=quote.currency,
        subtotal_amount=quote.subtotal_amount,
        shipping_fee_amount=quote.shipping_fee_amount,
        customs_declaration_fee=quote.customs_declaration_fee_total,
        payment_fee_amount=quote.payment_fee_amount,
        total_fees_amount=quote.total_fees_amount,
        discount_code=applied_discount.code if applied_discount else None,
        discount_amount=quote.discount_amount,
        discount_label=applied_discount.label if applied_discount else None,
        discount_error=refusal.message if refusal else None,
        pack_discount_amount=quote.pack_discount_amount,
        packs=quote.pack_lines(),
        discount_notice_code=(
            DISCOUNT_OVERRIDDEN_BY_CONFIGURATION if overridden else None
        ),
        discount_error_code=refusal.reason if refusal else None,
        discount_error_details=refusal.params if refusal else None,
        total_amount=quote.total_amount,
        delivery_type=delivery_type,
        shipping_eta_days=quote.shipping_eta_days,
        free_shipping_applied=quote.free_shipping_applied,
        shipping_cost_breakdown=quote.shipping_cost_breakdown,
    )
