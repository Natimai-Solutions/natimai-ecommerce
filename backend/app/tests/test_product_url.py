"""The product page's slug matches the storefront's ``slugifyProductName``."""

from app.features.product.services.product_url import product_slug


def test_product_slug_matches_storefront_rule() -> None:
    assert product_slug('Écran 27" Dell — UltraSharp') == "ecran-27-dell-ultrasharp"
    assert product_slug("  --Clé USB 3.0--  ") == "cle-usb-3-0"
    assert product_slug("") == ""
    assert product_slug(None) == ""
    assert len(product_slug("a" * 200)) == 90
