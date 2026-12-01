import type { Composer } from 'vue-i18n';
import type { FormatContext } from '@app/utils';

/**
 * What belongs to one server render (audit 2026-11, F1).
 *
 * The storefront kept the API language, the formatting context and the i18n
 * composer in module variables. Under SSR one Node process renders many
 * requests at once, interleaved at every `await`: a French render could send
 * the English `Accept-Language`, format dates in another zone, or translate
 * with another request's composer — and the client then hydrated a mismatch.
 *
 * `src-ssr/middlewares/render.ts` runs each render inside an
 * `AsyncLocalStorage`, published on `globalThis` under {@link REQUEST_SCOPE_KEY}
 * (the SSR middleware and the app are separate bundles: a shared module
 * instance is not guaranteed). The code below reads the current request's
 * scope; in the browser there is none and the module values apply.
 */
export interface RequestScope {
  locale?: string;
  format?: FormatContext;
  composer?: Composer;
  /**
   * The HTTP status of the response, when not 200: set during the render
   * (see {@link markNotFound}) and sent by `sendRenderedPage`.
   */
  status?: number;
}

export const REQUEST_SCOPE_KEY = Symbol.for('natimai.storefront.requestScope');

interface ScopeStorage {
  getStore(): RequestScope | undefined;
}

export function currentRequestScope(): RequestScope | undefined {
  const storage = (globalThis as Record<symbol, ScopeStorage | undefined>)[REQUEST_SCOPE_KEY];
  return storage?.getStore();
}

/** The request's formatting context, created with the defaults on first use. */
export function requestFormatContext(): FormatContext | undefined {
  const scope = currentRequestScope();
  if (!scope) return undefined;
  scope.format ??= { locale: 'fr', timeZone: 'Pacific/Tahiti' };
  return scope.format;
}

/**
 * The server render of this request answers `status` instead of 200.
 * Outside a server render (the browser, client navigation) it does nothing:
 * the page shows the same content either way, only the HTTP answer differs.
 */
export function setResponseStatus(status: number): void {
  const scope = currentRequestScope();
  if (scope) scope.status = status;
}

/**
 * The page asked for does not exist: the server render answers HTTP 404
 * (with the page's own « not found » content), not a « soft 404 » that
 * search engines index (work plan §7).
 */
export function markNotFound(): void {
  setResponseStatus(404);
}

/**
 * For a page's `preFetch`, after its store loaded the entity: the stores
 * (product, brand, configuration — and the blog's articles) set their
 * `error` to `'not_found'` when the API answered 404.
 */
export function markNotFoundIf(error: string | null | undefined): void {
  if (error === 'not_found') markNotFound();
}
