### Added

- Logistics routes: an import route's form says how its freight is billed
  (the price of an imported article is the only computation that counts the
  volume), by weight or volume (the greater) or by actual weight only. By
  volume, the kg counted per m³ can be set (empty = 167 by air, 1 000
  otherwise), and the tariff can be entered per m³: it gives the price per
  kg (÷ kg per m³). A worked example shows what a 5 kg, 0.06 m³ parcel is
  billed (the spread fixed fee included), and says when the price per kg,
  kept to the cent, changes the tariff typed per m³. Stored in
  `route_metadata` (`billing_basis`, `dim_factor_kg_per_m3`), which the
  freight already read; an unknown basis or a factor that is not a positive
  number is refused at save time (not read, so not checked, by actual
  weight) (`shipping_route.billing_basis_invalid`,
  `shipping_route.dim_factor_invalid`).
