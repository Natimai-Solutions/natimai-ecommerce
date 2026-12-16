/**
 * Text of an API error in the interface language.
 *
 * The API is language-agnostic (decision of 18/11/2026): an error is
 * `{ code, message, details }`, `message` being an English fallback. The
 * interfaces translate the `code` from this catalogue — the same file for the
 * storefront and the admin — with the `details` filling the `{placeholders}`.
 * A code missing here falls back on the server's message (see
 * `backend/app/tests/test_api_error_catalog.py`, which keeps the catalogue
 * complete).
 */
import en from "./en.json";
import fr from "./fr.json";

const FALLBACK: Record<string, string> = fr;
const CATALOGUES: Record<string, Record<string, string>> = { en, fr };
const PLACEHOLDER = /\{([a-z_][a-z0-9_]*)\}/g;

/** `{name}` replaced by `details.name` when it is there. */
export function fillPlaceholders(
  text: string,
  details: Record<string, unknown> = {},
): string {
  return text.replace(PLACEHOLDER, (whole, name: string) => {
    const value = details[name];
    return value === undefined || value === null ? whole : String(value);
  });
}

/**
 * The catalogue's text for `code` in `locale` (`fr`, `en`, `fr-FR`…), or
 * null when the code is not catalogued — or a placeholder has no value (the
 * server's fallback is then better than a text with a hole).
 */
export function apiErrorText(
  code: string | null | undefined,
  details: Record<string, unknown> | null | undefined,
  locale: string | null | undefined,
): string | null {
  if (!code) return null;
  const lang = (locale ?? "fr").slice(0, 2).toLowerCase();
  const catalogue = CATALOGUES[lang] ?? FALLBACK;
  // A refusal says why in `details.reason` (`checkout.discount.refused` +
  // `expired`): its own text when the catalogue has one.
  const reason = details?.reason;
  const text =
    (typeof reason === "string" ? catalogue[`${code}.${reason}`] : undefined) ??
    catalogue[code];
  if (!text) return null;
  const filled = fillPlaceholders(text, details ?? {});
  return PLACEHOLDER.test(filled) ? null : filled;
}

/** Every catalogued code (tests). */
export const API_ERROR_CODES: readonly string[] = Object.keys(en);

/** What an API error carries, read from an axios-like error (`err.response`). */
export interface ParsedApiError {
  /** HTTP status of the response, null when it has none. */
  status: number | null;
  /** Stable code of an `AppError` (`cart.empty`…), null for other shapes. */
  code: string | null;
  /** The `AppError`'s `details` (placeholders, `reason`…), null if none. */
  details: Record<string, unknown> | null;
  /**
   * The server's own text: the `AppError`'s `message`, else FastAPI's
   * `detail`, else a bare `message` (the first non-blank string). English:
   * only a fallback for a code the catalogue does not know.
   */
  message: string | null;
}

/** Status fallbacks of `apiErrorMessageIn`, for a response without a text. */
export interface ApiErrorFallbacks {
  /** Text for a 404. */
  notFound?: string;
  /** Text for a 403. */
  forbidden?: string;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/**
 * The parts of an API error (`{ error: { code, message, details } }` of an
 * `AppError`, `{ detail }` of FastAPI), or null when `err` carries no HTTP
 * response (network failure, programming error). Duck-typed on
 * `err.response`: no dependency on axios.
 */
export function parseApiError(err: unknown): ParsedApiError | null {
  const response = asRecord(asRecord(err)?.response);
  if (!response) return null;
  const status = typeof response.status === "number" ? response.status : null;
  const data = asRecord(response.data);
  const error = asRecord(data?.error);
  return {
    status,
    code: typeof error?.code === "string" ? error.code : null,
    details: asRecord(error?.details),
    message: text(error?.message) ?? text(data?.detail) ?? text(data?.message),
  };
}

/** The stable `code` of an API error (`ai.draft.conflict`…), if any. */
export function apiErrorCode(err: unknown): string | null {
  return parseApiError(err)?.code ?? null;
}

/** The HTTP status of an API error, null without a response. */
export function apiErrorStatus(err: unknown): number | null {
  return parseApiError(err)?.status ?? null;
}

/**
 * Readable text of an API error in `locale`: the catalogue's text of its
 * code, else the server's text, else the fallback of its status (404, 403).
 * Null when there is nothing to say: the caller shows its own message.
 */
export function apiErrorMessageIn(
  err: unknown,
  locale: string | null | undefined,
  fallbacks: ApiErrorFallbacks = {},
): string | null {
  const parsed = parseApiError(err);
  if (!parsed) return null;
  const translated = apiErrorText(parsed.code, parsed.details, locale);
  if (translated) return translated;
  if (parsed.message) return parsed.message;
  if (parsed.status === 404 && fallbacks.notFound) return fallbacks.notFound;
  if (parsed.status === 403 && fallbacks.forbidden) return fallbacks.forbidden;
  return null;
}
