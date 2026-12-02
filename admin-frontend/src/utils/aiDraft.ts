/**
 * Review of an AI draft (lot 1), field by field: the pure logic behind
 * `AiDraftCompare.vue` (tested without mounting the component; no `@/`
 * import here, the root vitest maps `@` to the storefront).
 */

export const AI_DRAFT_FIELDS = [
  // blog article (lot 4, translations only)
  'title',
  'excerpt',
  'body_html',
  // product (lot 1)
  'name',
  'description',
  'long_description',
  'features',
  'seo_title',
  'seo_description',
  // brand sheet (lot 2): description and long_description above, then
  'quote_title',
  'quote_text',
  // « Notre sélection » line (lot 2)
  'label',
  'pitch',
] as const;
type KnownField = (typeof AI_DRAFT_FIELDS)[number];
/** The prefix of a blog article's cited-product label in a translation
 * draft (`product_label:<product id>`). */
export const PRODUCT_LABEL_PREFIX = 'product_label:';
export type AiDraftField = KnownField | `${typeof PRODUCT_LABEL_PREFIX}${string}`;
/** A writing draft (the shop's language) or a translation (lot 4). */
export type AiDraftKind = 'write' | 'translate';

export function isProductLabel(field: string): field is `product_label:${string}` {
  return field.startsWith(PRODUCT_LABEL_PREFIX);
}

/** Character limits of a writing draft (features: per line), as the server
 * checks them. */
export const AI_LIMITS: Partial<Record<KnownField, number>> = {
  name: 100,
  description: 500,
  seo_title: 70,
  seo_description: 160,
  features: 120,
  quote_title: 120,
  quote_text: 300,
  label: 60,
  pitch: 240,
};

/** Limits of a translation: the target columns' (a translated highlight
 * line may be longer than a written one; no count of lines). */
const TRANSLATION_LIMITS: Partial<Record<KnownField, number>> = {
  ...AI_LIMITS,
  features: 300,
  title: 200,
  excerpt: 300,
};
const PRODUCT_LABEL_MAX = 80;

/** The limit of `field` (features: per line), `undefined` when none. */
export function limitOf(field: AiDraftField, kind: AiDraftKind = 'write'): number | undefined {
  if (isProductLabel(field)) return PRODUCT_LABEL_MAX;
  return (kind === 'translate' ? TRANSLATION_LIMITS : AI_LIMITS)[field];
}

/** Fields edited on one line (the others in a text area). */
const SINGLE_LINE: ReadonlySet<string> = new Set([
  'name',
  'seo_title',
  'quote_title',
  'label',
  'title',
]);

export function isSingleLine(field: AiDraftField): boolean {
  return SINGLE_LINE.has(field) || isProductLabel(field);
}

/** HTML fields (shown as text in the review). */
export function isHtmlField(field: AiDraftField): boolean {
  return field === 'long_description' || field === 'body_html';
}
export const FEATURES_MIN = 3;
export const FEATURES_MAX = 6;

export type Choice = 'keep' | 'ignore';

export interface FieldReview {
  field: AiDraftField;
  choice: Choice;
  /** The text the human will keep (the proposal, maybe edited). */
  text: string;
  proposed: string;
  current: string;
  /** A translation: the source text it translates (the shop's language). */
  source?: string;
  /** The limit checked (features: per line); none when absent. */
  limit?: number;
}

export interface WarningLike {
  field: string;
  code: string;
  blocking: boolean;
  detail?: string | null;
}

/** A field value as editable text (features: one per line). */
export function asText(value: unknown): string {
  if (Array.isArray(value)) return value.map((v) => String(v ?? '').trim()).join('\n');
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

/** Lines of a features text, blanks dropped. */
export function textToFeatures(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

/** One review row per proposed field, in display order (an article's
 * product labels last), all kept. A translation also shows its source. */
export function initialReviews(
  fields: Record<string, unknown>,
  current: Record<string, unknown> | null | undefined,
  options: { kind?: AiDraftKind; source?: Record<string, unknown> | null } = {},
): FieldReview[] {
  const kind = options.kind ?? 'write';
  const known: AiDraftField[] = AI_DRAFT_FIELDS.filter((field) => field in fields);
  const labels = Object.keys(fields).filter(isProductLabel);
  return [...known, ...labels].map((field) => {
    const proposed = asText(fields[field]);
    const review: FieldReview = {
      field,
      choice: 'keep',
      text: proposed,
      proposed,
      current: asText(current?.[field]),
    };
    const limit = limitOf(field, kind);
    if (limit !== undefined) review.limit = limit;
    if (options.source) review.source = asText(options.source[field]);
    return review;
  });
}

/** Warnings of one field (the `_sheet` ones are shown apart). */
export function warningsOf(warnings: readonly WarningLike[], field: string): WarningLike[] {
  return warnings.filter((w) => w.field === field);
}

/**
 * Whether a blocking warning still applies: the server checks the text
 * again on accept, so a field edited by the human is let through here
 * (a remaining problem comes back as `ai.draft.field_blocked`).
 */
export function isBlocked(review: FieldReview, warnings: readonly WarningLike[]): boolean {
  if (review.choice !== 'keep') return false;
  if (review.text !== review.proposed) return false;
  return warningsOf(warnings, review.field).some((w) => w.blocking);
}

/** Characters over the limit (0 when within it). */
export function overLimit(review: FieldReview): number {
  const limit = review.limit ?? limitOf(review.field);
  if (!limit) return 0;
  if (review.field === 'features') {
    return Math.max(0, ...textToFeatures(review.text).map((line) => line.length - limit));
  }
  return Math.max(0, review.text.length - limit);
}

/** The `fields` of the accept call: final text, `null` for an ignored field. */
export function acceptPayload(
  reviews: readonly FieldReview[],
): Record<string, string | string[] | null> {
  const out: Record<string, string | string[] | null> = {};
  for (const review of reviews) {
    if (review.choice !== 'keep' || !review.text.trim()) {
      out[review.field] = null;
    } else if (review.field === 'features') {
      out[review.field] = textToFeatures(review.text);
    } else {
      out[review.field] = review.text.trim();
    }
  }
  return out;
}

/** Something is kept and nothing kept is blocked or too long. */
export function canAccept(
  reviews: readonly FieldReview[],
  warnings: readonly WarningLike[],
): boolean {
  const kept = reviews.filter((r) => r.choice === 'keep' && r.text.trim());
  return kept.length > 0 && kept.every((r) => !isBlocked(r, warnings) && overLimit(r) === 0);
}
