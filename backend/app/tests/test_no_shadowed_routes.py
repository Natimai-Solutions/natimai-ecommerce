"""Guard against route-ordering bugs.

FastAPI path params compile to Starlette `str` convertors, so a parametrized
route declared before a literal sibling greedily captures it
(e.g. ``/me/{payment_id}`` swallows ``/me/methods`` → 422 on the UUID parse).

For each route+method we build a concrete example path and find the first route
that matches it in matching order (the application's routes flattened: the
routers it includes are tried in the order they were included, their routes
in the order they were declared); if that route isn't the one we started
from, it is shadowed and the test fails.
"""

from starlette.routing import compile_path

from app.tests.utils.routes import api_routes, example_path, methods, route_path


def test_the_routes_are_all_read() -> None:
    """``app.routes`` no longer lists the API routes (FastAPI 0.162): a
    check reading it alone would pass without looking at any route."""
    assert len(api_routes()) > 600


def test_no_shadowed_routes() -> None:
    routes = [(route, compile_path(route_path(route))[0]) for route in api_routes()]
    shadowed: list[str] = []
    for b, _ in routes:
        path = example_path(route_path(b))
        for method in methods(b):
            for a, regex in routes:
                if regex.match(path) and method in (a.methods or set()):
                    if a.original_route is not b.original_route:
                        shadowed.append(f"{method} {b.path}  <-  {a.path}")
                    break
    assert not shadowed, (
        "Route(s) shadowed by an earlier parametrized route:\n" + "\n".join(shadowed)
    )
