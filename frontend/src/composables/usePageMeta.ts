import { useMeta } from 'quasar';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';

import { useShopModulesStore } from '@/stores/shopModules';
import { NOINDEX, localeLinks, type LocaleLinks } from '@/utils/seo';

/**
 * The canonical and `hreflang` links of an indexable page in the language it
 * is shown in (`localeLinks`), for the pages that call `useMeta` themselves.
 * Call at setup; the returned function reads the current language, so a
 * `useMeta` callback using it follows a language switch.
 */
export function useLocaleLinks(): (path: string) => LocaleLinks | null {
  const { locale } = useI18n({ useScope: 'global' });
  const shop = useShopModulesStore();
  return (path) => localeLinks(path, locale.value, shop.config.available_locales);
}

export interface PageMetaInput {
  /** Document title, already suffixed with the shop name when wanted. */
  title: string;
  description?: string | null;
  /** Private or transactional page: `noindex, nofollow`, no canonical. */
  noindex?: boolean;
  /** With `noindex`: links are still followed (`noindex, follow`), for the
   *  second and later pages of a list. */
  follow?: boolean;
  /** `og:type`: `website` (default) or `article` (a blog post). */
  type?: 'website' | 'article';
  /** `og:title` when it differs from the document title (without the shop name). */
  ogTitle?: string | null;
  /** `og:image`: an absolute image URL (an article's cover). */
  image?: string | null;
  /** `article:published_time` / `article:modified_time` (ISO), articles only. */
  publishedTime?: string | null;
  modifiedTime?: string | null;
  /** Path of the canonical link when it is not the route's path (a query
   *  kept, without `lang`: the language is added for the English page). */
  canonicalPath?: string | null;
  /** An RSS feed to advertise (`<link rel="alternate" type="application/rss+xml">`). */
  feed?: { title: string; href: string } | null;
  /** JSON-LD and other scripts (`jsonLd(...)` entries), keyed for `useMeta`. */
  script?: Record<string, Record<string, string>>;
}

type MetaTag = { name?: string; property?: string; content: string };

/**
 * Title, description, Open Graph tags, canonical and `hreflang` links (when
 * the public site URL is known; the canonical of the English page is its
 * `?lang=en` address) and the `robots` tag of a storefront page (R8 / U6).
 * The callback is reactive, like `useMeta`'s.
 */
export function usePageMeta(input: () => PageMetaInput): void {
  const route = useRoute();
  const links = useLocaleLinks();
  useMeta(() => {
    const value = input();
    const { title, description, noindex } = value;
    const type = value.type ?? 'website';
    const meta: Record<string, MetaTag> = {
      ogTitle: { property: 'og:title', content: value.ogTitle || title },
      ogType: { property: 'og:type', content: type },
    };
    if (description) {
      meta['description'] = { name: 'description', content: description };
      meta['ogDescription'] = { property: 'og:description', content: description };
    }
    if (value.image) meta['ogImage'] = { property: 'og:image', content: value.image };
    if (type === 'article') {
      if (value.publishedTime) {
        meta['articlePublished'] = {
          property: 'article:published_time',
          content: value.publishedTime,
        };
      }
      if (value.modifiedTime) {
        meta['articleModified'] = {
          property: 'article:modified_time',
          content: value.modifiedTime,
        };
      }
    }
    const link: Record<
      string,
      { rel: string; href: string; type?: string; title?: string; hreflang?: string }
    > = {};
    if (value.feed) {
      link['feed'] = {
        rel: 'alternate',
        type: 'application/rss+xml',
        title: value.feed.title,
        href: value.feed.href,
      };
    }
    if (noindex) {
      Object.assign(
        meta,
        value.follow ? { robots: { name: 'robots', content: 'noindex, follow' } } : NOINDEX,
      );
    } else {
      const localized = links(value.canonicalPath || route.path);
      if (localized) {
        meta['ogUrl'] = { property: 'og:url', content: localized.canonical };
        Object.assign(link, localized.link);
      }
    }
    return { title, meta, link, script: value.script ?? {} };
  });
}
