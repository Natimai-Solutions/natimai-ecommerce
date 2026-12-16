from app.api.base_router import BaseRouter
from app.api.policy import PUBLIC, Policy
from app.features.product.crud.brand import BrandCrud, crud_brand
from app.features.product.models.brand import (
    Brand,
    BrandCreate,
    BrandPublic,
    BrandsPublic,
    BrandUpdate,
)


class BrandRouter(
    BaseRouter[
        Brand,
        BrandCreate,
        BrandUpdate,
        BrandPublic,
        BrandsPublic,
        BrandCrud,
    ]
):
    """Represents brand router."""

    pass


# Public catalogue; writes are superuser-only.
router = BrandRouter(
    name="brand",
    tags=["brand"],
    crud=crud_brand,
    schema_public=BrandPublic,
    schema_publics=BrandsPublic,
    schema_create=BrandCreate,
    schema_update=BrandUpdate,
    policy=Policy(read=PUBLIC),
    sortable_fields={"name": Brand.name, "created_at": Brand.created_at},
    auto=True,
)
