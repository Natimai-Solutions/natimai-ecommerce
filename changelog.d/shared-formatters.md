### Changed

- Back office: dates are shown in the shop's time zone, no longer the
  browser's, like the rest of the interface, as « DD/MM/YYYY HH:mm » (no
  seconds): abandoned carts, reviews, returns, users, settings, audit log, AI
  drafts and batches, order detail, quote requests, product history. The
  dashboard's date of the day is the shop's day too.
- Back office: amounts follow the shared conventions (« 12 500 F »,
  « 96,20 € »): invoices, credit notes and abandoned carts no longer show
  « 12 500 XPF » / « 96,20 EUR », variants no longer « 1 234,5 XPF »,
  promotions and coupons no longer the bare number with the currency code. A
  missing or unreadable amount shows « — ».
- Back office: percentages follow the interface language (« 40 % » in
  French, « 40% » in English): margins, VAT rates, promotions, coupons, the
  dashboard's conversion rate, a departure's margin rate, the product form's
  VAT rates and inherited margin.
- Storefront: the home page preview banner gives its date in the shop's time
  zone (it was fixed to Tahiti), as « DD/MM/YYYY HH:mm ».
- Frontends (internal): one set of formatters in `@app/utils`. The
  formatting context holds the shop's reference currency
  (`configureFormatting({ currency })`, set by both apps from
  `/system/config`); `formatMoney` takes a missing amount (« — ») and a
  missing currency (the reference one, no longer XPF); new `formatNumber`,
  `formatPercent` (a percent value: 40 → « 40 % »), `formatLongDate`
  (« 1 décembre 2026 », formerly the blog's own helper) and an `empty`
  option of `formatDate` / `formatDateTime` (« ∞ » for an open end). The
  back office no longer formats dates, amounts or percentages by itself.
- Frontends (internal): the lint refuses, in scripts and templates,
  `toLocaleDateString`, `toLocaleTimeString`, `new Date(…).toLocaleString`
  and a `toLocaleString` without a locale, and points to the `@app/utils`
  formatters.

### Fixed

- Back office: the product form's VAT rates and a departure's margin rate
  showed the raw decimal (« 16.00% », « 40.00 % du CA »).
- Storefront: the star rating's label followed the browser's language, not
  the interface's.
