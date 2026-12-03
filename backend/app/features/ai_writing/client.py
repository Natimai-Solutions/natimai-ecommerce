"""The one door to Claude.

:func:`get_client` is the only factory (tests replace it with a fake: no
test ever reaches the network). :func:`call_structured` sends one request
for a structured output and turns every outcome — success, refusal,
truncation, SDK error — into a :class:`CallResult` with a stable error code,
the model actually served and the cost. It never raises an SDK error and
never logs a request, a response body or the key.

Request shape (docs/internal/ecommerce/chantiers/CHANTIER_IA_REDACTION.md §3):
``client.beta.messages.create`` with ``output_config={"effort": …,
"format": <the Pydantic output model's JSON schema>}``, ``max_tokens=16000``;
not ``messages.parse``, which validates every text block inside the call,
before the stop reason can be read (a truncated or refused answer, or the
declining model's partial text before a fallback, would then lose its stop
reason, the fallback's answer and the usage). The answer is validated here,
after the stop reason, on the text after the last ``fallback`` block. No
``temperature``,
no prefill, no forced ``tool_choice`` and **no tools**. Thinking is left to
the model (adaptive on the 5.5 models). The server-side refusal fallback
(``fallbacks="default"``) is added on the models that accept it — not on
Haiku 5.5 (a 400), never in a batch.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import anthropic
from anthropic.types import ImageDimensionsTooLargeError
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.features.ai_writing.costs import NO_FALLBACK_MODELS, Cost, cost_of

logger = logging.getLogger(__name__)

MAX_TOKENS = 16_000
#: The user turn: a string (lots 1-5: sent as is, byte for byte) or a list
#: of content blocks (lot 6: images then text, ``ImageBlockParam`` /
#: ``TextBlockParam`` shapes).
UserContent = str | list[dict[str, Any]]
FALLBACK_BETA = "server-side-fallback-2026-07-01"
#: Seconds per attempt; with one retry a call stays under the ARQ job
#: timeout (600 s).
TIMEOUT_SECONDS = 240.0
MAX_RETRIES = 1

_client: Any | None = None


class AiNotConfigured(RuntimeError):
    """No ``ANTHROPIC_API_KEY`` in the server's environment."""


def api_key_present() -> bool:
    return bool((settings.ANTHROPIC_API_KEY or "").strip())


def get_client() -> Any:
    """The shared async client (built on first use, never at start-up)."""
    global _client
    if not api_key_present():
        raise AiNotConfigured("ANTHROPIC_API_KEY is not set")
    if _client is None:
        _client = anthropic.AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
            timeout=TIMEOUT_SECONDS,
            max_retries=MAX_RETRIES,
        )
    return _client


def reset_client() -> None:
    """Forget the client (tests, key rotation)."""
    global _client
    _client = None


def uses_fallback(model: str, *, batch: bool = False) -> bool:
    return not batch and model not in NO_FALLBACK_MODELS


@dataclass
class CallResult:
    """What one request gave."""

    #: ``succeeded`` / ``refused`` / ``failed``.
    status: str
    output: BaseModel | None = None
    model_served: str | None = None
    stop_reason: str | None = None
    #: Stable code of a failure (``ai.unavailable``…), translated by the admin.
    error_code: str | None = None
    request_id: str | None = None
    cost: Cost | None = None
    #: Refusal category, when the model declined.
    refusal_category: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def cost_usd(self) -> Decimal | None:
        return self.cost.usd if self.cost is not None else None


def request_kwargs(
    *,
    system: list[dict[str, Any]],
    user: UserContent,
    schema: type[BaseModel],
    model: str,
    effort: str,
) -> dict[str, Any]:
    """The arguments of ``beta.messages.create`` (separate for the tests)."""
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": effort, "format": output_format(schema)},
    }
    if uses_fallback(model):
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    return kwargs


async def call_structured(
    *,
    system: list[dict[str, Any]],
    user: UserContent,
    schema: type[BaseModel],
    model: str,
    effort: str,
) -> CallResult:
    """One structured request; every outcome comes back as a result."""
    try:
        client = get_client()
    except AiNotConfigured:
        return CallResult(status="failed", error_code="ai.not_configured")
    kwargs = request_kwargs(
        system=system, user=user, schema=schema, model=model, effort=effort
    )
    try:
        response = await client.beta.messages.create(**kwargs)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
        return CallResult(
            status="failed",
            error_code="ai.auth_failed",
            request_id=getattr(exc, "request_id", None),
        )
    except anthropic.RateLimitError as exc:
        return CallResult(
            status="failed",
            error_code="ai.rate_limited",
            request_id=getattr(exc, "request_id", None),
        )
    except ImageDimensionsTooLargeError as exc:
        # An image larger than the model takes (lot 6): never billed.
        logger.warning("Claude API refused an image (request %s)", exc.request_id)
        return CallResult(
            status="failed", error_code="ai.image_rejected", request_id=exc.request_id
        )
    except anthropic.APIStatusError as exc:
        logger.warning(
            "Claude API error %s (request %s)", exc.status_code, exc.request_id
        )
        return CallResult(
            status="failed", error_code="ai.unavailable", request_id=exc.request_id
        )
    except anthropic.APIConnectionError:
        logger.warning("Claude API unreachable")
        return CallResult(status="failed", error_code="ai.unavailable")

    served = str(getattr(response, "model", None) or model)
    result = CallResult(
        status="succeeded",
        model_served=served,
        stop_reason=getattr(response, "stop_reason", None),
        request_id=getattr(response, "_request_id", None),
        cost=cost_of(getattr(response, "usage", None), served),
    )
    # The stop reason first: a refused or truncated answer has no usable
    # content.
    if result.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        result.status = "refused"
        result.error_code = "ai.refused"
        result.refusal_category = getattr(details, "category", None)
        return result
    if result.stop_reason == "max_tokens":
        result.status = "failed"
        result.error_code = "ai.truncated"
        return result
    try:
        result.output = schema.model_validate_json(_message_text(response))
    except ValidationError:
        result.status = "failed"
        result.error_code = "ai.invalid_output"
    return result


# --------------------------------------------------------------------------
# Message Batches (lot 3): half price, asynchronous, no server-side fallback
# (the Batches API refuses the parameter). Same frozen, cached system prompt
# as one by one; the output schema goes in ``output_config.format`` (the
# ``parse`` helper does not exist for batches), and each answer is validated
# with ``Model.model_validate_json`` when it comes back.


def output_format(schema: type[BaseModel]) -> dict[str, Any]:
    """The ``output_config.format`` of ``schema`` (the SDK's own transform,
    as ``messages.parse`` does it)."""
    return {"type": "json_schema", "schema": anthropic.transform_schema(schema)}


def batch_request(
    *,
    custom_id: str,
    system: list[dict[str, Any]],
    user: UserContent,
    schema: type[BaseModel],
    model: str,
    effort: str,
) -> dict[str, Any]:
    """One item of ``messages.batches.create`` (``custom_id`` = the
    generation id; results come back in any order)."""
    return {
        "custom_id": custom_id,
        "params": {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": effort, "format": output_format(schema)},
        },
    }


def batch_error_code(exc: Exception) -> str:
    """The stable code of an SDK error on a batch call (most precise first)."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "ai.auth_failed"
    if isinstance(exc, anthropic.NotFoundError):
        return "ai.batch.not_found"
    if isinstance(exc, anthropic.RateLimitError):
        return "ai.rate_limited"
    if isinstance(exc, anthropic.APIStatusError):
        logger.warning(
            "Claude batch API error %s (request %s)", exc.status_code, exc.request_id
        )
        return "ai.unavailable"
    if isinstance(exc, anthropic.APIConnectionError):
        logger.warning("Claude batch API unreachable")
        return "ai.unavailable"
    raise exc


#: The SDK errors a batch call may raise (translated by :func:`batch_error_code`).
BATCH_ERRORS: tuple[type[Exception], ...] = (
    anthropic.APIStatusError,
    anthropic.APIConnectionError,
)


def _message_text(message: Any) -> str:
    """The answer's text: the text blocks after the last ``fallback`` block
    (what came before is the declining model's, cut mid-way)."""
    parts: list[str] = []
    for block in getattr(message, "content", None) or []:
        kind = getattr(block, "type", None)
        if kind == "fallback":
            parts = []
        elif kind == "text":
            parts.append(str(getattr(block, "text", "") or ""))
    return "".join(parts)


def batch_message_result(message: Any, schema: type[BaseModel]) -> CallResult:
    """A ``succeeded`` batch item as a :class:`CallResult` (cost at half
    price, stop reason checked before the content, JSON validated)."""
    served = str(getattr(message, "model", None) or "")
    result = CallResult(
        status="succeeded",
        model_served=served or None,
        stop_reason=getattr(message, "stop_reason", None),
        request_id=getattr(message, "id", None),
        cost=cost_of(getattr(message, "usage", None), served or None, batch=True),
    )
    if result.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        result.status = "refused"
        result.error_code = "ai.refused"
        result.refusal_category = getattr(details, "category", None)
        return result
    if result.stop_reason == "max_tokens":
        result.status = "failed"
        result.error_code = "ai.truncated"
        return result
    try:
        result.output = schema.model_validate_json(_message_text(message))
    except ValidationError:
        result.status = "failed"
        result.error_code = "ai.invalid_output"
    return result


__all__ = [
    "BATCH_ERRORS",
    "batch_error_code",
    "batch_message_result",
    "batch_request",
    "output_format",
    "FALLBACK_BETA",
    "MAX_TOKENS",
    "UserContent",
    "AiNotConfigured",
    "CallResult",
    "api_key_present",
    "call_structured",
    "get_client",
    "request_kwargs",
    "reset_client",
    "uses_fallback",
]
