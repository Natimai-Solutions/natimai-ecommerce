"""What :func:`app.core.sentry.init_sentry` lets reach Sentry.

sentry-sdk 3 collects personal data by default (user, cookies, bodies, AI
prompts, local variables…) and only logs ERROR records as events when its
logging integration is listed: the options of ``init_sentry`` turn the first
off and the second on. Once initialised, the SDK patches FastAPI, logging,
SQLAlchemy… for the whole process, so the check runs in a child interpreter,
whose transport keeps the envelopes instead of sending them.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

_CHILD = r"""
import json
import logging

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import HttpUrl
from sentry_sdk.transport import Transport

from app.core.config import settings
from app.core.sentry import init_sentry

envelopes = []


class KeepTransport(Transport):
    def capture_envelope(self, envelope):
        envelopes.append(envelope)


real_init = sentry_sdk.init
sentry_sdk.init = lambda **kwargs: real_init(transport=KeepTransport(kwargs), **kwargs)
# The settings refuse the test secrets outside local: switch once loaded.
object.__setattr__(settings, "ENVIRONMENT", "staging")
object.__setattr__(settings, "SENTRY_DSN", HttpUrl("https://key@127.0.0.1:9/1"))
active = init_sentry("api")

api = FastAPI()


@api.post("/orders/{order_id}")
async def fail(order_id: int, request: Request) -> None:
    body = await request.json()
    password = body["password"]
    raise RuntimeError("handler failed")


with TestClient(api, raise_server_exceptions=False) as client:
    client.cookies.set("refresh_token", "cookie-value")
    client.post(
        "/orders/7?token=query-token&q=laptop",
        json={"password": "body-password"},
        headers={
            "X-Forwarded-For": "203.0.113.9",
            "X-Real-IP": "203.0.113.9",
            "CF-Connecting-IP": "203.0.113.9",
            "Authorization": "Bearer header-token",
        },
    )

logging.getLogger("app.check").error("supplier sync failed: %s", "timeout")
sentry_sdk.flush()
events = [
    item.payload.json
    for envelope in envelopes
    for item in envelope.items
    if item.type == "event"
]
print(json.dumps({"active": active, "events": events}))
"""


def _events() -> tuple[bool, list[dict[str, Any]]]:
    done = subprocess.run(
        [sys.executable, "-c", _CHILD],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    result = json.loads(done.stdout.strip().splitlines()[-1])
    return result["active"], result["events"]


def test_events_carry_no_personal_data_and_logged_errors_are_sent() -> None:
    active, events = _events()
    assert active
    crash, logged = events
    assert crash["exception"]["values"][-1]["type"] == "RuntimeError"
    assert logged["logentry"]["formatted"] == "supplier sync failed: timeout"
    for event in events:
        assert event["tags"] == {"component": "api"}
        assert "user" not in event

    request = crash["request"]
    assert "cookies" not in request
    assert "data" not in request
    for header in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "authorization"):
        assert request["headers"][header] == "[Filtered]"
    assert request["query_string"] == "token=%5BFiltered%5D&q=laptop"
    frames = [
        frame
        for value in crash["exception"]["values"]
        for frame in value["stacktrace"]["frames"]
    ]
    assert not any("vars" in frame for frame in frames)

    sent = json.dumps(events)
    for secret in (
        "body-password",
        "cookie-value",
        "203.0.113.9",
        "header-token",
        "query-token",
    ):
        assert secret not in sent
