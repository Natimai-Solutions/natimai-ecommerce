from app.api.routes import order_line as order_line_routes
from app.tests.utils.routes import find_route, guard_names


def test_get_product_order_lines_is_superuser_only() -> None:
    route = find_route(
        order_line_routes.router, "/order-line/product/{product_id}", "GET"
    )
    assert "get_current_active_superuser" in guard_names(route)
