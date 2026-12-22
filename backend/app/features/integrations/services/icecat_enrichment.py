"""Icecat enrichment of a product: the field mapping and the job triggers.

The mapping is pure (no I/O). The triggers queue the ARQ jobs of
:mod:`app.tasks.icecat_tasks` by name, so the code that asks for an enrichment
(the supplier sync, the routes) never imports the task modules.
"""

import datetime
from typing import Any, cast

from app.features.integrations.models.icecat_sync import IcecatProductData
from app.features.product.models.product import Product, ProductUpdate
from app.features.product.services.overrides import strip_locked


def update_product_with_icecat_data(
    icecat_product_data: IcecatProductData,
) -> ProductUpdate:
    """
    Create a ProductUpdate object from IcecatProductData

    Args:
        icecat_product_data: Icecat product data
    Returns:
        ProductUpdate object with fields to update
    """
    update_data = ProductUpdate()

    if icecat_product_data.description:
        update_data.description = icecat_product_data.description

    if icecat_product_data.long_description:
        update_data.long_description = icecat_product_data.long_description

    if icecat_product_data.specifications:
        update_data.technical_specifications = icecat_product_data.specifications

    if icecat_product_data.features:
        update_data.features = icecat_product_data.features

    if icecat_product_data.images:
        update_data.icecat_images = icecat_product_data.images

    if icecat_product_data.release_date:
        update_data.release_date = icecat_product_data.release_date

    if icecat_product_data.end_of_life_date:
        update_data.end_of_life_date = icecat_product_data.end_of_life_date

    if icecat_product_data.image_url:
        update_data.image_url = icecat_product_data.image_url

    if icecat_product_data.icecat_id:
        update_data.enrichment_supplier_id = icecat_product_data.icecat_id

    if icecat_product_data.weight_kg is not None:
        update_data.weight = icecat_product_data.weight_kg

    if icecat_product_data.dimensions_length_cm is not None:
        update_data.dimensions_length = icecat_product_data.dimensions_length_cm

    if icecat_product_data.dimensions_width_cm is not None:
        update_data.dimensions_width = icecat_product_data.dimensions_width_cm

    if icecat_product_data.dimensions_height_cm is not None:
        update_data.dimensions_height = icecat_product_data.dimensions_height_cm

    update_data.is_enriched = True
    update_data.last_enrichment_sync = datetime.datetime.now(tz=datetime.UTC)

    return update_data


def enrichment_payload(
    product: Product, icecat_product_data: IcecatProductData
) -> dict[str, Any]:
    """The fields to apply to ``product``: the enrichment minus the locks.

    An admin who corrected the description or the image (A14) must not see it
    go back to the Icecat value on the next run: same rule as the supplier
    sync, see ``product/services/overrides.py``. The ``is_enriched`` /
    ``last_enrichment_sync`` markers are never locked.
    """
    update_data = update_product_with_icecat_data(icecat_product_data)
    return strip_locked(
        update_data.model_dump(exclude_unset=True), product.overridden_fields
    )


async def trigger_product_enrichment(product_id: str) -> str:
    """
    Trigger Icecat enrichment for a single product

    Args:
        product_id: Product ID to enrich

    Returns:
        Job ID
    """
    from app.core.arq_pool import get_arq_pool

    arq_pool = await get_arq_pool()  # type: ignore[no-untyped-call]

    job = await arq_pool.enqueue_job(
        "enrich_product_with_icecat_task", product_id=product_id
    )
    return cast(str, job.job_id)


async def trigger_batch_enrichment(limit: int = 50) -> str:
    """
    Trigger batch Icecat enrichment

    Args:
        limit: Maximum number of products to process

    Returns:
        Job ID
    """
    from app.core.arq_pool import get_arq_pool

    arq_pool = await get_arq_pool()  # type: ignore[no-untyped-call]

    job = await arq_pool.enqueue_job("batch_enrich_products_task", limit=limit)
    return cast(str, job.job_id)
