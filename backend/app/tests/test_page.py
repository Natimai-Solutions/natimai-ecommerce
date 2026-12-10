"""``Page[T]``: the ``{data, count}`` envelope of every list, subclassed per
resource so its OpenAPI name is its own, both fields required."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlmodel import SQLModel

from app.features.base.page import Page


class ItemPublic(SQLModel):
    """One item as the API shows it."""

    id: uuid.UUID
    name: str


class ItemsPublic(Page[ItemPublic]):
    """One page of items."""


class _Row:
    """An ORM row: attributes, not a dict."""

    def __init__(self, name: str) -> None:
        self.id = uuid.uuid4()
        self.name = name


def test_a_page_validates_the_rows_of_a_query() -> None:
    page = ItemsPublic.model_validate({"data": [_Row("a"), _Row("b")], "count": 7})

    assert [item.name for item in page.data] == ["a", "b"]
    assert all(isinstance(item, ItemPublic) for item in page.data)
    assert page.count == 7


def test_both_fields_are_required() -> None:
    with pytest.raises(ValidationError):
        ItemsPublic.model_validate({"data": []})
    with pytest.raises(ValidationError):
        ItemsPublic.model_validate({"count": 0})


@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_the_schema_requires_both_fields(mode: Any) -> None:
    schema = ItemsPublic.model_json_schema(mode=mode)

    assert schema["required"] == ["data", "count"]
    assert schema["description"] == "One page of items."


def test_a_subclass_keeps_its_component_name() -> None:
    app = FastAPI()

    @app.get("/items", response_model=ItemsPublic)
    async def list_items() -> Any:
        return {"data": [], "count": 0}

    components = app.openapi()["components"]["schemas"]

    assert "ItemsPublic" in components
    assert not [name for name in components if name.startswith("Page")]
    assert components["ItemsPublic"]["required"] == ["data", "count"]
