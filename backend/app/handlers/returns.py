"""Outbox handlers of the return requests (chantier « Retours », lot 2).

``return.requested`` (published with the request, in its transaction):

* :func:`on_return_requested_customer` — « Demande de retour reçue » to the
  customer, in the order's language (``templates/email/{fr,en}/
  return_requested``);
* :func:`on_return_requested_staff` — the team, in the operator's language
  (``returns.staff_*`` in ``app/core/operator_messages.py``): the customer
  service members, else the support address, else the administrators.

The team's decisions (lot 3), each to the customer in the request's
language: ``return.accepted`` (the return address and instructions, who
pays the shipping), ``return.rejected`` (the reason), ``return.received``
(what came back), ``return.closed`` (closed without a refund).

A mail that fails is journaled (``EmailLog``, resendable from the admin) and
never fails the request: the customer already has their return number.
"""

from __future__ import annotations

import html
import logging
import uuid
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.i18n import resolve_locale, user_locale
from app.core.operator_messages import operator_text
from app.features.messaging.notify import admin_link
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.product import Product
from app.features.returns.models import (
    ReturnRequest,
    ReturnRequestLine,
    return_shipping_payer,
)
from app.features.returns.services.processing import (
    EVENT_RETURN_ACCEPTED,
    EVENT_RETURN_CLOSED,
    EVENT_RETURN_RECEIVED,
    EVENT_RETURN_REJECTED,
)
from app.features.returns.services.requests import EVENT_RETURN_REQUESTED
from app.features.user.models.user import User
from app.outbox.decorators import outbox_handler

logger = logging.getLogger(__name__)

#: The staff role that studies the returns (lot 3 gives it the screen).
RETURNS_ROLE = "customer_service"


async def _request(
    session: AsyncSession, payload: dict[str, Any]
) -> ReturnRequest | None:
    try:
        return_id = uuid.UUID(str(payload.get("return_id")))
    except (TypeError, ValueError):
        logger.warning("return e-mail: invalid return_id %r", payload.get("return_id"))
        return None
    request = await session.get(ReturnRequest, return_id)
    if request is None:
        logger.warning("return e-mail: return %s not found", return_id)
    return request


async def _lines(session: AsyncSession, return_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await session.exec(
            select(
                col(Product.name),
                col(ReturnRequestLine.quantity),
                col(ReturnRequestLine.received_quantity),
                col(ReturnRequestLine.condition),
            )
            .join(OrderLine, col(OrderLine.id) == col(ReturnRequestLine.order_line_id))
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(col(ReturnRequestLine.return_request_id) == return_id)
            .order_by(col(OrderLine.id))
        )
    ).all()
    return [
        {
            "name": name,
            "quantity": int(quantity),
            "received_quantity": received,
            "condition": condition,
        }
        for name, quantity, received, condition in rows
    ]


@outbox_handler(EVENT_RETURN_REQUESTED)
async def on_return_requested_customer(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    if not await runtime_settings.get("notifications_email_enabled", session):
        return
    request = await _request(session, payload)
    if request is None:
        return
    user = await session.get(User, request.user_id)
    if user is None or not user.is_active or not user.email:
        return
    order = await session.get(Order, request.order_id)
    lang = resolve_locale(
        request.locale,
        getattr(order, "locale", None),
        await user_locale(session, request.user_id),
    )
    base = settings.FRONTEND_HOST.rstrip("/")
    email = render_email(
        "return_requested",
        lang=lang,
        full_name=user.full_name or user.email,
        return_number=request.number,
        order_ref=(order.order_number if order else None) or str(request.order_id),
        reason=request.reason,
        lines=await _lines(session, request.id),
        iban_masked=request.iban_masked,
        order_url=f"{base}/mon-compte/commandes/{request.order_id}" if base else "",
    )
    await send_email(
        session,
        recipient=str(user.email),
        subject=email.subject,
        text=email.text,
        html=email.html,
        event_type=EVENT_RETURN_REQUESTED,
        metadata={"return_id": str(request.id), "order_id": str(request.order_id)},
    )


async def staff_recipients(session: AsyncSession) -> list[str]:
    """Customer service members, else the support address, else the
    administrators."""
    members = (
        await session.exec(
            select(User).where(
                col(User.staff_role) == RETURNS_ROLE, col(User.is_active).is_(True)
            )
        )
    ).all()
    addresses = [str(u.email) for u in members if u.email]
    if addresses:
        return addresses
    support = str(await runtime_settings.get("email_support", session) or "").strip()
    if support:
        return [support]
    admins = (
        await session.exec(
            select(User).where(
                col(User.is_superuser).is_(True), col(User.is_active).is_(True)
            )
        )
    ).all()
    return [str(u.email) for u in admins if u.email]


@outbox_handler(EVENT_RETURN_REQUESTED)
async def on_return_requested_staff(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    if not await runtime_settings.get("notifications_email_enabled", session):
        return
    request = await _request(session, payload)
    if request is None:
        return
    order = await session.get(Order, request.order_id)
    customer = await session.get(User, request.user_id)
    lines = await _lines(session, request.id)
    values = {
        "number": request.number,
        "order": (order.order_number if order else None) or str(request.order_id),
        "reason": operator_text(f"returns.reason.{request.reason}"),
        "customer": (customer.full_name or customer.email) if customer else "—",
        "units": sum(line["quantity"] for line in lines),
        "url": admin_link(f"/returns/{request.id}") or "—",
    }
    subject = operator_text("returns.staff_subject", **values)
    body = operator_text("returns.staff_body", **values)
    for recipient in await staff_recipients(session):
        await send_email(
            session,
            recipient=recipient,
            subject=subject,
            text=body,
            html=f"<p>{html.escape(body)}</p>",
            event_type="return.requested.staff",
            metadata={"return_id": str(request.id)},
        )


async def _mail_customer(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    template: str,
    event_type: str,
    **context: Any,
) -> None:
    """One of the team's decisions, e-mailed to the customer in the
    request's language (see the module docstring)."""
    if not await runtime_settings.get("notifications_email_enabled", session):
        return
    request = await _request(session, payload)
    if request is None:
        return
    user = await session.get(User, request.user_id)
    if user is None or not user.is_active or not user.email:
        return
    order = await session.get(Order, request.order_id)
    lang = resolve_locale(
        request.locale,
        getattr(order, "locale", None),
        await user_locale(session, request.user_id),
    )
    base = settings.FRONTEND_HOST.rstrip("/")
    email = render_email(
        template,
        lang=lang,
        full_name=user.full_name or user.email,
        return_number=request.number,
        order_ref=(order.order_number if order else None) or str(request.order_id),
        reason=request.reason,
        lines=await _lines(session, request.id),
        shipping_paid_by=return_shipping_payer(request.reason).value,
        decision_message=request.decision_message,
        rejection_reason=request.rejection_reason,
        closing_note=request.closing_note,
        order_url=f"{base}/mon-compte/commandes/{request.order_id}" if base else "",
        **context,
    )
    await send_email(
        session,
        recipient=str(user.email),
        subject=email.subject,
        text=email.text,
        html=email.html,
        event_type=event_type,
        metadata={"return_id": str(request.id), "order_id": str(request.order_id)},
    )


@outbox_handler(EVENT_RETURN_ACCEPTED)
async def on_return_accepted_customer(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    await _mail_customer(
        session,
        payload,
        template="return_accepted",
        event_type=EVENT_RETURN_ACCEPTED,
        return_address=str(
            await runtime_settings.get("return_address", session) or ""
        ).strip(),
        return_instructions=str(
            await runtime_settings.get("return_instructions", session) or ""
        ).strip(),
    )


@outbox_handler(EVENT_RETURN_REJECTED)
async def on_return_rejected_customer(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    await _mail_customer(
        session, payload, template="return_rejected", event_type=EVENT_RETURN_REJECTED
    )


@outbox_handler(EVENT_RETURN_RECEIVED)
async def on_return_received_customer(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    await _mail_customer(
        session, payload, template="return_received", event_type=EVENT_RETURN_RECEIVED
    )


@outbox_handler(EVENT_RETURN_CLOSED)
async def on_return_closed_customer(
    session: AsyncSession, payload: dict[str, Any]
) -> None:
    await _mail_customer(
        session, payload, template="return_closed", event_type=EVENT_RETURN_CLOSED
    )


__all__ = [
    "on_return_accepted_customer",
    "on_return_closed_customer",
    "on_return_received_customer",
    "on_return_rejected_customer",
    "on_return_requested_customer",
    "on_return_requested_staff",
    "staff_recipients",
]
