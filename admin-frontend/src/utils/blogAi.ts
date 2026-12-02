/**
 * The blog « Conseils » assist (AI writing, lot 5): the pure logic behind
 * `BlogAiPanel.vue` and the article form (tested without mounting; no `@/`
 * import here, the root vitest maps `@` to the storefront).
 *
 * The assist's answer goes into the form only: the writer reviews it, saves
 * and submits as usual. A field filled from it is marked « généré, à
 * relire » until the next save.
 */

/** The article's texts the assist reads and proposes (BLOG_POST_FIELDS). */
export const BLOG_AI_FIELDS = [
  'title',
  'excerpt',
  'body_html',
  'seo_title',
  'seo_description',
] as const;
export type BlogAiField = (typeof BLOG_AI_FIELDS)[number];

export const BLOG_AI_MODES = ['outline', 'summary', 'proofread', 'translate'] as const;
export type BlogAiMode = (typeof BLOG_AI_MODES)[number];

/** Characters of a brief, at most (as the server caps it). */
export const BLOG_BRIEF_MAX = 2000;

export function isBlogAiField(field: string): field is BlogAiField {
  return (BLOG_AI_FIELDS as readonly string[]).includes(field);
}

export interface BlogAiWarning {
  field: string;
  code: string;
  blocking: boolean;
  detail?: string | null;
}

/** The warnings of a proposed field, or of suggestion `n` (`suggestion:n`). */
export function warningsFor(
  warnings: readonly BlogAiWarning[],
  field: string | number,
): BlogAiWarning[] {
  const key = typeof field === 'number' ? `suggestion:${field}` : field;
  return warnings.filter((w) => w.field === key);
}

/** Chip tone of a warning: red when blocking, orange otherwise. */
export function warningTone(warning: BlogAiWarning): 'danger' | 'warn' {
  return warning.blocking ? 'danger' : 'warn';
}

/**
 * Whether a mode can run with what the form holds (the server says the
 * same with `ai.blog.empty`): an outline needs a brief or a title; the
 * summary and the proofreading need a body; the English version a text.
 */
export function canAsk(
  mode: BlogAiMode,
  texts: Partial<Record<BlogAiField, string>>,
  brief = '',
): boolean {
  const has = (field: BlogAiField) => !!stripHtml(texts[field] ?? '').trim();
  if (mode === 'outline') return !!brief.trim() || has('title');
  if (mode === 'translate') return BLOG_AI_FIELDS.some(has);
  return has('body_html');
}

/** The text of an HTML fragment, for a length or an emptiness check (no DOM). */
export function stripHtml(value: string): string {
  return value.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
}

/**
 * Apply a proofreading suggestion to a field: the first occurrence of
 * `original` becomes `replacement`. `null` when the passage is no longer
 * there (the writer changed the text since).
 */
export function applySuggestion(
  text: string,
  original: string,
  replacement: string,
): string | null {
  if (!original) return null;
  const at = text.indexOf(original);
  if (at < 0) return null;
  return text.slice(0, at) + replacement + text.slice(at + original.length);
}

/** The key of a « généré, à relire » mark: one per language and field. */
export function markKey(lang: string, field: string): string {
  return `${lang}:${field}`;
}

/** The marked fields of `lang`, in form order. */
export function markedFields(marks: ReadonlySet<string>, lang: string): BlogAiField[] {
  return BLOG_AI_FIELDS.filter((field) => marks.has(markKey(lang, field)));
}

/** The proposed fields of an answer, in form order (unknown keys dropped). */
export function proposedFields(fields: Record<string, string> | null | undefined): BlogAiField[] {
  return BLOG_AI_FIELDS.filter((field) => !!fields?.[field]?.trim());
}
