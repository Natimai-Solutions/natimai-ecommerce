export { formatXpf, formatPrice, formatMoney, parseDecimal } from "./currency";
export {
  dayBounds,
  formatDate,
  formatDateTime,
  formatLongDate,
  formatRelative,
  fromShopDateTimeInput,
  todayLocal,
  toShopDateTimeInput,
} from "./date";
export { formatNumber, formatPercent } from "./number";
export {
  configureFormatting,
  decimalsOf,
  defaultFormatContext,
  formatContext,
  intlLocale,
  setCurrencyDecimals,
  setFormatContextResolver,
} from "./format";
export type { FormatContext } from "./format";
export { fr as i18nFr } from "./i18n/fr";
export type { TranslationKeys } from "./i18n/fr";
export { ISO_COUNTRY_CODES, countryLabel, countryOptions } from "./countries";
export { orderRef } from "./orderRef";
export {
  DEPARTURE_STATUSES,
  departureStatusLabel,
  nextDepartureStatus,
  departureDaysLeft,
  departureCutoffLabel,
  departureDeliveryLabel,
} from "./departure";
export type { DepartureLike, DepartureStatus } from "./departure";
export type { CountryOption } from "./countries";
export {
  API_ERROR_CODES,
  apiErrorCode,
  apiErrorMessageIn,
  apiErrorStatus,
  apiErrorText,
  fillPlaceholders,
  parseApiError,
} from "./apiErrors";
export type { ApiErrorFallbacks, ParsedApiError } from "./apiErrors";
