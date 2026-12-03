"""AI writing, lot 3 (catalogue batches), offline: the request shape, the
reading of a result, the costs and the alerts. The full cycle on a real
database is in ``integration/test_ai_writing_batches.py``."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import anthropic
import pytest

from app.core import operator_messages
from app.features.ai_writing import batches, client, costs, prompts
from app.features.ai_writing.schemas import ProductCopy
from app.features.ai_writing.selection import (
    CONTENT_FILTERS,
    BatchSelection,
    content_condition,
)
from app.tests.utils import fake_anthropic as fa


def _copy() -> ProductCopy:
    return ProductCopy.model_validate(
        {
            "insufficient_data": False,
            "name": "HP 250 G10 15,6 pouces",
            "description": "Portable HP 250 G10.",
            "long_description_html": "<p>Portable.</p>",
            "features": ["Écran 15,6 pouces", "16 Go", "512 Go"],
            "seo_title": "HP 250 G10",
            "seo_description": "Portable HP 250 G10.",
            "facts_used": {
                "name": ["F1"],
                "description": [],
                "long_description": [],
                "features": [],
                "seo_title": [],
                "seo_description": [],
            },
            "missing_facts": [],
        }
    )


def _request(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "custom_id": "6f1c",
        "system": prompts.system_blocks("Vouvoiement."),
        "user": "<faits>\nF1 …\n</faits>",
        "schema": ProductCopy,
        "model": "claude-opus-5-5",
        "effort": "low",
    }
    values.update(overrides)
    return client.batch_request(**values)


def test_a_batch_request_has_the_cached_prompt_the_schema_and_no_fallback() -> None:
    request = _request()
    params = request["params"]
    assert request["custom_id"] == "6f1c"
    # The Batches API refuses the server-side fallback: never sent.
    assert "fallbacks" not in params and "betas" not in params
    assert params["max_tokens"] == client.MAX_TOKENS
    assert params["model"] == "claude-opus-5-5"
    assert params["output_config"]["effort"] == "low"
    fmt = params["output_config"]["format"]
    assert fmt == {
        "type": "json_schema",
        "schema": anthropic.transform_schema(ProductCopy),
    }
    assert fmt["schema"]["additionalProperties"] is False
    # Same frozen, cached system prompt as one by one.
    assert params["system"][0]["text"] == prompts.PRODUCT_SHEET_SYSTEM
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert params["messages"] == [
        {"role": "user", "content": "<faits>\nF1 …\n</faits>"}
    ]
    for key in ("temperature", "top_p", "top_k", "tools", "tool_choice", "thinking"):
        assert key not in params
    # Serialisable as is (it goes over the wire in one JSON body).
    json.dumps(request)


def test_the_system_prompt_is_identical_from_one_item_to_the_next() -> None:
    first = _request(custom_id="a", user="one")["params"]["system"]
    second = _request(custom_id="b", user="two")["params"]["system"]
    assert json.dumps(first) == json.dumps(second)


def test_a_succeeded_item_is_read_and_costed_at_half_price() -> None:
    message = fa.batch_message(_copy(), usage_=fa.usage(3000, 1500))
    result = client.batch_message_result(message, ProductCopy)
    assert result.status == "succeeded"
    assert isinstance(result.output, ProductCopy)
    assert result.output.name == "HP 250 G10 15,6 pouces"
    # One by one: 3000 × 4 + 1500 × 20 per million = 0.042 → half in a batch.
    assert result.cost_usd == Decimal("0.021000")
    assert result.cost is not None and result.cost.models == ("claude-opus-5-5",)


@pytest.mark.parametrize(
    ("message", "status", "code"),
    [
        (
            fa.batch_message(None, stop_reason="refusal", refusal_category="cyber"),
            "refused",
            "ai.refused",
        ),
        (fa.batch_message(None, stop_reason="max_tokens"), "failed", "ai.truncated"),
        (fa.batch_message(None, text='{"name": "cut'), "failed", "ai.invalid_output"),
        (fa.batch_message(None, text='{"name": "x"}'), "failed", "ai.invalid_output"),
    ],
)
def test_a_bad_item_is_a_stable_code_but_its_cost_is_counted(
    message: Any, status: str, code: str
) -> None:
    result = client.batch_message_result(message, ProductCopy)
    assert (result.status, result.error_code) == (status, code)
    assert result.output is None
    # The tokens were billed all the same.
    assert result.cost_usd == Decimal("0.021000")


def test_an_unknown_model_served_in_a_batch_is_priced_high_and_reported() -> None:
    message = fa.batch_message(_copy(), model="claude-future-9")
    result = client.batch_message_result(message, ProductCopy)
    assert result.cost is not None
    assert result.cost.unknown_models == ("claude-future-9",)


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (fa.api_error(anthropic.AuthenticationError, 401), "ai.auth_failed"),
        (fa.api_error(anthropic.PermissionDeniedError, 403), "ai.auth_failed"),
        (fa.api_error(anthropic.NotFoundError, 404), "ai.batch.not_found"),
        (fa.api_error(anthropic.RateLimitError, 429), "ai.rate_limited"),
        (fa.api_error(anthropic.InternalServerError, 500), "ai.unavailable"),
    ],
)
def test_batch_api_errors_become_stable_codes(exc: Exception, code: str) -> None:
    assert client.batch_error_code(exc) == code


def test_the_chained_translation_estimate_is_shown_apart() -> None:
    one = costs.translation_estimate("claude-opus-5-5")
    # 4 000 × 4 + 3 000 × 20 per million, half price.
    assert one == Decimal("0.038000")
    plan = batches.BatchPlan(model="claude-opus-5-5", effort="low", max_items=300)
    assert plan.estimated_usd == 0 and plan.translation_usd == 0


def test_content_filters_are_known_and_an_unknown_one_is_ignored() -> None:
    for name in CONTENT_FILTERS:
        assert content_condition(name) is not None
    assert content_condition("everything") is None


def test_a_selection_caps_the_hand_picked_list() -> None:
    with pytest.raises(ValueError):
        BatchSelection.model_validate(
            {"product_ids": [f"00000000-0000-0000-0000-{i:012d}" for i in range(301)]}
        )


def test_the_poller_runs_every_ten_minutes() -> None:
    (job,) = batches.get_ai_batch_cron_jobs()
    assert job.name == "ai_poll_batches"
    assert sorted(job.minute) == [3, 13, 23, 33, 43, 53]


@pytest.mark.parametrize(
    ("key", "values"),
    [
        (
            "ai.batch_failed",
            {"batch": "1a2b3c4d", "failed": "7", "total": "20", "pct": "35"},
        ),
        (
            "ai.batch_stuck",
            {"batch": "1a2b3c4d", "hours": "27", "submitted": "2026-12-01 08:00 UTC"},
        ),
    ],
)
def test_batch_operator_messages_exist_in_both_languages(
    key: str, values: dict[str, str]
) -> None:
    fr = operator_messages.operator_text(key, "fr", **values)
    en = operator_messages.operator_text(key, "en", **values)
    assert fr and en and fr != en
    for value in values.values():
        assert value in fr and value in en
