"""The content types of the AI writing, one adapter each (lot 6).

Importing this package registers them, in this order (the « Traductions »
tab follows it for the types it lists).
"""

from __future__ import annotations

from app.features.ai_writing.adapters.blog_post import BlogPostAdapter
from app.features.ai_writing.adapters.brand import BrandAdapter
from app.features.ai_writing.adapters.brand_highlight import BrandHighlightAdapter
from app.features.ai_writing.adapters.category import CategoryAdapter
from app.features.ai_writing.adapters.content_page import ContentPageAdapter
from app.features.ai_writing.adapters.homepage import (
    HomepageBlockAdapter,
    HomepageSeoAdapter,
)
from app.features.ai_writing.adapters.media_asset import MediaAssetAdapter
from app.features.ai_writing.adapters.pack import PackAdapter, PackItemAdapter
from app.features.ai_writing.adapters.product import ProductAdapter
from app.features.ai_writing.adapters.spec_definition import SpecDefinitionAdapter
from app.features.ai_writing.registry import register

PRODUCT = register(ProductAdapter())
BRAND = register(BrandAdapter())
BRAND_HIGHLIGHT = register(BrandHighlightAdapter())
BLOG_POST = register(BlogPostAdapter())
# Lot 6, step 2: the shop's other texts.
PACK = register(PackAdapter())
PACK_ITEM = register(PackItemAdapter())
CATEGORY = register(CategoryAdapter())
CONTENT_PAGE = register(ContentPageAdapter())
HOMEPAGE_BLOCK = register(HomepageBlockAdapter())
HOMEPAGE_SEO = register(HomepageSeoAdapter())
SPEC_DEFINITION = register(SpecDefinitionAdapter())
# Lot 6, step 3: the images of the media library.
MEDIA_ASSET = register(MediaAssetAdapter())

__all__ = [
    "BLOG_POST",
    "BRAND",
    "BRAND_HIGHLIGHT",
    "CATEGORY",
    "CONTENT_PAGE",
    "HOMEPAGE_BLOCK",
    "HOMEPAGE_SEO",
    "MEDIA_ASSET",
    "PACK",
    "PACK_ITEM",
    "PRODUCT",
    "SPEC_DEFINITION",
]
