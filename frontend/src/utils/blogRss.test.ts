import { describe, expect, it } from 'vitest';

import { buildBlogRss, escapeXml, rssDate } from './blogRss';
import { BLOG_RSS_PATH, blogFeedLink } from './blog';

describe('blog RSS feed', () => {
  const posts = [
    {
      slug: 'quel-nas',
      title: 'Quel NAS pour 10 postes ? <Guide> & conseils',
      excerpt: 'Capacité, disques, sauvegarde : l’essentiel.',
      published_at: '2026-11-30T18:00:00Z',
    },
    { slug: 'switch', title: 'Switch géré', excerpt: 'Le bon choix.', published_at: null },
  ];

  it('lists the articles with links, French texts and dates', () => {
    const xml = buildBlogRss({ origin: 'https://shop.pf/', shopName: 'Natimai', posts });
    expect(xml.startsWith('<?xml version="1.0" encoding="UTF-8"?>')).toBe(true);
    expect(xml).toContain('<title>Conseils — Natimai</title>');
    expect(xml).toContain('<language>fr</language>');
    expect(xml).toContain('<link>https://shop.pf/conseils</link>');
    expect(xml).toContain('<atom:link href="https://shop.pf/conseils/rss.xml" rel="self"');
    expect(xml).toContain('<title>Quel NAS pour 10 postes ? &lt;Guide&gt; &amp; conseils</title>');
    expect(xml).toContain('<link>https://shop.pf/conseils/quel-nas</link>');
    expect(xml).toContain('<guid isPermaLink="true">https://shop.pf/conseils/quel-nas</guid>');
    expect(xml).toContain('<pubDate>Mon, 30 Nov 2026 18:00:00 GMT</pubDate>');
    expect(xml).toContain('<lastBuildDate>Mon, 30 Nov 2026 18:00:00 GMT</lastBuildDate>');
    // An article without a date has no pubDate, never « Invalid Date ».
    expect(xml.match(/<pubDate>/g)).toHaveLength(1);
    expect(xml).not.toContain('Invalid');
  });

  it('follows the shop default language for its own texts', () => {
    const xml = buildBlogRss({
      origin: 'https://shop.example',
      shopName: 'Shop',
      lang: 'en-GB',
      posts: [],
      now: new Date('2026-12-01T00:00:00Z'),
    });
    expect(xml).toContain('<title>Advice — Shop</title>');
    expect(xml).toContain('<language>en</language>');
    expect(xml).toContain('<lastBuildDate>Tue, 01 Dec 2026 00:00:00 GMT</lastBuildDate>');
    expect(xml).not.toContain('<item>');
  });

  it('escapes and dates safely', () => {
    expect(escapeXml(`a<b>&"'`)).toBe('a&lt;b&gt;&amp;&quot;&apos;');
    expect(rssDate('not a date')).toBeNull();
    expect(rssDate(undefined)).toBeNull();
  });

  it('is advertised by a link to the feed', () => {
    expect(blogFeedLink('Conseils — Natimai')).toEqual({
      title: 'Conseils — Natimai',
      href: BLOG_RSS_PATH,
    });
  });
});
