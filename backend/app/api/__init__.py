from fastapi import APIRouter

from app.api.routes.address import router as address_router
from app.api.routes.admin_ai import router as admin_ai_router
from app.api.routes.admin_audit import router as admin_audit_router
from app.api.routes.admin_carts import router as admin_carts_router
from app.api.routes.admin_categories import router as admin_categories_router
from app.api.routes.admin_credit_notes import router as admin_credit_notes_router
from app.api.routes.admin_currency_rates import router as admin_currency_rates_router
from app.api.routes.admin_dashboard import router as admin_dashboard_router
from app.api.routes.admin_grouped_departures import (
    router as admin_grouped_departures_router,
)
from app.api.routes.admin_inventory import router as admin_inventory_router
from app.api.routes.admin_invoices import router as admin_invoices_router
from app.api.routes.admin_messaging import canned_router as canned_replies_router
from app.api.routes.admin_messaging import router as admin_messaging_router
from app.api.routes.admin_modules import router as admin_modules_router
from app.api.routes.admin_orders import router as admin_orders_router
from app.api.routes.admin_payment_eligibility import (
    router as admin_payment_eligibility_router,
)
from app.api.routes.admin_payment_methods import (
    router as admin_payment_methods_router,
)
from app.api.routes.admin_payment_providers import (
    router as admin_payment_providers_router,
)
from app.api.routes.admin_payments import router as admin_payments_router
from app.api.routes.admin_price_groups import router as admin_price_groups_router
from app.api.routes.admin_product import router as admin_product_router
from app.api.routes.admin_quote_requests import router as admin_quote_requests_router
from app.api.routes.admin_returns import router as admin_returns_router
from app.api.routes.admin_setup_checklist import router as admin_setup_checklist_router
from app.api.routes.admin_shipping import router as admin_shipping_router
from app.api.routes.admin_spec_definitions import (
    router as admin_spec_definitions_router,
)
from app.api.routes.admin_supplier_orders import (
    router as admin_supplier_orders_router,
)
from app.api.routes.admin_suppliers import router as admin_suppliers_router
from app.api.routes.admin_system_status import router as admin_system_status_router
from app.api.routes.admin_tax_rates import router as admin_tax_rates_router
from app.api.routes.admin_users import router as admin_users_router
from app.api.routes.admin_variant_options import (
    router as admin_variant_options_router,
)
from app.api.routes.blog import admin_router as admin_blog_router
from app.api.routes.blog import router as blog_router
from app.api.routes.brand import router as brand_router
from app.api.routes.brand_pages import admin_router as admin_brands_router
from app.api.routes.brand_pages import router as brand_pages_router
from app.api.routes.branding import router as branding_router
from app.api.routes.cart import router as cart_router
from app.api.routes.category import router as category_router
from app.api.routes.contact import router as contact_router
from app.api.routes.content_pages import router as content_pages_router
from app.api.routes.currency import router as currency_router
from app.api.routes.discount import router as discount_router
from app.api.routes.gift_cards import router as gift_cards_router
from app.api.routes.group import router as group_router
from app.api.routes.group_security import router as group_security_router
from app.api.routes.group_upgrade import router as group_upgrade_router
from app.api.routes.grouped_departures import router as grouped_departures_router
from app.api.routes.health import router as health_router
from app.api.routes.homepage import router as homepage_router
from app.api.routes.icecat import router as icecat_router
from app.api.routes.internal_storage import router as internal_storage_router
from app.api.routes.inventory import router as inventory_router
from app.api.routes.invoices_me import router as invoices_me_router
from app.api.routes.login import router as login_router
from app.api.routes.loyalty import router as loyalty_router
from app.api.routes.media import router as media_router
from app.api.routes.messaging import router as messaging_router
from app.api.routes.oauth import router as oauth_router
from app.api.routes.order import router as order_router
from app.api.routes.order_line import router as order_line_router
from app.api.routes.order_status import router as order_status_router
from app.api.routes.orders_me import router as orders_me_router
from app.api.routes.packs import admin_router as admin_packs_router
from app.api.routes.packs import router as packs_router
from app.api.routes.password_reset import router as password_reset_router
from app.api.routes.payment import router as payment_router
from app.api.routes.payment_method import (
    router as payment_method_router,
)
from app.api.routes.payments import router as payments_router
from app.api.routes.place import router as place_router
from app.api.routes.product import (
    router as product_router,
)
from app.api.routes.product_catalog import router as product_catalog_router
from app.api.routes.quote_direct import router as quote_direct_router
from app.api.routes.returns_me import router as returns_me_router
from app.api.routes.reviews import router as reviews_router
from app.api.routes.shipping import shipping_router
from app.api.routes.signup import router as signup_router
from app.api.routes.stock_alerts import router as stock_alerts_router
from app.api.routes.store_credit import router as store_credit_router
from app.api.routes.suppliers import router as suppliers_router
from app.api.routes.system_settings import router as system_settings_router
from app.api.routes.two_factor import router as two_factor_router
from app.api.routes.user_preferences import router as user_preferences_router
from app.api.routes.user_review import (
    router as user_review_router,
)
from app.api.routes.user_wishlist import router as user_wishlist_router
from app.api.routes.users_me import router as users_me_router
from app.api.routes.utils import router as utils_router
from app.api.routes.webhooks import router as webhooks_router

api_router = APIRouter()

api_router.include_router(login_router, tags=["login"])
api_router.include_router(two_factor_router)
api_router.include_router(password_reset_router)
api_router.include_router(oauth_router)
api_router.include_router(signup_router)
api_router.include_router(place_router)
api_router.include_router(payment_router)
api_router.include_router(payment_method_router)
api_router.include_router(payments_router)
api_router.include_router(admin_dashboard_router)
api_router.include_router(admin_setup_checklist_router)
api_router.include_router(admin_system_status_router)
api_router.include_router(admin_payments_router)
api_router.include_router(admin_payment_providers_router)
api_router.include_router(admin_payment_methods_router)
api_router.include_router(admin_quote_requests_router)
api_router.include_router(admin_returns_router)
api_router.include_router(admin_orders_router)
api_router.include_router(admin_grouped_departures_router)
api_router.include_router(admin_invoices_router)
api_router.include_router(admin_credit_notes_router)
api_router.include_router(admin_shipping_router)
api_router.include_router(admin_inventory_router)
api_router.include_router(admin_payment_eligibility_router)
api_router.include_router(admin_product_router)
api_router.include_router(admin_price_groups_router)
api_router.include_router(admin_currency_rates_router)
api_router.include_router(admin_tax_rates_router)
api_router.include_router(admin_users_router)
api_router.include_router(admin_carts_router)
api_router.include_router(admin_categories_router)
api_router.include_router(admin_supplier_orders_router)
api_router.include_router(admin_suppliers_router)
api_router.include_router(admin_modules_router)
api_router.include_router(admin_audit_router)
api_router.include_router(admin_ai_router)
api_router.include_router(admin_spec_definitions_router)
api_router.include_router(admin_variant_options_router)
api_router.include_router(internal_storage_router)
api_router.include_router(product_catalog_router)
api_router.include_router(product_router)
api_router.include_router(discount_router)
api_router.include_router(cart_router)
api_router.include_router(quote_direct_router)

# Product related routes
api_router.include_router(category_router)
api_router.include_router(brand_router)
api_router.include_router(brand_pages_router)
api_router.include_router(admin_brands_router)
api_router.include_router(packs_router)
api_router.include_router(admin_packs_router)
api_router.include_router(blog_router)
api_router.include_router(admin_blog_router)
api_router.include_router(admin_messaging_router)
api_router.include_router(canned_replies_router)
api_router.include_router(messaging_router)
api_router.include_router(contact_router)
# User groups and security management
api_router.include_router(group_router)
api_router.include_router(group_security_router)

# Order management routes
api_router.include_router(order_status_router)
api_router.include_router(order_router)
api_router.include_router(orders_me_router)
api_router.include_router(returns_me_router)
api_router.include_router(invoices_me_router)
api_router.include_router(order_line_router)

api_router.include_router(address_router)
api_router.include_router(user_review_router)
api_router.include_router(reviews_router)
api_router.include_router(user_wishlist_router)
api_router.include_router(user_preferences_router)
api_router.include_router(users_me_router)
api_router.include_router(group_upgrade_router)
api_router.include_router(system_settings_router)
api_router.include_router(currency_router)
api_router.include_router(content_pages_router)
api_router.include_router(media_router)
api_router.include_router(homepage_router)
api_router.include_router(branding_router)
api_router.include_router(grouped_departures_router)
api_router.include_router(store_credit_router)
api_router.include_router(gift_cards_router)
api_router.include_router(loyalty_router)
api_router.include_router(stock_alerts_router)
api_router.include_router(utils_router, prefix="/utils")
api_router.include_router(webhooks_router)
api_router.include_router(health_router)

# Shipping routes
api_router.include_router(shipping_router)

# Supplier (distributor) integration routes
api_router.include_router(suppliers_router)

# Icecat product enrichment routes
api_router.include_router(icecat_router, prefix="/icecat", tags=["icecat"])

# Analytics routes
# Inventory routes
api_router.include_router(inventory_router)
