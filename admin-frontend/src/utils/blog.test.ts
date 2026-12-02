import { describe, expect, it } from 'vitest';

import {
  blogActions,
  blogPreviewUrl,
  blogPublicUrl,
  blogRowFlags,
  blogStateTag,
  isBlogEditor,
  isFuture,
  missingForPublication,
  moveItem,
  type BlogActionContext,
} from './blog';

const NOW = new Date('2026-12-01T10:00:00Z');
const base: BlogActionContext = {
  isNew: false,
  state: 'draft',
  canEdit: true,
  canSubmit: true,
  isEditor: false,
  publishAt: null,
  now: NOW,
};

describe('blog state tag', () => {
  it('maps each state to a tone and a label', () => {
    expect(blogStateTag('draft')).toMatchObject({ tone: 'neutral', label: 'blog.st_draft' });
    expect(blogStateTag('in_review')).toMatchObject({ tone: 'warn', label: 'blog.st_in_review' });
    expect(blogStateTag('scheduled').label).toBe('blog.st_scheduled');
    expect(blogStateTag('published')).toMatchObject({ tone: 'ok', label: 'blog.st_published' });
  });

  it('falls back to the draft tag for an unknown state', () => {
    expect(blogStateTag('weird').label).toBe('blog.st_draft');
  });
});

describe('blog row flags', () => {
  it('flags a missing or stale translation, never the source language', () => {
    const flags = blogRowFlags(
      { translation_status: { fr: 'missing', en: 'missing', de: 'stale', es: 'ok' } },
      'fr',
    );
    expect(flags.map((f) => [f.label, f.params?.lang])).toEqual([
      ['blog.flag_lang_missing', 'EN'],
      ['blog.flag_lang_stale', 'DE'],
    ]);
  });

  it('flags hidden products and an article to read again', () => {
    const flags = blogRowFlags(
      { hidden_products: 2, needs_review: true, review_after: '2026-11-30' },
      'fr',
    );
    expect(flags).toEqual([
      expect.objectContaining({ label: 'blog.flag_hidden_products', params: { n: 2 } }),
      expect.objectContaining({
        label: 'blog.flag_needs_review',
        params: { date: '2026-11-30' },
      }),
    ]);
    expect(blogRowFlags({ hidden_products: 0, needs_review: false }, 'fr')).toEqual([]);
  });
});

describe('who reviews and publishes', () => {
  it('is an editor or an administrator', () => {
    expect(isBlogEditor({ is_superuser: true })).toBe(true);
    expect(isBlogEditor({ staff_role: 'editor' })).toBe(true);
    expect(isBlogEditor({ staff_role: 'writer' })).toBe(false);
    expect(isBlogEditor({ staff_role: 'sales' })).toBe(false);
    expect(isBlogEditor(null)).toBe(false);
  });
});

describe('blog actions by role and state', () => {
  it('lets a writer save and submit a new article, never publish it', () => {
    expect(blogActions({ ...base, isNew: true })).toEqual(['save', 'submit']);
  });

  it('lets an editor publish or schedule a new article', () => {
    expect(blogActions({ ...base, isNew: true, isEditor: true })).toEqual([
      'save',
      'submit',
      'publish',
    ]);
    expect(
      blogActions({ ...base, isNew: true, isEditor: true, publishAt: '2026-12-24T08:00:00Z' }),
    ).toContain('schedule');
  });

  it('lets a writer work on their own draft only', () => {
    expect(blogActions(base)).toEqual(['save', 'submit', 'preview', 'delete']);
    // Someone else's draft: read and preview.
    expect(blogActions({ ...base, canEdit: false, canSubmit: false })).toEqual(['preview']);
  });

  it('keeps a writer off an article in review or published', () => {
    const writer = { ...base, canEdit: false, canSubmit: false };
    expect(blogActions({ ...writer, state: 'in_review' })).toEqual(['preview']);
    expect(blogActions({ ...writer, state: 'published' })).toEqual(['preview', 'view']);
    expect(blogActions({ ...writer, state: 'scheduled' })).toEqual(['preview']);
  });

  it('gives an editor the review and the publication', () => {
    const editor = { ...base, isEditor: true };
    expect(blogActions({ ...editor, state: 'in_review' })).toEqual([
      'save',
      'publish',
      'return',
      'preview',
      'delete',
    ]);
    expect(
      blogActions({ ...editor, state: 'in_review', publishAt: '2027-01-05T08:00:00Z' }),
    ).toContain('schedule');
    // A past date publishes at once.
    expect(blogActions({ ...editor, publishAt: '2026-11-01T08:00:00Z' })).toContain('publish');
    expect(blogActions({ ...editor, state: 'published' })).toEqual([
      'save',
      'unpublish',
      'preview',
      'view',
      'delete',
    ]);
    expect(blogActions({ ...editor, state: 'scheduled' })).toEqual([
      'save',
      'unpublish',
      'preview',
      'delete',
    ]);
  });
});

describe('publication', () => {
  it('needs a title, an excerpt and a cover', () => {
    expect(missingForPublication({ title: ' ', excerpt: '', cover_media_id: null })).toEqual([
      'blog.title',
      'blog.excerpt',
      'blog.cover',
    ]);
    expect(missingForPublication({ title: 'NAS', excerpt: 'Why', cover_media_id: 'm1' })).toEqual(
      [],
    );
  });

  it('tells a future date from a past one', () => {
    expect(isFuture('2026-12-02T00:00:00Z', NOW)).toBe(true);
    expect(isFuture('2026-11-30T00:00:00Z', NOW)).toBe(false);
    expect(isFuture(null, NOW)).toBe(false);
    expect(isFuture('not a date', NOW)).toBe(false);
  });
});

describe('storefront links', () => {
  const link = {
    token: 't.k+n',
    storefront_url: 'https://shop.example/',
    path: '/conseils/quel-nas',
  };

  it('puts the preview token in the fragment, never in the query', () => {
    const url = blogPreviewUrl(link);
    expect(url).toBe('https://shop.example/conseils/quel-nas#apercu=t.k%2Bn');
    expect(new URL(url).search).toBe('');
  });

  it('builds the public address without the token', () => {
    expect(blogPublicUrl(link)).toBe('https://shop.example/conseils/quel-nas');
  });
});

describe('moveItem', () => {
  it('moves up and down, and ignores a move out of the list', () => {
    expect(moveItem(['a', 'b', 'c'], 1, -1)).toEqual(['b', 'a', 'c']);
    expect(moveItem(['a', 'b', 'c'], 1, 1)).toEqual(['a', 'c', 'b']);
    expect(moveItem(['a', 'b'], 0, -1)).toEqual(['a', 'b']);
    expect(moveItem(['a', 'b'], 5, 1)).toEqual(['a', 'b']);
  });
});
