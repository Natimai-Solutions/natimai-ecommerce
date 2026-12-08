/**
 * Languages of the storefront (R7 / L1) and how the visitor's is chosen:
 * the address (`?lang=en`, the indexable URL of a page in another language)
 * → explicit choice (cookie, set by the language switcher or the account
 * preference) → browser languages (`Accept-Language`, read server-side too so
 * the first render is already in the right language) → the shop's default.
 *
 * `?lang=` only decides the page it is on: it is not written to the cookie
 * (a link followed from a search engine or shared by someone else must not
 * change the visitor's saved choice — only the switcher does).
 */

export const SUPPORTED_LOCALES = ['fr', 'en'] as const;
export type AppLocale = (typeof SUPPORTED_LOCALES)[number];
export const DEFAULT_LOCALE: AppLocale = 'fr';
export const LOCALE_COOKIE = 'locale';
/** Query parameter that names a page's language (`/catalogue?lang=en`). */
export const LOCALE_QUERY = 'lang';
export const LOCALE_COOKIE_OPTIONS = {
  path: '/',
  expires: 365,
  sameSite: 'Lax' as const,
};

export const LOCALE_LABELS: Record<AppLocale, string> = {
  fr: 'Français',
  en: 'English',
};

/** `en-GB`, `EN`, ` fr ` → a supported locale, or null. */
export function normalizeLocale(value: string | null | undefined): AppLocale | null {
  const base = (value ?? '').trim().toLowerCase().split(/[-_]/)[0] ?? '';
  return (SUPPORTED_LOCALES as readonly string[]).includes(base) ? (base as AppLocale) : null;
}

/** First supported language of an `Accept-Language` header (by q-value). */
export function fromAcceptLanguage(header: string | null | undefined): AppLocale | null {
  if (!header) return null;
  const ranked = header
    .split(',')
    .map((part, index) => {
      const [tag, ...params] = part.trim().split(';');
      const q = params.map((p) => p.trim()).find((p) => p.startsWith('q='));
      return { tag: tag ?? '', q: q ? Number(q.slice(2)) : 1, index };
    })
    .filter((entry) => entry.tag && Number.isFinite(entry.q) && entry.q > 0)
    .sort((a, b) => b.q - a.q || a.index - b.index);
  for (const entry of ranked) {
    const locale = normalizeLocale(entry.tag);
    if (locale) return locale;
  }
  return null;
}

/** The language a `?lang=` value names (`en`, `EN`), or null; a repeated
 *  parameter counts by its first value. */
export function localeFromQuery(value: unknown): AppLocale | null {
  const first: unknown = Array.isArray(value) ? value[0] : value;
  return typeof first === 'string' ? normalizeLocale(first) : null;
}

/** The `lang` parameter of a URL's query string (`?cat=x&lang=en`). */
export function localeFromSearch(search: string | null | undefined): AppLocale | null {
  if (!search) return null;
  const query = search.includes('?') ? search.slice(search.indexOf('?') + 1) : search;
  return localeFromQuery(new URLSearchParams(query.split('#')[0]).get(LOCALE_QUERY));
}

export function resolveLocale(options: {
  /** The page's `?lang=` parameter: wins over everything else. */
  param?: string | null | undefined;
  cookie?: string | null | undefined;
  acceptLanguage?: string | null | undefined;
  fallback?: string | null | undefined;
}): AppLocale {
  return (
    normalizeLocale(options.param) ??
    normalizeLocale(options.cookie) ??
    fromAcceptLanguage(options.acceptLanguage) ??
    normalizeLocale(options.fallback) ??
    DEFAULT_LOCALE
  );
}

/**
 * The address of a page in a language: the plain address in French (the
 * default language, also `x-default`), `?lang=en` added for English — the
 * page's other parameters (`?cat=…`) kept, a `lang` already there replaced.
 */
export function localizedPath(path: string, locale: string): string {
  const hashAt = path.indexOf('#');
  const withoutHash = hashAt >= 0 ? path.slice(0, hashAt) : path;
  const queryAt = withoutHash.indexOf('?');
  const pathname = queryAt >= 0 ? withoutHash.slice(0, queryAt) : withoutHash;
  const params = new URLSearchParams(queryAt >= 0 ? withoutHash.slice(queryAt + 1) : '');
  params.delete(LOCALE_QUERY);
  const code = normalizeLocale(locale) ?? DEFAULT_LOCALE;
  if (code !== DEFAULT_LOCALE) params.append(LOCALE_QUERY, code);
  const query = params.toString();
  return `${pathname}${query ? `?${query}` : ''}`;
}
