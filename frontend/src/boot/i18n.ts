import { defineBoot } from '#q-app';
import { Cookies, Lang } from 'quasar';
import langEn from 'quasar/lang/en-GB.js';
import langFr from 'quasar/lang/fr.js';
import { createI18n } from 'vue-i18n';
import { configureFormatting, setFormatContextResolver } from '@app/utils';

import { apiLocale } from '@/boot/api';
import messages, { type MessageSchema } from '@/i18n';
import { setGlobalI18n } from '@/i18n/global';
import {
  LOCALE_COOKIE,
  LOCALE_QUERY,
  carriedLocale,
  localeFromSearch,
  resolveLocale,
  type AppLocale,
} from '@/i18n/locale';
import { currentRequestScope, requestFormatContext } from '@/ssr/requestScope';

// Server render: dates and amounts follow the request being rendered (F1).
setFormatContextResolver(requestFormatContext);

/* eslint-disable @typescript-eslint/no-empty-object-type */
declare module 'vue-i18n' {
  // French is the master schema: a key missing in English fails the typecheck.
  export interface DefineLocaleMessage extends MessageSchema {}
  export interface DefineDateTimeFormat {}
  export interface DefineNumberFormat {}
}
/* eslint-enable @typescript-eslint/no-empty-object-type */

// Quasar ships the packs with a looser `formatNumber` signature than `Lang.set`
// expects under `exactOptionalPropertyTypes`.
export const QUASAR_LANGS = { fr: langFr, en: langEn } as unknown as Record<
  AppLocale,
  Parameters<typeof Lang.set>[0]
>;

/**
 * Language of the storefront (R7 / L1), chosen before the first render —
 * server-side too, from the page's `?lang=`, the cookie then
 * `Accept-Language` — so the HTML sent is already in the visitor's language
 * (no flash, indexable). The browser reads the same address at hydration, so
 * both sides pick the same language.
 */
export default defineBoot(({ app, router, ssrContext }) => {
  const server = import.meta.env.QUASAR_SERVER && ssrContext;
  const cookies = server ? Cookies.parseSSR(ssrContext) : Cookies;
  const acceptLanguage = server
    ? ssrContext.req.headers['accept-language']
    : typeof navigator !== 'undefined'
      ? navigator.languages?.join(',') || navigator.language
      : undefined;
  const search = server
    ? ssrContext.req.url
    : typeof window !== 'undefined'
      ? window.location.search
      : undefined;
  const locale: AppLocale = resolveLocale({
    param: localeFromSearch(search),
    cookie: cookies.get(LOCALE_COOKIE),
    acceptLanguage,
  });

  const i18n = createI18n<[MessageSchema], AppLocale, false>({
    locale,
    fallbackLocale: 'fr',
    legacy: false,
    messages,
    missingWarn: import.meta.env.DEV,
    fallbackWarn: false,
  });
  app.use(i18n);
  setGlobalI18n(i18n.global as unknown as Parameters<typeof setGlobalI18n>[0]);
  const scope = server ? currentRequestScope() : undefined;
  if (scope) {
    scope.locale = locale;
    scope.composer = i18n.global as unknown as NonNullable<typeof scope.composer>;
  }

  // A link followed from a `?lang=en` page keeps `?lang=en` (`carriedLocale`).
  router.beforeEach((to, from) => {
    const carried = carriedLocale(from.query[LOCALE_QUERY], to.query, i18n.global.locale.value);
    if (!carried) return true;
    return { path: to.path, query: { ...to.query, [LOCALE_QUERY]: carried }, hash: to.hash };
  });

  Lang.set(QUASAR_LANGS[locale], server ? ssrContext : undefined);
  configureFormatting({ locale });
  apiLocale.value = locale;
});
