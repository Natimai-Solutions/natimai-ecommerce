"""An issued quote ordered from the cart: the customer's quote, checked, and
its lines at the quoted prices (« Commander » on a quote, and its checkout).
"""

import uuid
from decimal import Decimal

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.cart.crud.cart import crud_cart_item
from app.features.cart.models.cart import CartItem
from app.features.cart.models.quote_request import QuoteRequest
from app.features.cart.services.line_pricing import (
    get_active_product_or_404,
    line_level,
)
from app.features.cart.services.quote import (
    check_convertible,
    owns_quote,
    quoted_levels,
    quoted_prices,
)
from app.features.product.models.product import Product
from app.features.user.models.user import User


async def my_quote_or_404(
    session: AsyncSession, quote_id: uuid.UUID, current_user: User
) -> QuoteRequest:
    """A quote of the customer (by account, or by a proven address for a
    request made before signing up); a foreign one reads as missing."""
    quote = await session.get(QuoteRequest, quote_id)
    if quote is None or not owns_quote(quote, current_user):
        raise AppError(
            code="quote.not_found",
            status_code=404,
            message="Quote not found.",
            details={"quote_request_id": str(quote_id)},
        )
    return quote


async def load_convertible_quote(
    session: AsyncSession, quote_id: uuid.UUID, current_user: User
) -> QuoteRequest:
    quote = await my_quote_or_404(session, quote_id, current_user)
    check_convertible(quote, user=current_user)
    return quote


async def install_quote_in_cart(
    session: AsyncSession,
    *,
    cart_id: uuid.UUID,
    prices: dict[uuid.UUID, tuple[int, Decimal]],
    levels: dict[uuid.UUID, str | None] | None = None,
) -> list[CartItem]:
    """Replace the cart content with the quote's lines (``quoted_prices``) at
    the quoted prices, each on the import mode it was quoted on
    (``quoted_levels``). Commits (the cart CRUD does), so the caller reads
    what it needs from the quote *before* calling."""
    line_levels = {
        product_id: await line_level(session, level)
        for product_id, level in (levels or {}).items()
    }
    entries: list[tuple[Product, int]] = []
    for product_id, (quantity, _price) in prices.items():
        entries.append(
            # Priced by the quote below, not by the customer's group.
            (
                await get_active_product_or_404(
                    session, product_id=product_id, allow_quote_only=True
                ),
                quantity,
            )
        )
    items = await crud_cart_item.replace_cart_items(
        session, cart_id=cart_id, entries=entries, levels=line_levels
    )
    for item in items:
        item.unit_price = prices[item.product_id][1]
        session.add(item)
    await session.commit()
    for item in items:
        await session.refresh(item)
    return items


async def quote_lines_as_items(
    session: AsyncSession, *, cart_id: uuid.UUID, quote: QuoteRequest
) -> list[CartItem]:
    """The lines ``install_quote_in_cart`` would put in the cart, unsaved
    (never added to the session): what the checkout of the quote bills."""
    prices = quoted_prices(quote)
    levels = quoted_levels(quote)
    return [
        CartItem(
            cart_id=cart_id,
            product_id=product_id,
            quantity=quantity,
            unit_price=price,
            import_service_level=await line_level(session, levels.get(product_id)),
        )
        for product_id, (quantity, price) in prices.items()
    ]
