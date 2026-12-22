"""Generic outbound JSON webhook (Make, Zapier, Slack, IFTTT…).

``post_json`` never raises: the callers (reminders, alerts) record the failure
and move on. A refusal decided here carries a code of the API error catalogue,
so the back office words it in the administrator's language. The URL is typed by an administrator, so three guards apply
(audit 2026-11):

* https only, to a host of ``OUTBOUND_WEBHOOK_ALLOWED_HOSTS`` — the request
  is rebuilt on the allow-list entry, never on the typed host;
* the connection reaches public addresses only, checked at connection time
  (``app/core/ssrf.py``: no DNS rebinding);
* no redirect followed.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import aiohttp

from app.core.config import settings
from app.core.ssrf import public_only_connector

logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=5)

URL_REFUSED = "webhook.url_refused"
REDIRECT_REFUSED = "webhook.redirect_refused"


class WebhookOutcome(NamedTuple):
    """What became of a webhook call."""

    delivered: bool
    #: English diagnostic of a failure (status and body, exception text).
    error: str | None = None
    #: Code of the API error catalogue, when the cause is a known one.
    code: str | None = None


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def allowed_webhook_url(url: str) -> str | None:
    """``url`` rebuilt on its allow-listed host, or None when refused."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port  # raises on "host:abc"
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or parts.username or parts.password:
        return None
    if port not in (None, 443):
        return None
    hostname = (parts.hostname or "").lower()
    allowed = [
        str(host).strip().lower()
        for host in settings.OUTBOUND_WEBHOOK_ALLOWED_HOSTS
        if str(host).strip()
    ]
    for host in allowed:
        # A name only: the connector checks what a name resolves to, an IP
        # literal would skip that check.
        if hostname == host and not _is_ip_literal(host):
            path = parts.path or "/"
            query = f"?{parts.query}" if parts.query else ""
            # The host part comes from the allow-list, not from the input.
            return f"https://{host}{path}{query}"
    return None


async def post_json(url: str, payload: dict[str, Any]) -> WebhookOutcome:
    """POST ``payload`` to ``url`` and say what became of it."""
    target = allowed_webhook_url(url)
    if target is None:
        return WebhookOutcome(
            False,
            "Webhook URL refused: https to an allowed service only "
            "(OUTBOUND_WEBHOOK_ALLOWED_HOSTS).",
            URL_REFUSED,
        )
    try:
        async with aiohttp.ClientSession(
            timeout=_TIMEOUT, connector=public_only_connector()
        ) as session:
            async with session.post(
                target, json=payload, allow_redirects=False
            ) as response:
                if 300 <= response.status < 400:
                    return WebhookOutcome(
                        False,
                        f"HTTP {response.status}: redirect refused",
                        REDIRECT_REFUSED,
                    )
                if response.status >= 400:
                    body = (await response.text())[:200]
                    return WebhookOutcome(False, f"HTTP {response.status}: {body}")
                return WebhookOutcome(True)
    except Exception as exc:  # noqa: BLE001 — a dead webhook must not raise
        logger.warning("Webhook unreachable: %s", type(exc).__name__)
        return WebhookOutcome(False, str(exc)[:500])
