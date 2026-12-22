"""The stock a checkout reserves, line by line: local stock first, then the
supplier's.

Each reservation writes a pending outgoing stock movement; the reason of a
local one carries ``LOCAL_SEGMENT_MARKER``, which tells
``inventory/services/stock_release.py`` where to give the units back.
"""

import uuid
from decimal import Decimal

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.inventory.crud import crud_inventory, crud_stock_movement
from app.features.inventory.models.stock_movement import (
    LOCAL_SEGMENT_MARKER,
    InventoryStockMovementCreate,
    MovementStatus,
    MovementType,
    ReferenceType,
)
from app.features.inventory.services.availability import supplier_available_quantity
from app.features.order.services.fulfillment import (
    FulfillmentAllocation,
    FulfillmentSegment,
)
from app.features.place.models import Place
from app.features.product.models.product import (
    BACKORDER_MODES,
    AvailabilityMode,
    Product,
)
from app.features.user.models.user import User


def _supplier_segment_for_origin(origin: Place | None) -> FulfillmentSegment:
    """How goods bought from this supplier reach the customer.

    Read from the supplier's place, never from the address text: a place
    flagged ``dropship_enabled`` ships straight to the customer; every other
    supplier's goods regroup at the main warehouse first.
    """
    if origin is not None and origin.dropship_enabled is True:
        return FulfillmentSegment.SUPPLIER_DIRECT
    return FulfillmentSegment.VIA_MAIN_WAREHOUSE


def _plan_checkout_fulfillment_segments(
    *,
    product: Product,
    quantity: int,
    local_available: Decimal,
    supplier_available: Decimal,
    supplier_segment: FulfillmentSegment = FulfillmentSegment.VIA_MAIN_WAREHOUSE,
    local_place_id: uuid.UUID | None = None,
    supplier_place_id: uuid.UUID | None = None,
    backorder: bool = False,
) -> list[FulfillmentAllocation]:
    """Split a line between local stock and the supplier (``supplier_segment``).

    ``backorder`` (pre-order modes): the supplier segment takes whatever the
    local stock does not cover, even beyond the supplier's known quantity.
    """
    requested_quantity = Decimal(quantity)
    total_available = local_available + supplier_available

    if total_available < requested_quantity and not backorder:
        raise AppError(
            code="cart.stock.insufficient",
            status_code=409,
            # Named and counted: the customer read « Insufficient stock for
            # product <uuid>: requested=… » and could not tell which line.
            message=(
                "“{product_name}”: only {available} left. Adjust the quantity to continue."
            ),
            details={
                "product_id": str(product.id),
                "product_name": getattr(product, "name", None),
                "available": str(total_available),
                "requested": str(requested_quantity),
                "local_available": str(local_available),
                "supplier_available": str(supplier_available),
            },
        )

    local_to_reserve = min(local_available, requested_quantity)
    supplier_to_reserve = requested_quantity - local_to_reserve

    segments: list[FulfillmentAllocation] = []
    if local_to_reserve > 0:
        segments.append(
            FulfillmentAllocation(
                segment=FulfillmentSegment.LOCAL,
                quantity=local_to_reserve,
                origin_place_id=local_place_id,
            )
        )

    if supplier_to_reserve > 0:
        segments.append(
            FulfillmentAllocation(
                segment=supplier_segment,
                quantity=supplier_to_reserve,
                origin_place_id=supplier_place_id,
            )
        )

    return segments


async def reserve_stock_for_checkout(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    product: Product,
    quantity: int,
    current_user: User,
) -> list[FulfillmentAllocation]:
    """Reserve local stock first, then the supplier's; return the allocations."""
    quantity_decimal = Decimal(quantity)
    inventory = await crud_inventory.get_by_product_and_place(
        session=session,
        product_id=product.id,
        place_id=None,
    )

    local_available = inventory.quantity if inventory is not None else Decimal("0.00")
    # Supplier stock counts for every product that has a supplier: the synced
    # ones (refreshed by the inventory sync) and the manual ones linked to a
    # generic supplier, whose quantity the admin maintains by hand or by file.
    # Same rule as the storefront display (inventory/services/availability).
    supplier_available = supplier_available_quantity(product)

    # Pre-order modes (« sur commande » / continu): the line is accepted beyond
    # the known stock and nothing is reserved at the supplier — the goods are
    # bought when the grouped departure closes. ``on_demand`` still needs the
    # supplier to show stock at the last refresh (spec: orderable while > 0).
    mode = AvailabilityMode(
        getattr(product, "availability_mode", None) or AvailabilityMode.STOCK
    ).value
    backorder = mode in BACKORDER_MODES
    if mode == AvailabilityMode.ON_DEMAND and supplier_available <= 0:
        raise AppError(
            code="cart.stock.unavailable",
            status_code=409,
            message=(
                "“{product_name}” is no longer available from the supplier: remove it from the cart to continue."
            ),
            details={
                "product_id": str(product.id),
                "product_name": getattr(product, "name", None),
                "availability_mode": mode,
            },
        )

    supplier_place_id = getattr(product, "supplier_place_id", None)
    supplier_place = (
        await session.get(Place, supplier_place_id)
        if supplier_place_id is not None
        else None
    )

    segments = _plan_checkout_fulfillment_segments(
        product=product,
        quantity=quantity,
        local_available=local_available,
        supplier_available=supplier_available,
        supplier_segment=_supplier_segment_for_origin(supplier_place),
        local_place_id=inventory.place_id if inventory is not None else None,
        supplier_place_id=supplier_place_id,
        backorder=backorder,
    )

    for segment in segments:
        if segment.segment == FulfillmentSegment.LOCAL:
            if inventory is None:
                raise AppError(
                    code="cart.stock.insufficient",
                    status_code=409,
                    message=(
                        "“{product_name}”: only {available} left. Adjust the quantity to continue."
                    ),
                    details={
                        "product_id": str(product.id),
                        "product_name": product.name,
                        "available": int(local_available + supplier_available),
                        "requested": str(quantity_decimal),
                        "local_available": str(local_available),
                        "supplier_available": str(supplier_available),
                        "reason": "local_inventory_missing",
                    },
                )

            inventory.quantity -= segment.quantity
            session.add(inventory)

            await crud_stock_movement.create_draft(
                session=session,
                data=InventoryStockMovementCreate(
                    movement_type=MovementType.OUTGOING.value,
                    reference_type=ReferenceType.ORDER.value,
                    reference_id=order_id,
                    from_place_id=inventory.place_id,
                    to_place_id=None,
                    product_id=product.id,
                    quantity=segment.quantity,
                    unit_cost=product.base_price,
                    reason=f"Local stock reserved during checkout ({LOCAL_SEGMENT_MARKER})",
                    status=MovementStatus.PENDING.value,
                ),
                user=current_user,
            )
            continue

        if backorder:
            # No reservation: the supplier quantity is a snapshot the sync
            # overwrites, and a release would only inflate it.
            continue

        product.supplier_quantity -= segment.quantity
        session.add(product)

        supplier_reason = (
            f"Supplier stock reserved during checkout (segment={segment.segment.value})"
        )

        await crud_stock_movement.create_draft(
            session=session,
            data=InventoryStockMovementCreate(
                movement_type=MovementType.OUTGOING.value,
                reference_type=ReferenceType.ORDER.value,
                reference_id=order_id,
                from_place_id=None,
                to_place_id=None,
                product_id=product.id,
                quantity=segment.quantity,
                unit_cost=product.base_price,
                reason=supplier_reason,
                status=MovementStatus.PENDING.value,
            ),
            user=current_user,
        )

    return segments
