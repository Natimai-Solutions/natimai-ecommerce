"""Sentry for every process (R8 / U3): API, worker, poller, health checker.

Only the API was initialised; a handler crashing in the worker was invisible.
``SENTRY_DSN`` empty or ``ENVIRONMENT=local`` → nothing is sent. What is
sent carries no personal data (see the options of :func:`init_sentry`).
"""

from __future__ import annotations

import logging

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

from app.core.config import settings

# Headers and query parameters whose name contains one of these are replaced
# by "[Filtered]", on top of the SDK's own list (auth, token, password,
# session…): they carry the client's address (X-Forwarded-For, X-Real-IP,
# CF-Connecting-IP…). Sentry's documented equivalent of the 2.x default.
_CLIENT_ADDRESS_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]


def init_sentry(component: str) -> bool:
    """Initialise the SDK for this process; returns whether it is active."""
    if not settings.SENTRY_DSN or settings.ENVIRONMENT == "local":
        return False
    sentry_sdk.init(
        dsn=str(settings.SENTRY_DSN),
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        # Sans ça staging et production se mélangent dans la même vue.
        environment=settings.ENVIRONMENT,
        release=settings.APP_RELEASE or None,
        # No personal data leaves for Sentry. The SDK collects most of it by
        # default: no user or IP, no cookies, no request or response body
        # (addresses, codes, passwords; incoming and outgoing calls alike), no
        # AI prompt or answer, no SQL or Redis parameters, no job arguments,
        # no local variables of the frames (the same values).
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {
                "request": {"mode": "denylist", "terms": _CLIENT_ADDRESS_TERMS}
            },
            "url_query_params": {"mode": "denylist", "terms": _CLIENT_ADDRESS_TERMS},
            "http_bodies": [],
            "gen_ai": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        integrations=[
            # No longer enabled by default: a record logged at ERROR (the
            # handlers' logger.error / logger.exception) becomes an event, the
            # INFO and WARNING ones its breadcrumbs. No Sentry Logs (level=None).
            LoggingIntegration(level=None, event_level=logging.ERROR),
        ],
    )
    sentry_sdk.set_tag("component", component)
    return True


__all__ = ["init_sentry"]
