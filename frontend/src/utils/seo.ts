/**
 * SEO helpers shared by the pages (R8 / U6): the public site URL, absolute
 * URLs for canonical links and JSON-LD, the `robots` tag of private pages,
 * the address of a page in each language and its `hreflang` links.
 */
import {
  DEFAULT_LOCALE,
  SUPPORTED_LOCALES,
  localizedPath,
  normalizeLocale,
  type AppLocale,
} from '@/i18n/locale';

export { localizedPath };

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

/** The offered languages among the supported ones (all when none is named). */
export function offeredLocales(available?: readonly string[] | null): AppLocale[] {
  const offered = (available ?? [])
    .map((code) => normalizeLocale(code))
    .filter((code): code is AppLocale => code !== null);
  return offered.length
    ? SUPPORTED_LOCALES.filter((c) => offered.includes(c))
    : [...SUPPORTED_LOCALES];
}

/**
 * Canonical and `hreflang` links of an indexable page shown in `locale`
 * (`path`: its canonical path, query included, without `lang`); null when
 * the public site URL is unknown. The `hreflang` links name the languages
 * the shop offers (`available`), none when it offers only one.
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
  const shown: AppLocale = normalizeLocale(locale) ?? DEFAULT_LOCALE;
  const canonical = url(shown);
  const link: LocaleLinks['link'] = { canonical: { rel: 'canonical', href: canonical } };
  const offered = offeredLocales(available);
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

/** One BreadcrumbList item list for JSON-LD (`absoluteUrl` applied to paths). */
export function breadcrumbList(
  items: { name: string; path: string }[],
): Record<string, unknown> | null {
  if (!publicSiteUrl() || items.length === 0) return null;
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: items.map((item, index) => ({
      '@type': 'ListItem',
      position: index + 1,
      name: item.name,
      item: absoluteUrl(item.path),
    })),
  };
}

/** The catalogue's address, of one category when one is named. */
export function cataloguePath(categoryId?: string | null): string {
  return categoryId ? `/catalogue?cat=${encodeURIComponent(categoryId)}` : '/catalogue';
}
