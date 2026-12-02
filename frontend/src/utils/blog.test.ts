import { describe, expect, it } from 'vitest';
import { configureFormatting } from '@app/utils';

import {
  blogKindFromQuery,
  blogListPath,
  blogListQuery,
  blogPageCount,
  blogPageFromQuery,
  blogPostPath,
  blogPostingLd,
  blogPreviewTokenFromHash,
  blogSeoDescription,
  blogSeoTitle,
  blogQuoteItems,
  blogShowsDate,
  blogShowsQuote,
  citedProducts,
  formatArticleDate,
} from './blog';

describe('blog list address', () => {
  it('reads the section of ?type= and ignores anything else', () => {
    expect(blogKindFromQuery({ type: 'guide' })).toBe('guide');
    expect(blogKindFromQuery({ type: ['cas_client', 'guide'] })).toBe('cas_client');
    expect(blogKindFromQuery({ type: 'tags' })).toBeNull();
    expect(blogKindFromQuery({})).toBeNull();
  });

  it('reads the page of ?page=, 1 when missing or invalid', () => {
    expect(blogPageFromQuery({ page: '3' })).toBe(3);
    expect(blogPageFromQuery({ page: '0' })).toBe(1);
    expect(blogPageFromQuery({ page: '-2' })).toBe(1);
    expect(blogPageFromQuery({ page: '2.5' })).toBe(1);
    expect(blogPageFromQuery({ page: 'abc' })).toBe(1);
    expect(blogPageFromQuery({})).toBe(1);
    // The API serves 1000 pages at most.
    expect(blogPageFromQuery({ page: '1500' })).toBe(1000);
  });

  it('builds the query and the canonical path without defaults', () => {
    expect(blogListQuery(null, 1)).toEqual({});
    expect(blogListQuery('actualite', 2)).toEqual({ type: 'actualite', page: '2' });
    expect(blogListPath(null, 1)).toBe('/conseils');
    expect(blogListPath('guide', 1)).toBe('/conseils?type=guide');
    expect(blogListPath(null, 3)).toBe('/conseils?page=3');
  });

  it('counts the pages', () => {
    expect(blogPageCount(0)).toBe(1);
    expect(blogPageCount(12)).toBe(1);
    expect(blogPageCount(13)).toBe(2);
    expect(blogPageCount(5, 2)).toBe(3);
  });

  it('encodes the article address', () => {
    expect(blogPostPath('quel-nas')).toBe('/conseils/quel-nas');
  });
});

describe('blog article', () => {
  it('shows the date of news only', () => {
    expect(blogShowsDate('actualite')).toBe(true);
    expect(blogShowsDate('guide')).toBe(false);
    expect(blogShowsDate('comparatif')).toBe(false);
    expect(blogShowsDate('cas_client')).toBe(false);
  });

  it('formats the date in the shop time zone', () => {
    configureFormatting({ locale: 'en', timeZone: 'Pacific/Tahiti' });
    // 1 December 05:00 UTC is still 30 November in Tahiti.
    const shown = formatArticleDate('2026-12-01T05:00:00Z');
    expect(shown).toContain('30');
    expect(shown).toContain('November');
    expect(shown).toContain('2026');
    expect(formatArticleDate(null)).toBe('');
    configureFormatting({ locale: 'fr' });
  });

  it('reads the preview token from the fragment', () => {
    expect(blogPreviewTokenFromHash('#apercu=t.k%2Bn')).toBe('t.k+n');
    expect(blogPreviewTokenFromHash('apercu=abc')).toBe('abc');
    expect(blogPreviewTokenFromHash('#autre=1')).toBeNull();
    expect(blogPreviewTokenFromHash('')).toBeNull();
  });

  it('falls back on the title and the excerpt for SEO', () => {
    expect(blogSeoTitle({ title: 'Quel NAS ?', seo_title: '  ' })).toBe('Quel NAS ?');
    expect(blogSeoTitle({ title: 'Quel NAS ?', seo_title: 'NAS pour 10 postes' })).toBe(
      'NAS pour 10 postes',
    );
    expect(blogSeoDescription({ excerpt: 'Résumé', seo_description: null })).toBe('Résumé');
    expect(blogSeoDescription({ excerpt: 'Résumé', seo_description: 'Desc' })).toBe('Desc');
  });

  it('keeps the order and labels of the products cited, without the hidden ones', () => {
    const refs = [
      { product_id: 'b', label: ' Le meilleur ' },
      { product_id: 'gone', label: 'x' },
      { product_id: 'a', label: null },
    ];
    const products = [{ id: 'a' }, { id: 'b' }];
    expect(citedProducts(refs, products)).toEqual([
      { product: { id: 'b' }, label: 'Le meilleur' },
      { product: { id: 'a' }, label: null },
    ]);
  });

  it('builds a BlogPosting published by the shop', () => {
    const ld = blogPostingLd(
      {
        title: 'Quel NAS ?',
        excerpt: 'Résumé',
        seo_description: null,
        cover: { src: 'https://shop.example/media/c.webp' },
        published_at: '2026-12-01T00:00:00Z',
        modify_at: null,
        lang: 'fr',
      },
      {
        url: 'https://shop.example/conseils/quel-nas',
        siteUrl: 'https://shop.example',
        shopName: 'Natimai',
        logo: 'https://shop.example/logo.png',
      },
    );
    expect(ld).toMatchObject({
      '@type': 'BlogPosting',
      headline: 'Quel NAS ?',
      description: 'Résumé',
      image: ['https://shop.example/media/c.webp'],
      datePublished: '2026-12-01T00:00:00Z',
      dateModified: '2026-12-01T00:00:00Z',
      inLanguage: 'fr',
      mainEntityOfPage: { '@id': 'https://shop.example/conseils/quel-nas' },
      author: { '@type': 'Organization', name: 'Natimai' },
      publisher: {
        '@type': 'Organization',
        name: 'Natimai',
        logo: { '@type': 'ImageObject', url: 'https://shop.example/logo.png' },
      },
    });
  });
});

describe('quote block of an article', () => {
  it('shows when the article asks for it and the quotes module is on', () => {
    expect(blogShowsQuote({ quote_cta: true, preview_state: null }, true)).toBe(true);
    expect(blogShowsQuote({ quote_cta: true, preview_state: null }, false)).toBe(false);
    expect(blogShowsQuote({ quote_cta: false, preview_state: null }, true)).toBe(false);
    expect(blogShowsQuote(null, true)).toBe(false);
  });

  it('is hidden in the preview of a draft (only a published article is named)', () => {
    expect(blogShowsQuote({ quote_cta: true, preview_state: 'draft' }, true)).toBe(false);
  });

  it('pre-fills the request with the cited products, one of each', () => {
    expect(
      blogQuoteItems([
        { product: { id: 'a', name: 'NAS' } },
        { product: { id: 'b', name: 'Onduleur' } },
      ]),
    ).toEqual([
      { product_id: 'a', name: 'NAS', quantity: 1 },
      { product_id: 'b', name: 'Onduleur', quantity: 1 },
    ]);
  });
});
