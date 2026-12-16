"""The values the content types (``registry``) exchange with the pipeline.

This module is a leaf: it imports nothing of the AI writing, so the registry
can name these types without an import cycle, not even one that only the
type checker follows.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.features.blog.models import BlogPostProduct


@dataclass(frozen=True)
class Issue:
    """What a check found in a draft (``blocking``: it cannot be applied)."""

    field: str
    code: str
    blocking: bool
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TranslationSource:
    """The French texts of one entity, and what the translation needs."""

    entity_type: str
    entity: Any
    lang: str
    #: Non-blank French texts, in a fixed order (a list for ``features``;
    #: ``product_label:<id>`` for the products an article cites).
    texts: dict[str, Any]
    #: Terms never translated (brands, models, part numbers).
    glossary: list[str]
    #: The translation in ``lang`` as it is now (same keys).
    current: dict[str, Any]
    label: str = ""
    #: Blog article: its cited-product rows, by product id.
    product_rows: dict[uuid.UUID, BlogPostProduct] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        """Fingerprint of the French texts (field names included)."""
        raw = json.dumps(self.texts, ensure_ascii=False, sort_keys=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
