/**
 * Blog « Conseils » (chantier blog, lot 1): what the admin screen shows of an
 * article (state tag, warnings of the list) and which actions it offers by
 * role and state. The server enforces the same rules (a hidden button is not
 * a rule): this only keeps a writer from clicking what would be refused.
 */
import type { StatusTone } from '@app/ui/statusTone';

export type BlogState = 'draft' | 'in_review' | 'scheduled' | 'published';
export type BlogKind = 'guide' | 'comparatif' | 'actualite' | 'cas_client';

/** The sections of the blog, in the order the screens offer them. */
export const BLOG_KINDS: readonly BlogKind[] = ['guide', 'comparatif', 'actualite', 'cas_client'];
/** Products an article cites at most (`MAX_PRODUCTS` of the API). */
export const BLOG_MAX_PRODUCTS = 12;
/** Lengths of the API (`BlogPostWrite`). */
export const BLOG_LIMITS = {
  title: 200,
  excerpt: 300,
  seo_title: 70,
  seo_description: 160,
  slug: 80,
  label: 80,
} as const;

export interface BlogTag {
  tone: StatusTone;
  icon: string;
  /** i18n key. */
  label: string;
  params?: Record<string, string | number>;
}

const STATE_TAGS: Record<BlogState, BlogTag> = {
  draft: { tone: 'neutral', icon: 'ph:pencil-simple-line', label: 'blog.st_draft' },
  in_review: { tone: 'warn', icon: 'ph:eye', label: 'blog.st_in_review' },
  scheduled: { tone: 'neutral', icon: 'ph:calendar-check', label: 'blog.st_scheduled' },
  published: { tone: 'ok', icon: 'ph:check-circle', label: 'blog.st_published' },
};

/** The tag of an article's state (« Brouillon », « À relire »…). */
export function blogStateTag(state: string): BlogTag {
  return STATE_TAGS[state as BlogState] ?? STATE_TAGS.draft;
}

export interface BlogRowFacts {
  translation_status?: Record<string, string> | null;
  hidden_products?: number | null;
  needs_review?: boolean | null;
  review_after?: string | null;
}

/**
 * The warnings of an article in the list: a translation missing or to review
 * (any offered language but the source), cited products no longer shown,
 * the date to read it again reached.
 */
export function blogRowFlags(row: BlogRowFacts, source: string): BlogTag[] {
  const flags: BlogTag[] = [];
  for (const [lang, status] of Object.entries(row.translation_status ?? {})) {
    if (lang === source) continue;
    if (status === 'missing') {
      flags.push({
        tone: 'neutral',
        icon: 'ph:circle-dashed',
        label: 'blog.flag_lang_missing',
        params: { lang: lang.toUpperCase() },
      });
    } else if (status === 'stale') {
      flags.push({
        tone: 'warn',
        icon: 'ph:warning-circle',
        label: 'blog.flag_lang_stale',
        params: { lang: lang.toUpperCase() },
      });
    }
  }
  const hidden = row.hidden_products ?? 0;
  if (hidden > 0) {
    flags.push({
      tone: 'danger',
      icon: 'ph:eye-slash',
      label: 'blog.flag_hidden_products',
      params: { n: hidden },
    });
  }
  if (row.needs_review) {
    flags.push({
      tone: 'warn',
      icon: 'ph:clock-counter-clockwise',
      label: 'blog.flag_needs_review',
      params: { date: row.review_after ?? '' },
    });
  }
  return flags;
}

interface Access {
  is_superuser?: boolean;
  staff_role?: string | null;
}

/** A « Responsable éditorial » or an administrator: reviews and publishes. */
export function isBlogEditor(access: Access | null | undefined): boolean {
  return !!access && (!!access.is_superuser || access.staff_role === 'editor');
}

export type BlogAction =
  | 'save'
  | 'submit'
  | 'publish'
  | 'schedule'
  | 'return'
  | 'unpublish'
  | 'preview'
  | 'view'
  | 'delete';

export interface BlogActionContext {
  /** Not created yet. */
  isNew: boolean;
  state: string;
  /** `can_edit` / `can_submit` of the API (ignored for a new article). */
  canEdit: boolean;
  canSubmit: boolean;
  /** `isBlogEditor` of the signed-in person. */
  isEditor: boolean;
  /** The publication date of the form (ISO), `null`: now. */
  publishAt: string | null;
  now?: Date;
}

/** Whether an ISO instant is still to come. */
export function isFuture(iso: string | null | undefined, now: Date = new Date()): boolean {
  if (!iso) return false;
  const time = new Date(iso).getTime();
  return !Number.isNaN(time) && time > now.getTime();
}

/**
 * The actions the article's form offers, in the order of its buttons:
 *
 * - a writer saves and submits a new article or their own draft, previews
 *   any, never publishes nor touches one in review or published;
 * - an editor (or an administrator) does everything: publish (or schedule,
 *   with a future date), return to draft with a comment, unpublish, delete.
 */
export function blogActions(ctx: BlogActionContext): BlogAction[] {
  const publishKind: BlogAction = isFuture(ctx.publishAt, ctx.now) ? 'schedule' : 'publish';
  if (ctx.isNew) {
    return ctx.isEditor ? ['save', 'submit', publishKind] : ['save', 'submit'];
  }
  const state = ctx.state as BlogState;
  const editable = ctx.canEdit || ctx.isEditor;
  const out: BlogAction[] = [];
  if (editable) out.push('save');
  if (state === 'draft' && (ctx.canSubmit || ctx.isEditor)) out.push('submit');
  if (ctx.isEditor && (state === 'draft' || state === 'in_review')) out.push(publishKind);
  if (ctx.isEditor && state === 'in_review') out.push('return');
  if (ctx.isEditor && (state === 'published' || state === 'scheduled')) out.push('unpublish');
  out.push('preview');
  if (state === 'published') out.push('view');
  if (editable) out.push('delete');
  return out;
}

export interface PublicationFields {
  title: string;
  excerpt: string;
  cover_media_id: string | null;
}

/** What an article lacks to be published (i18n keys), as the API checks it. */
export function missingForPublication(form: PublicationFields): string[] {
  const missing: string[] = [];
  if (!form.title.trim()) missing.push('blog.title');
  if (!form.excerpt.trim()) missing.push('blog.excerpt');
  if (!form.cover_media_id) missing.push('blog.cover');
  return missing;
}

/**
 * The storefront address of the preview: the token goes in the fragment
 * (`#…`), which the browser never sends to a server (as the homepage's).
 */
export function blogPreviewUrl(link: {
  storefront_url: string;
  path: string;
  token: string;
}): string {
  const params = new URLSearchParams({ apercu: link.token });
  return `${link.storefront_url.replace(/\/$/, '')}${link.path}#${params.toString()}`;
}

/** The public address of a published article. */
export function blogPublicUrl(link: { storefront_url: string; path: string }): string {
  return `${link.storefront_url.replace(/\/$/, '')}${link.path}`;
}

/** Moves an item of a list (up: -1, down: +1), a new array; out of range: unchanged. */
export function moveItem<T>(list: readonly T[], index: number, step: number): T[] {
  const target = index + step;
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return [...list];
  const out = [...list];
  const [moved] = out.splice(index, 1);
  if (moved !== undefined) out.splice(target, 0, moved);
  return out;
}
