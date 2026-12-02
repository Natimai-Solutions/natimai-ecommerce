"""An offline stand-in for ``anthropic.AsyncAnthropic`` (no test reaches the network).

Only the surface the AI writing uses: ``client.beta.messages.parse(**kwargs)``.
Each call is recorded (``fake.calls``) and answered from a queue of
scripted outcomes: a parsed response, a refusal, a truncation, a fallback
with per-iteration usage, or an exception to raise.

    fake = FakeAnthropic()
    fake.queue(fake.success(copy, model="claude-opus-5-5"))
    monkeypatch.setattr("app.features.ai_writing.client.get_client", lambda: fake)
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2 as httpx
from pydantic import BaseModel


def usage(
    input_tokens: int = 3000,
    output_tokens: int = 1500,
    *,
    cache_write: int = 0,
    cache_read: int = 0,
    iterations: list[Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_creation_input_tokens=cache_write,
        cache_read_input_tokens=cache_read,
        iterations=iterations,
    )


def iteration(
    kind: str, model: str, input_tokens: int, output_tokens: int
) -> SimpleNamespace:
    return SimpleNamespace(
        type=kind,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )


def response(
    parsed: BaseModel | None,
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "end_turn",
    usage_: Any = None,
    refusal_category: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        parsed_output=parsed,
        model=model,
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=refusal_category)
        if refusal_category
        else None,
        usage=usage_ if usage_ is not None else usage(),
        _request_id="req_test_0001",
    )


def api_error(cls: type[anthropic.APIStatusError], status: int) -> Exception:
    request = httpx.Request("POST", "https://api.anthropic.invalid/v1/messages")
    reply = httpx.Response(status, request=request, headers={"request-id": "req_x"})
    return cls("scripted error", response=reply, body=None)


class _Messages:
    def __init__(self, owner: FakeAnthropic) -> None:
        self._owner = owner

    async def parse(self, **kwargs: Any) -> Any:
        self._owner.calls.append(kwargs)
        if not self._owner.outcomes:
            raise AssertionError("FakeAnthropic: no scripted outcome left")
        outcome = self._owner.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeAnthropic:
    """``client.beta.messages.parse`` answered from a script."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.outcomes: list[Any] = []
        self.beta = SimpleNamespace(messages=_Messages(self))

    def queue(self, *outcomes: Any) -> FakeAnthropic:
        self.outcomes.extend(outcomes)
        return self


__all__ = ["FakeAnthropic", "api_error", "iteration", "response", "usage"]
