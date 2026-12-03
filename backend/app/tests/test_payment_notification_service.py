from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.features.notification.providers.base import (
    NotificationResult,
    UnknownNotificationProviderError,
)
from app.features.payment.services.notifications import send_payment_event_notifications


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _user(email: str, *, uid: uuid.UUID | None = None) -> Any:
    return SimpleNamespace(id=uid or uuid.uuid4(), email=email)


@pytest.mark.anyio
async def test_send_payment_event_notifications_uses_configured_email_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_SLACK_ENABLED", False)
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER", "mailgun")
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", None)

    sent_recipients: list[str] = []

    class _FakeProvider:
        async def send(self, message: Any) -> NotificationResult:
            sent_recipients.append(message.recipient)
            return NotificationResult(provider_code="mailgun", delivered=True)

    monkeypatch.setattr(
        "app.features.notification.mailer.get_notification_provider",
        lambda _provider_code: _FakeProvider(),
    )

    admin_id = uuid.uuid4()
    admin = _user("admin@example.com", uid=admin_id)

    session = AsyncMock()
    session.get = AsyncMock(return_value=admin)

    await send_payment_event_notifications(
        session=session,
        event_type="payment.captured",
        payload={
            "payment_id": "pay_1",
            "order_id": "ord_1",
            "provider_code": "payzen",
            "user_id": str(uuid.uuid4()),
            "admin_user_id": str(admin_id),
        },
    )

    # user_id is intentionally ignored by technical notifications.
    assert sent_recipients == ["admin@example.com"]


@pytest.mark.anyio
async def test_send_payment_event_notifications_skips_unresolvable_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-UUID or missing user reference must never reach the provider."""
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_SLACK_ENABLED", False)
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER", "mailgun")
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.com")

    sent_recipients: list[str] = []

    class _FakeProvider:
        async def send(self, message: Any) -> NotificationResult:
            sent_recipients.append(message.recipient)
            return NotificationResult(provider_code="mailgun", delivered=True)

    monkeypatch.setattr(
        "app.features.notification.mailer.get_notification_provider",
        lambda _provider_code: _FakeProvider(),
    )

    session = AsyncMock()
    session.get = AsyncMock(return_value=None)

    await send_payment_event_notifications(
        session=session,
        event_type="payment.captured",
        payload={
            "payment_id": "pay_1",
            "order_id": "ord_1",
            "provider_code": "payzen",
            "user_id": "not-a-uuid",
            "admin_user_id": str(uuid.uuid4()),
        },
    )

    # Only the support email reaches the provider; the malformed user_id is
    # discarded silently and the unknown admin user resolves to None.
    assert sent_recipients == ["support@example.com"]


@pytest.mark.anyio
async def test_an_unknown_email_provider_is_a_failed_send_not_a_silent_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mailer no longer falls back to noop, which declared success and
    threw the message away: an unknown provider is a failure, journaled."""
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER", "custom")
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", None)

    provider_calls: list[str] = []

    def _fake_get_provider(provider_code: str) -> Any:
        provider_calls.append(provider_code)
        raise UnknownNotificationProviderError(provider_code)

    monkeypatch.setattr(
        "app.features.notification.mailer.get_notification_provider",
        _fake_get_provider,
    )
    sent: list[Any] = []

    async def _deliver_spy(log: Any, **kwargs: Any) -> Any:
        result = await real_deliver(log, **kwargs)
        sent.append(log)
        return result

    from app.features.notification import mailer

    real_deliver = mailer.deliver
    monkeypatch.setattr(mailer, "deliver", _deliver_spy)

    customer_id = uuid.uuid4()
    session = AsyncMock()
    session.get = AsyncMock(return_value=_user("user2@example.com", uid=customer_id))

    await send_payment_event_notifications(
        session=session,
        event_type="payment.rejected",
        payload={
            "payment_id": "pay_2",
            "order_id": "ord_2",
            "provider_code": "payzen",
            "user_id": str(customer_id),
            "admin_user_id": str(customer_id),
        },
    )

    assert provider_calls == ["custom"]
    assert [log.status for log in sent] == ["failed"]


@pytest.mark.anyio
async def test_a_manual_payment_announces_a_new_order_to_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transfer or cash order reaches the shop as « nouvelle commande à
    traiter », with its number and its amount, not as a technical event."""
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER", "mailgun")
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.com")

    sent: list[Any] = []

    class _FakeProvider:
        async def send(self, message: Any) -> NotificationResult:
            sent.append(message)
            return NotificationResult(provider_code="mailgun", delivered=True)

    monkeypatch.setattr(
        "app.features.notification.mailer.get_notification_provider",
        lambda _provider_code: _FakeProvider(),
    )
    order_id = uuid.uuid4()
    session = AsyncMock()
    session.get = AsyncMock(return_value=SimpleNamespace(order_number="CMD-2026-0042"))

    await send_payment_event_notifications(
        session=session,
        event_type="payment.awaiting_validation",
        payload={
            "payment_id": str(uuid.uuid4()),
            "order_id": str(order_id),
            "provider_code": "manual",
            "total_amount": "30000",
            "currency": "XPF",
            "admin_user_id": None,
        },
    )

    assert [m.recipient for m in sent] == ["support@example.com"]
    message = sent[0]
    assert message.subject == (
        "[Commande] Nouvelle commande à traiter — paiement à valider — CMD-2026-0042"
    )
    assert "Une nouvelle commande attend votre action" in message.text
    assert "CMD-2026-0042" in message.text
    assert "30\u202f000 XPF" in message.text


def _capture_sent(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    monkeypatch.setattr(settings, "PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER", "mailgun")
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.com")
    monkeypatch.setattr(settings, "ADMIN_FRONTEND_HOST", "https://admin.example.pf")
    sent: list[Any] = []

    class _FakeProvider:
        async def send(self, message: Any) -> NotificationResult:
            sent.append(message)
            return NotificationResult(provider_code="mailgun", delivered=True)

    monkeypatch.setattr(
        "app.features.notification.mailer.get_notification_provider",
        lambda _provider_code: _FakeProvider(),
    )
    return sent


@pytest.mark.anyio
async def test_a_transfer_to_validate_reads_as_words_not_identifiers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The e-mail the owner received: the event as a code, the amount as
    ``15000.00``, the payment id twice and the transfer instructions (the
    shop's IBAN) under « Motif »."""
    sent = _capture_sent(monkeypatch)
    payment_id = str(uuid.uuid4())
    session = AsyncMock()
    session.get = AsyncMock(return_value=SimpleNamespace(order_number="CMD-2026-00001"))

    await send_payment_event_notifications(
        session=session,
        event_type="payment.awaiting_validation",
        payload={
            "payment_id": payment_id,
            "order_id": str(uuid.uuid4()),
            "provider_code": "manual_transfer",
            "provider_reference": payment_id,
            "total_amount": "15000.00",
            "currency": "XPF",
            "reason": "IBAN FR76 0000 0000 0000 0000 0000 000",
        },
    )

    message = sent[0]
    for body in (message.text, message.html):
        assert "payment.awaiting_validation" not in body
        assert "manual_transfer" not in body
        assert "Virement bancaire" in body
        assert "15\u202f000 XPF" in body
        assert "IBAN" not in body
        assert payment_id not in body
        assert "https://admin.example.pf/#/payment-validations" in body


@pytest.mark.anyio
async def test_a_refused_payment_shows_its_reason_and_the_method_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _capture_sent(monkeypatch)
    method_id = uuid.uuid4()
    rows = {
        "Payment": SimpleNamespace(payment_method_id=method_id),
        "PaymentMethod": SimpleNamespace(name="Virement BNP"),
    }
    session = AsyncMock()
    session.get = AsyncMock(
        side_effect=lambda model, _id: (
            rows.get(model.__name__) or SimpleNamespace(order_number="CMD-2026-00002")
        )
    )

    await send_payment_event_notifications(
        session=session,
        event_type="payment.rejected",
        payload={
            "payment_id": str(uuid.uuid4()),
            "order_id": str(uuid.uuid4()),
            "provider_code": "manual_transfer",
            "total_amount": "2500",
            "currency": "XPF",
            "reason": "Virement non reçu",
        },
    )

    text = sent[0].text
    assert "Virement BNP" in text
    assert "Motif       : Virement non reçu" in text
    assert "https://admin.example.pf/#/payments" in text
