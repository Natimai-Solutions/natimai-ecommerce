### Added

- Settings « Boutique physique et référencement local » (Admin → Paramètres):
  street, postal code, town, island or region, coordinates, opening hours
  (one line per group of days, validated), areas served, in-store pickup,
  schema.org store type and Google Business Profile URL; all empty by
  default. `GET /system/config` exposes them, with the legal contact phone,
  as `shop_identity` (unset parts null or empty).
- Storefront: the homepage's JSON-LD describes the shop as a `Store` (or the
  chosen subtype) with its address, position, phone, opening hours, area
  served and `sameAs` (social pages and Google Business Profile) once a
  street or town is set, an `Organization` before; product offers name it as
  their `seller`.
- Storefront: every page carries `og:site_name`, `og:locale` (language and
  shop country) and `og:locale:alternate`.
- Storefront footer: the shop's address and a local line (delivery areas,
  pickup town, phone), each part shown only when set.

### Changed

- Fallback titles and descriptions name the place the shop serves (the
  island or region typed in the back-office, else the shop's country in the
  page's language) instead of a place written in the texts: home, category,
  brand, brand index, configuration and product pages; without a place they
  read without one. The home title becomes « {shop} – Computer equipment … »
  and a product without a description gets a description naming it.
- Product JSON-LD: the manufacturer part number is the `mpn` (no longer the
  `sku`: the shop keeps no reference of its own) and the barcode a `gtin`
  only when it is a valid GTIN-8/12/13/14 (no longer always `gtin13`).
