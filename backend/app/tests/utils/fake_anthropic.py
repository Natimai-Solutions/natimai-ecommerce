"""An offline stand-in for ``anthropic.AsyncAnthropic`` (no test reaches the network).

Only the surface the AI writing uses: ``client.beta.messages.create(**kwargs)``.
Each call is recorded (``fake.calls``) and answered from a queue of
scripted outcomes: a response whose JSON is in a text block (as the API
returns it: nothing is parsed for us), a refusal, a truncation with partial
text, a fallback (the declining model's partial text, a ``fallback`` block,
then the fallback model's answer) with per-iteration usage, or an exception
to raise.

Batches (lot 3): ``client.messages.batches.create / retrieve / results /
cancel`` keep their batches in memory (``fake.batches``). A test ends one
with ``fake.end(batch_id, lines)``; ``results`` then streams the lines in
the order given (the real API gives no order either).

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
    text: str | None = None,
    declined_text: str | None = None,
    declined_by: str = "claude-opus-5-5",
) -> SimpleNamespace:
    """A ``BetaMessage``: a thinking block, then the JSON of ``parsed`` (or
    ``text``) in a text block. ``declined_text``: the declining model's
    partial text and a ``fallback`` block come first."""
    body = text if text is not None else (parsed.model_dump_json() if parsed else "")
    content: list[Any] = [SimpleNamespace(type="thinking", thinking="")]
    if declined_text is not None:
        content += [
            SimpleNamespace(type="text", text=declined_text),
            SimpleNamespace(
                type="fallback",
                from_=SimpleNamespace(model=declined_by),
                to=SimpleNamespace(model=model),
            ),
        ]
    if body:
        content.append(SimpleNamespace(type="text", text=body))
    return SimpleNamespace(
        model=model,
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=refusal_category)
        if refusal_category
        else None,
        usage=usage_ if usage_ is not None else usage(),
        content=content,
        _request_id="req_test_0001",
    )


def api_error(cls: type[anthropic.APIStatusError], status: int) -> Exception:
    request = httpx.Request("POST", "https://api.anthropic.invalid/v1/messages")
    reply = httpx.Response(status, request=request, headers={"request-id": "req_x"})
    return cls("scripted error", response=reply, body=None)


class _Messages:
    def __init__(self, owner: FakeAnthropic) -> None:
        self._owner = owner

    async def create(self, **kwargs: Any) -> Any:
        self._owner.calls.append(kwargs)
        if not self._owner.outcomes:
            raise AssertionError("FakeAnthropic: no scripted outcome left")
        outcome = self._owner.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def batch_message(
    parsed: BaseModel | None,
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "end_turn",
    usage_: Any = None,
    text: str | None = None,
    refusal_category: str | None = None,
) -> SimpleNamespace:
    """A ``Message`` of a batch result: the JSON is in a text block, after
    an (empty) thinking block, as the API returns it."""
    body = text if text is not None else (parsed.model_dump_json() if parsed else "")
    return SimpleNamespace(
        id="msg_batch_0001",
        model=model,
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=refusal_category)
        if refusal_category
        else None,
        usage=usage_ if usage_ is not None else usage(),
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=body),
        ],
    )


def line(custom_id: str, kind: str, message: Any = None) -> SimpleNamespace:
    """One line of the results file (``succeeded`` / ``errored`` /
    ``expired`` / ``canceled``)."""
    result = SimpleNamespace(type=kind)
    if kind == "succeeded":
        result.message = message
    if kind == "errored":
        result.error = SimpleNamespace(
            type="error", error=SimpleNamespace(type="api_error", message="x")
        )
    return SimpleNamespace(custom_id=custom_id, result=result)


class _Batches:
    def __init__(self, owner: FakeAnthropic) -> None:
        self._owner = owner

    async def create(self, *, requests: list[dict[str, Any]]) -> Any:
        owner = self._owner
        if owner.batch_errors:
            raise owner.batch_errors.pop(0)
        batch_id = f"msgbatch_{len(owner.batches) + 1:04d}"
        owner.batches[batch_id] = {
            "requests": list(requests),
            "status": "in_progress",
            "lines": [],
            "canceled": False,
        }
        return SimpleNamespace(id=batch_id, processing_status="in_progress")

    async def retrieve(self, batch_id: str) -> Any:
        owner = self._owner
        owner.retrieved.append(batch_id)
        if batch_id not in owner.batches:
            raise api_error(anthropic.NotFoundError, 404)
        return SimpleNamespace(
            id=batch_id, processing_status=owner.batches[batch_id]["status"]
        )

    async def results(self, batch_id: str) -> Any:
        lines = list(self._owner.batches[batch_id]["lines"])

        async def stream() -> Any:
            for item in lines:
                yield item

        return stream()

    async def cancel(self, batch_id: str) -> Any:
        self._owner.batches[batch_id]["canceled"] = True
        return SimpleNamespace(id=batch_id, processing_status="canceling")


class FakeAnthropic:
    """``client.beta.messages.create`` answered from a script; message
    batches kept in memory."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.outcomes: list[Any] = []
        self.beta = SimpleNamespace(messages=_Messages(self))
        self.batches: dict[str, dict[str, Any]] = {}
        #: Exceptions ``batches.create`` raises, in order.
        self.batch_errors: list[Exception] = []
        self.retrieved: list[str] = []
        self.messages = SimpleNamespace(batches=_Batches(self))
        #: The per-request options asked with ``with_options``.
        self.options: list[dict[str, Any]] = []

    def with_options(self, **options: Any) -> FakeAnthropic:
        self.options.append(options)
        return self

    def end(self, batch_id: str, lines: list[Any]) -> FakeAnthropic:
        """The batch has ended with these result lines."""
        self.batches[batch_id]["status"] = "ended"
        self.batches[batch_id]["lines"] = list(lines)
        return self

    def requests_of(self, batch_id: str) -> list[dict[str, Any]]:
        return list(self.batches[batch_id]["requests"])

    def queue(self, *outcomes: Any) -> FakeAnthropic:
        self.outcomes.extend(outcomes)
        return self


__all__ = [
    "FakeAnthropic",
    "api_error",
    "batch_message",
    "iteration",
    "line",
    "response",
    "usage",
]
