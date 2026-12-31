"""
CRUD for delivery routes and their steps.
"""

# mypy: disable-error-code="arg-type,attr-defined"

import uuid
from typing import Any

from sqlmodel import and_, col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.crud import CrudBase
from app.features.shipping.models.route import (
    ShippingRoute,
    ShippingRouteCreate,
    ShippingRouteUpdate,
)


async def _prices_follow_the_routes(session: AsyncSession, reason: str) -> None:
    from app.features.shipping.services.import_routes import forget_import_routes
    from app.tasks.pricing_tasks import schedule_price_refresh

    forget_import_routes(session)
    await schedule_price_refresh(reason=reason)


async def _require_mode_into_customs(
    session: AsyncSession,
    *,
    to_place_id: Any,
    service_level: str | None,
    is_active: bool | None = True,
    is_to_customer: bool | None = False,
) -> None:
    """A route into a customs clearance place is an import route: it needs a
    mode (rapide, économique…).

    The article price holds the freight of the routes carrying a mode, while
    the checkout leaves out of the shipping fees every route ending where
    customs clear. A route into customs without a mode fell between the two:
    its freight was billed nowhere (review of 17/11/2026, decision of
    18/11/2026: refuse it when it is saved).
    """
    from app.core.errors import AppError

    if is_to_customer:
        # A last leg (pickup, delivery) is never an import route, even one
        # ending at the customs warehouse (in-store pickup there): a mode on
        # it made the product page price « rapide » on it, with no freight
        # (December 2026).
        if service_level:
            raise AppError(
                code="shipping_route.import_mode_on_last_leg",
                status_code=400,
                message=(
                    "A route to the customer is not an import route: it takes no mode (fast, economy…)."
                ),
                details={"field": "service_level"},
            )
        return
    # An inactive route carries nothing: switching an old one off stays possible.
    if service_level or to_place_id is None or is_active is False:
        return
    from app.features.place.models import Place

    place = await session.get(Place, to_place_id)
    if place is not None and place.customs_clearance:
        raise AppError(
            code="shipping_route.import_mode_required",
            status_code=400,
            message=(
                "A route into a customs clearance place is an import route: choose its mode (fast, economy…)."
            ),
            details={"to_place_id": str(to_place_id), "field": "service_level"},
        )


#: How a route bills its freight (``route_metadata["billing_basis"]``, read by
#: ``resolve_billable_weight``): the greater of the actual and the volumetric
#: weight (a sea tariff quoted per m³ / per tonne), or the actual weight alone.
BILLING_BASES = ("volumetric_max", "actual_weight")


def _check_freight_billing(route_metadata: Any) -> None:
    """Refuse a billing basis or a volumetric factor the freight computation
    would silently read as its default (an unknown basis bills by volume, a
    non-numeric factor falls back to 167 / 1000 kg per m³)."""
    from decimal import Decimal, InvalidOperation

    from app.core.errors import AppError

    if not isinstance(route_metadata, dict):
        return
    basis = route_metadata.get("billing_basis")
    if basis is not None and basis not in BILLING_BASES:
        raise AppError(
            code="shipping_route.billing_basis_invalid",
            status_code=400,
            message=(
                "Freight is billed on the actual weight, or on the greater of the weight and the volume."
            ),
            details={"field": "billing_basis"},
        )
    factor = route_metadata.get("dim_factor_kg_per_m3")
    if factor is None or basis == "actual_weight":
        # Billed on the actual weight, the factor is never read.
        return
    try:
        value = Decimal(str(factor))
    except (InvalidOperation, ValueError):
        value = Decimal("0")
    if not value.is_finite() or value <= 0:
        raise AppError(
            code="shipping_route.dim_factor_invalid",
            status_code=400,
            message="The weight counted per cubic metre must be a positive number.",
            details={"field": "dim_factor_kg_per_m3"},
        )


#: ``route_metadata`` keys the last-leg tariff reads and the import freight
#: does not (a minimum, a maximum, a fee on the value, a tariff per pound).
_LAST_LEG_TARIFF_KEYS = (
    "min_total",
    "max_total",
    "value_rate",
    "price_per_value_rate",
    "value_percent",
    "price_per_value_percent",
)


def _unread_import_tariff(values: Any) -> list[str]:
    """The tariff fields of ``values`` an import route would not bill by."""
    found = [
        name
        for name in ("weight_bands", "free_shipping_threshold")
        # A threshold of 0 is one: free from the first franc.
        if values.get(name) not in (None, [])
    ]
    metadata = values.get("route_metadata")
    if isinstance(metadata, dict):
        found += [k for k in _LAST_LEG_TARIFF_KEYS if metadata.get(k) is not None]
        if str(metadata.get("weight_unit") or "kg").strip().lower() != "kg":
            found.append("weight_unit")
    return found


def _refuse_unread_import_tariff(values: Any) -> None:
    """An import route's freight enters the unit price, article by article:
    its price per kg and its fixed cost spread per kg, nothing else
    (``import_freight_rate``). A weight grid typed there was ignored without a
    word, and a grid with no price per kg priced every article freight free."""
    from app.core.errors import AppError

    unread = _unread_import_tariff(values)
    if unread:
        raise AppError(
            code="shipping_route.import_tariff_unsupported",
            status_code=400,
            message=(
                "The price of an import route is a price per kg and a fixed cost: weight bands, a free-shipping threshold and minimum, maximum or value-based fees do not apply to it."
            ),
            details={"fields": unread},
        )


class ShippingRouteCrud(
    CrudBase[ShippingRoute, ShippingRouteCreate, ShippingRouteUpdate]
):
    """Represents shipping route crud."""

    # The catalogue's cached prices include the freight of the default import
    # route: a route written (its price per kg, the default flag, a service
    # level) moves them. Refreshed in the background, best effort — the
    # nightly run catches up.
    async def before_create(
        self, session: AsyncSession, *, data: Any, user: Any = None
    ) -> None:
        _check_freight_billing(getattr(data, "route_metadata", None))
        await _require_mode_into_customs(
            session,
            to_place_id=getattr(data, "to_place_id", None),
            service_level=getattr(data, "service_level", None),
            is_active=getattr(data, "is_active", True),
            is_to_customer=getattr(data, "is_to_customer", False),
        )
        if getattr(data, "service_level", None):
            _refuse_unread_import_tariff(data.model_dump())

    async def before_update(
        self,
        session: AsyncSession,
        *,
        data: Any,
        record: Any = None,
        id: uuid.UUID | None = None,
        user: Any = None,
    ) -> None:
        current = record or (await session.get(ShippingRoute, id) if id else None)
        sent = data.model_dump(exclude_unset=True) if data is not None else {}
        if "route_metadata" in sent:
            _check_freight_billing(sent["route_metadata"])
        await _require_mode_into_customs(
            session,
            to_place_id=sent.get("to_place_id", getattr(current, "to_place_id", None)),
            service_level=sent.get(
                "service_level", getattr(current, "service_level", None)
            ),
            is_active=sent.get("is_active", getattr(current, "is_active", True)),
            is_to_customer=sent.get(
                "is_to_customer", getattr(current, "is_to_customer", False)
            ),
        )
        level = sent.get("service_level", getattr(current, "service_level", None))
        if level:
            # A route saved with such a tariff before stays editable (switched
            # off, renamed, cleared); becoming an import route, it is checked
            # whole.
            becomes_import = not getattr(current, "service_level", None)
            _refuse_unread_import_tariff(
                {
                    name: sent.get(name, getattr(current, name, None))
                    for name in (
                        "weight_bands",
                        "free_shipping_threshold",
                        "route_metadata",
                    )
                    if becomes_import or name in sent
                }
            )

    async def create(self, session: AsyncSession, **kwargs: Any) -> ShippingRoute:
        record = await super().create(session, **kwargs)
        await _prices_follow_the_routes(session, "shipping_route:create")
        return record

    async def update(self, session: AsyncSession, **kwargs: Any) -> ShippingRoute:
        record = await super().update(session, **kwargs)
        await _prices_follow_the_routes(session, "shipping_route:update")
        return record

    async def delete(self, session: AsyncSession, **kwargs: Any) -> bool:
        done = await super().delete(session, **kwargs)
        await _prices_follow_the_routes(session, "shipping_route:delete")
        return done

    async def get_routes_between_places(
        self,
        session: AsyncSession,
        from_place_id: uuid.UUID,
        to_place_id: uuid.UUID,
        is_to_customer: bool | None = None,
        max_hops: int = 10,
    ) -> list[list[ShippingRoute]]:
        """
        Retrieve all possible paths between two places.
        Uses a search algorithm going back from the destination.

        Returns:
            list[list[ShippingRoute]]: List of paths, each path being a list of ordered routes
        """

        # Cache to avoid repeated queries
        all_routes_cache = {}

        async def get_routes_to_place(place_id: uuid.UUID) -> list[ShippingRoute]:
            """Cache of routes leading to a given place"""
            if place_id not in all_routes_cache:
                conditions = [
                    ShippingRoute.to_place_id == place_id,
                    col(ShippingRoute.is_active).is_(True),
                ]

                if is_to_customer is not None:
                    conditions.append(ShippingRoute.is_to_customer == is_to_customer)

                statement = (
                    select(ShippingRoute)
                    .where(and_(*conditions))
                    .order_by(col(ShippingRoute.priority).asc())
                )

                result = await session.exec(statement)
                all_routes_cache[place_id] = list(result.all())

            return all_routes_cache[place_id]

        async def find_paths_recursive(
            current_destination: uuid.UUID,
            target_origin: uuid.UUID,
            current_path: list[ShippingRoute],
            visited_places: set[uuid.UUID],
            depth: int = 0,
        ) -> list[list[ShippingRoute]]:
            """Execute find paths recursive."""
            # Limite de profondeur pour éviter les boucles infinies
            if depth >= max_hops:
                return []

            # Si on a atteint l'origine, on a trouvé un chemin complet
            if current_destination == target_origin:
                return [list(reversed(current_path))]  # Inverser car on remonte

            # Éviter les cycles
            if current_destination in visited_places:
                return []

            all_paths = []
            visited_places.add(current_destination)

            # Récupérer toutes les routes qui arrivent à la destination actuelle
            incoming_routes = await get_routes_to_place(current_destination)

            for route in incoming_routes:
                # Ajouter cette route au chemin actuel
                new_path = current_path + [route]
                new_visited = visited_places.copy()

                # Continuer la recherche depuis l'origine de cette route
                sub_paths = await find_paths_recursive(
                    current_destination=route.from_place_id,
                    target_origin=target_origin,
                    current_path=new_path,
                    visited_places=new_visited,
                    depth=depth + 1,
                )

                all_paths.extend(sub_paths)

            return all_paths

        # Commencer la recherche depuis la destination finale
        paths = await find_paths_recursive(
            current_destination=to_place_id,
            target_origin=from_place_id,
            current_path=[],
            visited_places=set(),
            depth=0,
        )

        # Trier les chemins par priorité (somme des priorités des routes)
        def calculate_path_priority(path: list[ShippingRoute]) -> tuple[int, float]:
            """Calculate path priority."""
            total_priority = sum(route.priority or 999 for route in path)
            return (len(path), total_priority)

        paths.sort(key=calculate_path_priority)

        return paths

    async def get_optimal_route_between_places(
        self,
        session: AsyncSession,
        from_place_id: uuid.UUID,
        to_place_id: uuid.UUID,
        is_to_customer: bool | None = None,
        prefer_direct: bool = True,
    ) -> list[ShippingRoute] | None:
        """Get optimal route between places."""
        paths = await self.get_routes_between_places(
            session, from_place_id, to_place_id, is_to_customer
        )

        if not paths:
            return None

        if prefer_direct:
            # Privilégier les routes directes (1 étape)
            direct_paths = [path for path in paths if len(path) == 1]
            if direct_paths:
                return direct_paths[0]

        # Sinon retourner le premier chemin (déjà trié par priorité)
        return paths[0]

    async def get_routing_statistics(
        self,
        session: AsyncSession,
        from_place_id: uuid.UUID,
        to_place_id: uuid.UUID,
        is_to_customer: bool | None = None,
    ) -> dict[str, Any]:
        """Get routing statistics."""
        paths = await self.get_routes_between_places(
            session, from_place_id, to_place_id, is_to_customer
        )

        if not paths:
            return {
                "total_paths": 0,
                "direct_paths": 0,
                "min_hops": 0,
                "max_hops": 0,
                "avg_hops": 0,
                "has_direct_route": False,
            }

        path_lengths = [len(path) for path in paths]
        direct_paths = len([p for p in paths if len(p) == 1])

        return {
            "total_paths": len(paths),
            "direct_paths": direct_paths,
            "min_hops": min(path_lengths),
            "max_hops": max(path_lengths),
            "avg_hops": sum(path_lengths) / len(path_lengths),
            "has_direct_route": direct_paths > 0,
            "path_details": [
                {
                    "hops": len(path),
                    "route_names": [
                        route.name or f"Route-{route.id}" for route in path
                    ],
                    "operators": [route.operator for route in path if route.operator],
                }
                for path in paths[:5]  # Limiter à 5 premiers chemins pour les détails
            ],
        }

    async def get_routes_from_place(
        self,
        session: AsyncSession,
        from_place_id: uuid.UUID,
        mode: str | None = None,
    ) -> list[ShippingRoute]:
        """Get routes from place."""

        conditions = [
            ShippingRoute.from_place_id == from_place_id,
            col(ShippingRoute.is_active).is_(True),
        ]

        if mode:
            conditions.append(ShippingRoute.mode == mode)

        statement = (
            select(ShippingRoute)
            .where(and_(*conditions))
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())

    async def get_routes_to_place(
        self,
        session: AsyncSession,
        to_place_id: uuid.UUID,
        mode: str | None = None,
    ) -> list[ShippingRoute]:
        """Get routes to place."""

        conditions = [
            ShippingRoute.to_place_id == to_place_id,
            col(ShippingRoute.is_active).is_(True),
        ]

        if mode:
            conditions.append(ShippingRoute.mode == mode)

        statement = (
            select(ShippingRoute)
            .where(and_(*conditions))
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())

    async def get_intermediary_routes(
        self,
        session: AsyncSession,
        allow_consolidation: bool | None = None,
    ) -> list[ShippingRoute]:
        """Get intermediary routes."""

        conditions = [
            col(ShippingRoute.is_to_customer).is_(False),
            col(ShippingRoute.is_active).is_(True),
        ]

        if allow_consolidation is not None:
            conditions.append(ShippingRoute.allow_consolidation == allow_consolidation)

        statement = (
            select(ShippingRoute)
            .where(and_(*conditions))
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())

    async def get_customer_routes(
        self,
        session: AsyncSession,
        from_place_id: uuid.UUID | None = None,
    ) -> list[ShippingRoute]:
        """Get customer routes."""

        conditions = [
            col(ShippingRoute.is_to_customer).is_(True),
            col(ShippingRoute.is_active).is_(True),
        ]

        if from_place_id:
            conditions.append(ShippingRoute.from_place_id == from_place_id)

        statement = (
            select(ShippingRoute)
            .where(and_(*conditions))
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())

    async def search_routes(
        self,
        session: AsyncSession,
        search_term: str,
        mode: str | None = None,
        is_to_customer: bool | None = None,
    ) -> list[ShippingRoute]:
        """Execute search routes."""

        from app.features.place.models import Place

        conditions = [col(ShippingRoute.is_active).is_(True)]

        if mode:
            conditions.append(ShippingRoute.mode == mode)

        if is_to_customer is not None:
            conditions.append(ShippingRoute.is_to_customer == is_to_customer)

        # Recherche dans différents champs
        search_conditions = [
            col(ShippingRoute.name).ilike(f"%{search_term}%"),
            col(ShippingRoute.operator).ilike(f"%{search_term}%"),
            col(ShippingRoute.operator_ref).ilike(f"%{search_term}%"),
            col(ShippingRoute.notes).ilike(f"%{search_term}%"),
        ]

        statement = (
            select(ShippingRoute)
            .join(Place, ShippingRoute.from_place_id == Place.id, isouter=True)
            .where(
                and_(
                    *conditions,
                    or_(
                        *search_conditions,
                        col(Place.name).ilike(f"%{search_term}%"),
                    ),
                )
            )
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())

    async def get_routes_by_partner(
        self,
        session: AsyncSession,
        partner_id: uuid.UUID,
        is_origin: bool = True,
    ) -> list[ShippingRoute]:
        """Get routes by partner."""

        if is_origin:
            condition = ShippingRoute.from_partner_id == partner_id
        else:
            condition = ShippingRoute.to_partner_id == partner_id

        statement = (
            select(ShippingRoute)
            .where(
                and_(
                    condition,
                    col(ShippingRoute.is_active).is_(True),
                )
            )
            .order_by(col(ShippingRoute.priority).asc())
        )

        result = await session.exec(statement)
        return list(result.all())


crud_shipping_route = ShippingRouteCrud(
    model=ShippingRoute,
    schema_create=ShippingRouteCreate,
    schema_update=ShippingRouteUpdate,
    default_filter=and_(
        col(ShippingRoute.is_active).is_(True),
    ),
    order_by=col(ShippingRoute.priority).asc(),
)
