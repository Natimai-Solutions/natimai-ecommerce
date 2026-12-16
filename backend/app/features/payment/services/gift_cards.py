"""Gift cards and vouchers: issue, redeem into store credit, and the cards a
paid order entitles its buyer to (R8 / confort — commerce)."""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.core import runtime_settings
from app.core.config import settings
from app.core.errors import AppError
from app.core.i18n import request_locale, user_locale
from app.core.operator_messages import operator_text
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.payment.models.gift_card import (
    KIND_GIFT_CARD,
    KIND_VOUCHER,
    GiftCard,
    GiftCardPublic,
)
from app.features.payment.models.store_credit import StoreCreditEntry
from app.features.payment.services import store_credit
from app.features.payment.services.ledger_reasons import ledger_reason
from app.features.product.models.product import Product
from app.features.user.models.user import User
from app.outbox.registry import outbox_registry
from app.utils.money import quantize_amount

logger = logging.getLogger(__name__)

EVENT_GIFT_CARDS_ISSUED = "gift_card.issued"
SETTING_VALIDITY_MONTHS = "gift_card_validity_months"

#: No 0/O, 1/I/L: a code is read over the phone or typed from a printed card.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_code() -> str:
    """``XXXX-XXXX-XXXX-XXXX`` from an unambiguous alphabet (~79 bits)."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(16))
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


def normalize_code(typed: str) -> str:
    """What the customer typed → the stored form (upper case, grouped by 4)."""
    cleaned = "".join(ch for ch in typed.upper() if ch.isalnum())
    return "-".join(cleaned[i : i + 4] for i in range(0, len(cleaned), 4))


def mask_code(code: str) -> str:
    """``XXXX-XXXX-XXXX-AB7K`` → ``····-····-····-AB7K`` for ledgers and logs."""
    tail = code.rsplit("-", 1)[-1]
    return f"····-····-····-{tail}"


def state_of(card: GiftCard, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    if card.redeemed_at is not None:
        return "redeemed"
    if not card.is_active:
        return "cancelled"
    if card.expires_at is not None and card.expires_at <= now:
        return "expired"
    return "active"


def to_public(
    card: GiftCard, *, redeemed_by_email: str | None = None
) -> GiftCardPublic:
    return GiftCardPublic(
        id=card.id,
        code=card.code,
        kind=card.kind,
        amount=card.amount,
        currency=card.currency,
        recipient_email=card.recipient_email,
        note=card.note,
        expires_at=card.expires_at,
        order_id=card.order_id,
        is_active=card.is_active,
        redeemed_at=card.redeemed_at,
        redeemed_by_id=card.redeemed_by_id,
        redeemed_by_email=redeemed_by_email,
        state=state_of(card),
    )


async def default_expiry(
    session: AsyncSession, now: datetime | None = None
) -> datetime | None:
    """Expiry of a card issued now from the ``gift_card_validity_months`` setting
    (0 → never expires)."""
    months = int(await runtime_settings.get(SETTING_VALIDITY_MONTHS, session) or 0)
    if months <= 0:
        return None
    return (now or datetime.now(UTC)) + timedelta(days=30 * months)


async def issue(
    session: AsyncSession,
    *,
    kind: str,
    amount: Decimal,
    count: int = 1,
    recipient_email: str | None = None,
    note: str | None = None,
    expires_at: datetime | None = None,
    order_id: uuid.UUID | None = None,
    created_by_id: uuid.UUID | None = None,
) -> list[GiftCard]:
    """Create ``count`` cards; flushes, no commit. A voucher needs its
    recipient's e-mail."""
    currency = settings.REFERENCE_CURRENCY
    amount = quantize_amount(amount, currency)
    if amount <= 0:
        raise AppError(
            code="gift_card.amount.invalid",
            status_code=400,
            message="The gift card amount must be positive.",
            details={},
        )
    email = (recipient_email or "").strip().lower() or None
    if kind == KIND_VOUCHER and email is None:
        raise AppError(
            code="gift_card.recipient.required",
            status_code=400,
            message="A voucher is nominative: give the customer's e-mail address.",
            details={},
        )
    cards = [
        GiftCard(
            code=generate_code(),
            kind=kind,
            amount=amount,
            currency=currency,
            recipient_email=email,
            note=(note or "").strip() or None,
            expires_at=expires_at,
            order_id=order_id,
            created_by_id=created_by_id,
            created_at=datetime.now(UTC),
        )
        for _ in range(count)
    ]
    session.add_all(cards)
    await session.flush()
    return cards


async def redeem(session: AsyncSession, *, code: str, user: User) -> GiftCard:
    """Turn the card into store credit of its holder; flushes, no commit.

    The code is looked up in its normalized form; a wrong code and a code of
    someone else's voucher both answer 404, so a guess learns nothing. The card
    row stays locked until the caller commits.
    """
    normalized = normalize_code(code)
    # Row lock until the commit: a concurrent redeem of the same code waits,
    # then reads the card as redeemed instead of crediting it a second time.
    card = (
        await session.exec(
            select(GiftCard)
            .where(col(GiftCard.code) == normalized)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).first()
    user_email = (user.email or "").strip().lower()
    if card is None or (
        card.kind == KIND_VOUCHER and (card.recipient_email or "").lower() != user_email
    ):
        raise AppError(
            code="gift_card.not_found",
            status_code=404,
            message="Unknown code.",
            details={},
        )
    state = state_of(card)
    if state != "active":
        raise AppError(
            code=f"gift_card.{state}",
            status_code=409,
            message={
                "redeemed": "This code has already been used.",
                "expired": "This code has expired.",
                "cancelled": "This code has been cancelled.",
            }[state],
            details={"state": state},
        )
    entry = await store_credit.grant(
        session,
        user_id=user.id,
        amount=card.amount,
        # Redeemed by the customer from their account: their request's language.
        reason=ledger_reason(
            "voucher" if card.kind == KIND_VOUCHER else "gift_card",
            request_locale(),
            code=mask_code(card.code),
        ),
        currency=card.currency,
        order_id=None,
        admin=None,
    )
    card.redeemed_at = datetime.now(UTC)
    card.redeemed_by_id = user.id
    card.store_credit_entry_id = entry.id
    session.add(card)
    await session.flush()
    return card


#: The admin list's order: newest first, the id settling equal dates.
LIST_ORDER = (col(GiftCard.created_at).desc(), col(GiftCard.id))


def listed_cards(
    *,
    q: str | None = None,
    kind: str | None = None,
    state: str | None = None,
) -> SelectOfScalar[GiftCard]:
    """The cards the admin list's filters match. ``state`` filters on the
    computed state."""
    stmt = select(GiftCard)
    if kind:
        stmt = stmt.where(col(GiftCard.kind) == kind)
    if q:
        needle = f"%{q.strip()}%"
        stmt = stmt.where(
            col(GiftCard.code).ilike(needle)
            | col(GiftCard.recipient_email).ilike(needle)
            | col(GiftCard.note).ilike(needle)
        )
    now = datetime.now(UTC)
    if state == "redeemed":
        stmt = stmt.where(col(GiftCard.redeemed_at).is_not(None))
    elif state == "cancelled":
        stmt = stmt.where(
            col(GiftCard.redeemed_at).is_(None), col(GiftCard.is_active).is_(False)
        )
    elif state == "expired":
        stmt = stmt.where(
            col(GiftCard.redeemed_at).is_(None),
            col(GiftCard.is_active).is_(True),
            col(GiftCard.expires_at) <= now,
        )
    elif state == "active":
        stmt = stmt.where(
            col(GiftCard.redeemed_at).is_(None),
            col(GiftCard.is_active).is_(True),
            (col(GiftCard.expires_at).is_(None)) | (col(GiftCard.expires_at) > now),
        )
    return stmt


async def to_public_listed(
    session: AsyncSession, cards: list[GiftCard]
) -> list[GiftCardPublic]:
    """``cards`` as the admin list shows them: with the e-mail of the
    customer who redeemed each."""
    redeemer_ids = {c.redeemed_by_id for c in cards if c.redeemed_by_id}
    emails: dict[uuid.UUID, str] = {}
    if redeemer_ids:
        for user_id, email in (
            await session.exec(
                select(User.id, User.email).where(col(User.id).in_(redeemer_ids))
            )
        ).all():
            emails[user_id] = email
    return [
        to_public(c, redeemed_by_email=emails.get(c.redeemed_by_id or uuid.UUID(int=0)))
        for c in cards
    ]


async def set_active(
    session: AsyncSession, *, card_id: uuid.UUID, active: bool
) -> GiftCard:
    """Cancel (or restore) an unredeemed card; flushes, no commit."""
    card = await session.get(GiftCard, card_id)
    if card is None:
        raise AppError(
            code="gift_card.not_found",
            status_code=404,
            message="Unknown code.",
            details={"id": str(card_id)},
        )
    if card.redeemed_at is not None:
        raise AppError(
            code="gift_card.redeemed",
            status_code=409,
            message="This code has already been used.",
            details={"state": "redeemed"},
        )
    card.is_active = active
    session.add(card)
    await session.flush()
    return card


def _issued_amount(face: Decimal, line: OrderLine) -> Decimal:
    quantity = Decimal(line.quantity or 0)
    if quantity <= 0:
        return face
    paid = Decimal(line.unit_price or 0) - (
        Decimal(line.discount_amount or 0) / quantity
    )
    return min(face, paid) if paid > 0 else face


async def issue_for_order(
    session: AsyncSession, *, order_id: uuid.UUID
) -> list[GiftCard]:
    """The cards a paid order contains (lines of a ``gift_card_amount``
    product, one card per unit), issued once; flushes and publishes
    :data:`EVENT_GIFT_CARDS_ISSUED` when at least one card was created.

    Idempotent: an order that already has its cards gets none again, so the
    at-least-once outbox never doubles a customer's cards.
    """
    order = await session.get(Order, order_id)
    if order is None:
        return []
    lines = (
        await session.exec(select(OrderLine).where(col(OrderLine.order_id) == order_id))
    ).all()
    amounts: dict[uuid.UUID, Decimal] = {}
    if lines:
        for product in (
            await session.exec(
                select(Product).where(
                    col(Product.id).in_({line.product_id for line in lines}),
                    col(Product.gift_card_amount).is_not(None),
                )
            )
        ).all():
            if product.gift_card_amount is not None:
                amounts[product.id] = Decimal(product.gift_card_amount)
    # Worth its face value, or the line's unit price when it was sold for
    # less (a quote, a price typed lower): never more than what was paid
    # (audit 2026-11, S3).
    rows = [
        (line, _issued_amount(amounts[line.product_id], line))
        for line in lines
        if line.product_id in amounts
    ]
    if not rows:
        return []
    existing = (
        await session.exec(
            select(func.count())
            .select_from(GiftCard)
            .where(col(GiftCard.order_id) == order_id)
        )
    ).one()
    if int(existing) > 0:
        return []
    buyer = await session.get(User, order.user_id)
    expires_at = await default_expiry(session)
    cards: list[GiftCard] = []
    for line, amount in rows:
        cards.extend(
            await issue(
                session,
                kind=KIND_GIFT_CARD,
                amount=Decimal(amount),
                count=int(line.quantity),
                recipient_email=buyer.email if buyer else None,
                note=operator_text(
                    "gift_card.note.bought", order=order.order_number or order.id
                ),
                expires_at=expires_at,
                order_id=order_id,
            )
        )
    await outbox_registry.publish(
        session=session,
        event_type=EVENT_GIFT_CARDS_ISSUED,
        payload={
            "order_id": str(order_id),
            "user_id": str(order.user_id),
            "card_ids": [str(c.id) for c in cards],
            "currency": settings.REFERENCE_CURRENCY,
        },
        correlation_id=order_id,
    )
    logger.info("Order %s: %d gift card(s) issued", order_id, len(cards))
    return cards


@dataclass
class RefundRevocation:
    """What a refund did to the gift cards of its order."""

    cancelled: list[GiftCard] = field(default_factory=list)
    #: Redeemed cards whose store credit was taken back (in full or in part).
    reclaimed: Decimal = Decimal(0)
    #: Store credit already spent: what could not be taken back, to recover
    #: by hand (one line per card).
    shortfalls: list[str] = field(default_factory=list)
    #: Partial refund of an order carrying cards: left to the admin.
    to_review: list[GiftCard] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        # A card whose credit was entirely spent is deactivated too: without
        # the commit it stayed active and every replay alerted again.
        return bool(self.cancelled) or self.reclaimed > 0 or bool(self.shortfalls)

    def alert(self, order_label: str) -> str | None:
        """The message for the admin, when there is something to do by hand."""
        lines: list[str] = []
        if self.shortfalls:
            lines.append(
                operator_text(
                    "gift_cards.refund_shortfall",
                    order=order_label,
                    details="; ".join(self.shortfalls),
                )
            )
        if self.to_review:
            codes = ", ".join(mask_code(c.code) for c in self.to_review)
            lines.append(
                operator_text(
                    "gift_cards.partial_refund_review", order=order_label, codes=codes
                )
            )
        return "\n".join(lines) or None


async def revoke_for_refund(
    session: AsyncSession, *, order_id: uuid.UUID, fully: bool
) -> RefundRevocation:
    """Take back the gift cards a refunded order issued (audit 2026-11, S6).

    Full refund: an unredeemed card is cancelled; a redeemed one has its store
    credit taken back from the holder, within their balance (what was already
    spent is reported for the admin) and is then cancelled too. A partial
    refund does not say which lines it covers: the cards are only listed for
    the admin. Idempotent (a cancelled card is skipped); flushes, no commit.
    """
    outcome = RefundRevocation()
    cards = (
        await session.exec(
            select(GiftCard)
            .where(col(GiftCard.order_id) == order_id, col(GiftCard.is_active))
            .order_by(col(GiftCard.created_at))
            .with_for_update()
        )
    ).all()
    if not cards:
        return outcome
    if not fully:
        outcome.to_review = list(cards)
        return outcome
    for card in cards:
        if card.redeemed_at is not None and card.redeemed_by_id is not None:
            await store_credit.lock_wallet(session, card.redeemed_by_id)
            available = await store_credit.balance(session, card.redeemed_by_id)
            take = min(Decimal(card.amount), max(available, Decimal(0)))
            if take > 0:
                await store_credit.grant(
                    session,
                    user_id=card.redeemed_by_id,
                    amount=-take,
                    reason=ledger_reason(
                        "gift_card_refunded",
                        await user_locale(session, card.redeemed_by_id),
                        code=mask_code(card.code),
                    ),
                    currency=card.currency,
                    order_id=order_id,
                    admin=None,
                )
                outcome.reclaimed += take
            missing = Decimal(card.amount) - take
            if missing > 0:
                outcome.shortfalls.append(
                    operator_text(
                        "gift_cards.shortfall_item",
                        code=mask_code(card.code),
                        missing=missing,
                        currency=card.currency,
                        account=card.redeemed_by_id,
                    )
                )
        else:
            outcome.cancelled.append(card)
        card.is_active = False
        session.add(card)
    await session.flush()
    return outcome


async def cards_of_entry(
    session: AsyncSession, entry: StoreCreditEntry
) -> GiftCard | None:
    """The card a store-credit entry came from, if any (ledger display)."""
    return (
        await session.exec(
            select(GiftCard).where(col(GiftCard.store_credit_entry_id) == entry.id)
        )
    ).first()


def email_lines(cards: list[GiftCard]) -> list[dict[str, Any]]:
    """Template rows of the « vos cartes cadeaux » e-mail."""
    return [
        {
            "code": c.code,
            "amount": str(c.amount),
            "currency": c.currency,
            "expires_at": c.expires_at,
        }
        for c in cards
    ]
