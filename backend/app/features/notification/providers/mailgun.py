from __future__ import annotations

from email.utils import parseaddr
from typing import Any

import httpx2

from app.core.config import settings
from app.features.notification.providers.base import (
    NotificationMessage,
    NotificationProvider,
    NotificationResult,
)


def _shop_name() -> str | None:
    """The shop's name (Réglages → Boutique): the sender customers know."""
    from app.core import runtime_settings

    try:
        name = runtime_settings.peek("shop_name")
    except Exception:  # noqa: BLE001 - no snapshot yet: the next fallback
        return None
    return (name.strip() or None) if isinstance(name, str) else None


class MailgunNotificationProvider(NotificationProvider):
    """Represents mailgun notification provider."""

    code = "mailgun"

    def _normalized_api_key(self) -> str | None:
        """Return normalized Mailgun private key if configured."""
        raw = (settings.MAILGUN_API_KEY or "").strip()
        return raw or None

    def _resolve_from_identity(self) -> tuple[str, str] | None:
        """Return sender display name + email, accepting plain or display format."""
        raw_from = (
            settings.MAILGUN_FROM_EMAIL or settings.EMAILS_FROM_EMAIL or ""
        ).strip()
        if not raw_from:
            return None

        parsed_name, parsed_email = parseaddr(raw_from)
        sender_email = (parsed_email or raw_from).strip()
        if "@" not in sender_email:
            return None

        sender_name = (
            settings.MAILGUN_FROM_NAME
            or parsed_name
            or settings.EMAILS_FROM_NAME
            or _shop_name()
            or settings.PROJECT_NAME
        )
        return sender_name, sender_email

    def _build_from(self) -> str | None:
        """Build from."""
        resolved = self._resolve_from_identity()
        if resolved is None:
            return None

        from_name, from_email = resolved
        return f"{from_name} <{from_email}>"

    def _configuration_error(self) -> str | None:
        """Execute configuration error."""
        api_key = self._normalized_api_key()
        if not api_key:
            return "MAILGUN_API_KEY is not configured"
        if not settings.MAILGUN_DOMAIN:
            return "MAILGUN_DOMAIN is not configured"
        if not self._resolve_from_identity():
            return "MAILGUN_FROM_EMAIL/EMAILS_FROM_EMAIL is not configured or invalid"
        return None

    async def send(self, message: NotificationMessage) -> NotificationResult:
        """Execute send."""
        error = self._configuration_error()
        if error is not None:
            return NotificationResult(
                provider_code=self.code,
                delivered=False,
                error=error,
            )

        from_value = self._build_from()
        if from_value is None:
            return NotificationResult(
                provider_code=self.code,
                delivered=False,
                error="Missing sender identity",
            )

        api_key = self._normalized_api_key()
        if api_key is None:
            return NotificationResult(
                provider_code=self.code,
                delivered=False,
                error="MAILGUN_API_KEY is not configured",
            )

        url = (
            f"{settings.MAILGUN_API_BASE_URL.rstrip('/')}/"
            f"{settings.MAILGUN_DOMAIN}/messages"
        )
        data = {
            "from": from_value,
            "to": [message.recipient],
            "subject": message.subject or "Notification",
            "text": message.text,
        }
        if message.html:
            data["html"] = message.html

        metadata: dict[str, Any] = message.metadata or {}
        event_type = metadata.get("event_type")
        if isinstance(event_type, str) and event_type.strip():
            data["o:tag"] = event_type.strip()

        files = [
            ("attachment", (filename, content, mimetype))
            for filename, content, mimetype in (message.attachments or [])
        ]
        try:
            async with httpx2.AsyncClient(
                timeout=settings.MAILGUN_TIMEOUT_SECONDS
            ) as client:
                response = await client.post(
                    url,
                    auth=("api", api_key),
                    data=data,
                    files=files or None,
                )
            response.raise_for_status()

            external_id: str | None = None
            body = response.json() if response.content else None
            if isinstance(body, dict):
                raw_id = body.get("id")
                external_id = str(raw_id) if raw_id is not None else None

            return NotificationResult(
                provider_code=self.code,
                delivered=True,
                external_id=external_id,
            )
        except httpx2.HTTPStatusError as exc:
            hint = ""
            if exc.response.status_code == 401:
                hint = (
                    " (check MAILGUN_API_KEY, MAILGUN_DOMAIN and "
                    "MAILGUN_API_BASE_URL region; classic private keys usually "
                    "start with 'key-')"
                )
            return NotificationResult(
                provider_code=self.code,
                delivered=False,
                error=f"{exc}{hint}",
            )
        except Exception as exc:
            return NotificationResult(
                provider_code=self.code,
                delivered=False,
                error=str(exc),
            )
