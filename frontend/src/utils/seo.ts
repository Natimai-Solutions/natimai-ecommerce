/**
 * SEO helpers shared by the pages (R8 / U6): the public site URL, absolute
 * URLs for canonical links and JSON-LD, the `robots` tag of private pages,
 * the address of a page in each language and its `hreflang` links.
 */
import {
  DEFAULT_LOCALE,
  localizedPath,
  normalizeLocale,
  offeredLocales,
  type AppLocale,
} from '@/i18n/locale';

export { localizedPath, offeredLocales };

/** Public storefront origin, from the build (`VITE_PUBLIC_SITE_URL`); '' when unset. */
export function publicSiteUrl(): string {
  return import.meta.env.VITE_PUBLIC_SITE_URL?.replace(/\/$/, '') ?? '';
}

/** `https://shop.example.com/catalogue`, or null when the site URL is unknown. */
export function absoluteUrl(path: string): string | null {
  const base = publicSiteUrl();
  return base ? `${base}${path.startsWith('/') ? path : `/${path}`}` : null;
}

export interface LocaleLinks {
  /** The canonical URL of the page in the language it is shown in. */
  canonical: string;
  /** `<link rel="canonical">` and one `<link rel="alternate" hreflang>` per
   *  language plus `x-default`, keyed for `useMeta`. */
  link: Record<string, { rel: string; href: string; hreflang?: string }>;
}

/**
 * Canonical and `hreflang` links of an indexable page (`path`: its canonical
 * path, query included, without `lang`) whose address names `locale`
 * ({@link pageLocale}: the plain address is French, `?lang=en` English); null
 * when the public site URL is unknown. A language the shop does not offer
 * gets the default language's address as its canonical. The `hreflang` links
 * name the languages the shop offers (`available`), none when it offers only
 * one.
 */
export function localeLinks(
  path: string,
  locale: string,
  available?: readonly string[] | null,
): LocaleLinks | null {
  const base = publicSiteUrl();
  if (!base) return null;
  const url = (code: string) =>
    `${base}${localizedPath(path.startsWith('/') ? path : `/${path}`, code)}`;
  const offered = offeredLocales(available);
  const named = normalizeLocale(locale);
  const shown: AppLocale = named && offered.includes(named) ? named : DEFAULT_LOCALE;
  const canonical = url(shown);
  const link: LocaleLinks['link'] = { canonical: { rel: 'canonical', href: canonical } };
  if (offered.length < 2) return { canonical, link };
  for (const code of offered) {
    link[`hreflang_${code}`] = { rel: 'alternate', hreflang: code, href: url(code) };
  }
  link['hreflang_default'] = {
    rel: 'alternate',
    hreflang: 'x-default',
    href: url(DEFAULT_LOCALE),
  };
  return { canonical, link };
}

/** The absolute URL of a page in a language (`?lang=en` added for English),
 *  for JSON-LD; null when the public site URL is unknown. */
export function localizedUrl(path: string, locale: string = DEFAULT_LOCALE): string | null {
  return absoluteUrl(localizedPath(path.startsWith('/') ? path : `/${path}`, locale));
}

/** `<meta name="robots">` of a page search engines must not index. */
export const NOINDEX = { robots: { name: 'robots', content: 'noindex, nofollow' } };

/**
 * A `<script type="application/ld+json">` for Quasar's `useMeta` (`script`
 * entry). `</script>` sequences in the data are escaped so a product
 * description cannot close the tag.
 */
export function jsonLd(data: Record<string, unknown>): Record<string, string> {
  return {
    type: 'application/ld+json',
    innerHTML: JSON.stringify(data).replace(/</g, '\\u003c'),
  };
}

/** One BreadcrumbList item list for JSON-LD: the paths made absolute, in the
 *  page's language (`locale`, the one its address names). */
export function breadcrumbList(
  items: { name: string; path: string }[],
  locale: string = DEFAULT_LOCALE,
): Record<string, unknown> | null {
  if (!publicSiteUrl() || items.length === 0) return null;
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: items.map((item, index) => ({
      '@type': 'ListItem',
      position: index + 1,
      name: item.name,
      item: localizedUrl(item.path, locale),
    })),
  };
}

/** The catalogue's address, of one category when one is named. */
export function cataloguePath(categoryId?: string | null): string {
  return categoryId ? `/catalogue?cat=${encodeURIComponent(categoryId)}` : '/catalogue';
}
