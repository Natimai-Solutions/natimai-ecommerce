"""The application's routes, for the tests that read them.

Since FastAPI 0.162 ``app.routes`` no longer lists the API routes: it holds
the documentation routes and one ``_IncludedRouter`` per ``include_router``.
:func:`api_routes` flattens them (``fastapi.routing.iter_route_contexts``),
each with its full path, its methods and its dependency tree.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Protocol, get_args, get_origin

from fastapi import APIRouter
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo
from starlette.routing import compile_path

import app.api.routes as routes_package
from app.api.base_router import BaseRouter
from app.main import app

#: The HTTP methods every route answers implicitly.
IMPLICIT_METHODS = frozenset({"HEAD", "OPTIONS"})


class HasDependant(Protocol):
    @property
    def dependant(self) -> Dependant:
        """The route's resolved dependencies (FastAPI's ``APIRoute``)."""


def api_routes() -> list[RouteContext]:
    """Every API route of the application, in matching order (the order
    the application tries them in): one context per route, with its full
    ``path``, ``methods``, ``endpoint``, ``dependant`` and
    ``original_route`` (the ``APIRoute`` its router holds)."""
    return [
        context
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute)
    ]


def route_path(route: RouteContext) -> str:
    """The full path of ``route`` (an API route always has one)."""
    assert route.path is not None
    return route.path


def methods(route: RouteContext | APIRoute) -> list[str]:
    """The explicit methods of ``route`` (without HEAD and OPTIONS)."""
    return sorted(set(route.methods or ()) - IMPLICIT_METHODS)


def _dependency_names(dependant: Dependant) -> set[str]:
    names: set[str] = set()
    stack = list(dependant.dependencies)
    while stack:
        dependency = stack.pop()
        if dependency.call is not None:
            names.add(getattr(dependency.call, "__name__", ""))
        stack.extend(dependency.dependencies)
    return names


def guard_names(route: HasDependant) -> set[str]:
    """The names of every dependency ``route`` solves, its router's
    included (``get_current_active_superuser``, ``module_required_blog``…)."""
    return _dependency_names(route.dependant)


def query_params(route: HasDependant) -> dict[str, Any]:
    """The query parameters of ``route`` and of its dependencies, by name:
    their ``ModelField``."""
    found: dict[str, Any] = {}
    stack = [route.dependant]
    while stack:
        dependant = stack.pop()
        found.update({param.name: param for param in dependant.query_params})
        stack.extend(dependant.dependencies)
    return found


def example_path(path: str, **values: str) -> str:
    """``path`` with a value in each parameter: ``values`` by name, else a
    value its convertor accepts (a fresh uuid for a string)."""
    _, _, convertors = compile_path(path)
    result = path
    for name, convertor in convertors.items():
        kind = type(convertor).__name__.lower()
        if name in values:
            value = values[name]
        elif "int" in kind:
            value = "1"
        elif "float" in kind:
            value = "1.0"
        elif "path" in kind:
            value = "x/y"
        else:
            value = str(uuid.uuid4())
        result = re.sub(r"\{" + name + r"(:[a-z]+)?\}", value, result)
    return result


#: Values tried first for a required field of these names (a validator
#: accepts only a few: an address type, a two-letter country).
SAMPLE_VALUES: dict[str, Any] = {"type": "shipping", "country": "PF"}


def _sample_value(name: str, field: FieldInfo) -> Any:
    annotation: Any = field.annotation
    if get_origin(annotation) is list:
        (item,) = get_args(annotation)
        if isinstance(item, type) and issubclass(item, BaseModel):
            return [sample_model(item)]
    if field.metadata:
        annotation = Annotated[annotation, *field.metadata]
    adapter: TypeAdapter[Any] = TypeAdapter(annotation)
    candidates = [
        *([SAMPLE_VALUES[name]] if name in SAMPLE_VALUES else []),
        str(uuid.uuid4()),
        "x",
        1,
        True,
        [],
        datetime.now(UTC).isoformat(),
        date.today().isoformat(),
        *adapter.json_schema().get("enum", [])[:1],
    ]
    for candidate in candidates:
        try:
            adapter.validate_python(candidate)
        except ValidationError:
            continue
        return candidate
    raise AssertionError(f"no sample value for the field {name!r}")


def sample_model(model: type[BaseModel]) -> dict[str, Any]:
    """A value for each required field of ``model``, which it accepts."""
    values = {
        name: _sample_value(name, field)
        for name, field in model.model_fields.items()
        if field.is_required()
    }
    model.model_validate(values)
    return values


def sample_body(route: HasDependant) -> dict[str, Any] | None:
    """A JSON body ``route`` accepts (None when it takes no JSON body)."""
    params = route.dependant.body_params
    if len(params) != 1:
        return None
    model = params[0].field_info.annotation
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        return None
    return sample_model(model)


def base_routers() -> list[BaseRouter[Any, Any, Any, Any, Any, Any]]:
    """Every :class:`BaseRouter` of ``app.api.routes`` (the routers whose
    CRUD routes are generated)."""
    found: dict[int, BaseRouter[Any, Any, Any, Any, Any, Any]] = {}
    for info in pkgutil.walk_packages(
        routes_package.__path__, routes_package.__name__ + "."
    ):
        module = importlib.import_module(info.name)
        for value in vars(module).values():
            if isinstance(value, BaseRouter):
                found[id(value)] = value
    return list(found.values())


def find_route(router: APIRouter, path: str, method: str) -> APIRoute:
    """The route of ``router`` at ``path`` (with the router's prefix, without
    the application's) answering ``method``."""
    for route in router.routes:
        if (
            isinstance(route, APIRoute)
            and route.path == path
            and method in (route.methods or set())
        ):
            return route
    raise AssertionError(f"{method} {path} not found")


__all__ = [
    "IMPLICIT_METHODS",
    "api_routes",
    "base_routers",
    "example_path",
    "find_route",
    "guard_names",
    "methods",
    "query_params",
    "route_path",
    "sample_body",
    "sample_model",
]
