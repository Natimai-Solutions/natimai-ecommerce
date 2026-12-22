"""The e-mail a quote request sends to the shop's support address.

One layout for every request: from the cart of an account or of a visitor
(``routes/cart.py``) and from a page (``routes/quote_direct.py``). It is read
by the shop's team, so it is rendered in the operator's language.
"""

from decimal import Decimal
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.operator_messages import operator_locale, operator_text
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.user.models.user import User


def _snapshot_text_value(
    item: dict[str, str | None],
    key: str,
    *,
    fallback: str = "n/a",
) -> str:
    """Get snapshot value normalized for text rendering."""
    value = item.get(key)
    if value is None:
        return fallback

    normalized = str(value).strip()
    if not normalized:
        return fallback
    return normalized


def _quote_items(
    item_snapshots: list[dict[str, str | None]],
) -> list[dict[str, str]]:
    """Normalise cart snapshots into template-friendly item rows."""
    return [
        {
            "product_name": _snapshot_text_value(
                item, "product_name", fallback="Produit"
            ),
            "quantity": _snapshot_text_value(item, "quantity", fallback="0"),
            "unit_price": _snapshot_text_value(item, "unit_price", fallback="0.00"),
            "line_total": _snapshot_text_value(item, "line_total", fallback="0.00"),
            "image_url": _snapshot_text_value(item, "image_url", fallback=""),
        }
        for item in item_snapshots
    ]


def render_quote_email(
    *,
    subtitle: str,
    contact: str,
    summary: list[tuple[str, str]],
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
) -> tuple[str, str, str]:
    """Render a quote-request support email via the shared email layout."""
    email = render_email(
        "quote_request",
        # Read by the shop's team: the operator's language.
        lang=operator_locale(),
        subtitle=subtitle,
        contact=contact,
        item_count=len(item_snapshots),
        summary=[{"label": label, "value": value} for label, value in summary],
        items=_quote_items(item_snapshots),
        currency=currency.strip().upper() or settings.REFERENCE_CURRENCY,
        subtotal=str(subtotal_amount),
        shop_name=runtime_settings.peek("shop_name"),
    )
    return email.subject, email.text, email.html


def format_quote_support_email(
    *,
    current_user: User,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for support quote request emails."""
    return render_quote_email(
        subtitle=operator_text("quote.subtitle_account"),
        contact=str(current_user.email),
        summary=[
            (operator_text("quote.user"), str(current_user.id)),
            (operator_text("quote.email"), str(current_user.email)),
            (operator_text("quote.name"), current_user.full_name or "n/a"),
            (operator_text("quote.phone"), current_user.phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


def format_guest_quote_support_email(
    *,
    customer_email: str,
    customer_name: str | None,
    customer_phone: str | None,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for guest quote request emails."""
    return render_quote_email(
        subtitle=operator_text("quote.subtitle_public"),
        contact=customer_email,
        summary=[
            (operator_text("quote.email"), customer_email),
            (operator_text("quote.name"), customer_name or "n/a"),
            (operator_text("quote.phone"), customer_phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


async def send_quote_support_email(
    *,
    session: AsyncSession,
    recipient: str,
    subject: str,
    text: str,
    html: str | None,
    metadata: dict[str, Any],
) -> bool:
    """Send the quote request to the shop, journaled."""
    result = await send_email(
        session,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html,
        event_type=str(metadata.get("event_type") or "quote.requested"),
        metadata=metadata,
    )
    return result.delivered
