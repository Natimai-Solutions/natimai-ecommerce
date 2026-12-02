"""The content types of the AI writing, one adapter each (lot 6).

Importing this package registers them, in this order (the « Traductions »
tab and the counts follow it).
"""

from __future__ import annotations

from app.features.ai_writing.adapters.blog_post import BlogPostAdapter
from app.features.ai_writing.adapters.brand import BrandAdapter
from app.features.ai_writing.adapters.brand_highlight import BrandHighlightAdapter
from app.features.ai_writing.adapters.product import ProductAdapter
from app.features.ai_writing.registry import register

PRODUCT = register(ProductAdapter())
BRAND = register(BrandAdapter())
BRAND_HIGHLIGHT = register(BrandHighlightAdapter())
BLOG_POST = register(BlogPostAdapter())

__all__ = ["BLOG_POST", "BRAND", "BRAND_HIGHLIGHT", "PRODUCT"]
