/**
 * Review of an AI draft (lot 1), field by field: the pure logic behind
 * `AiDraftCompare.vue` (tested without mounting the component; no `@/`
 * import here, the root vitest maps `@` to the storefront).
 */

export const AI_DRAFT_FIELDS = [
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
export type AiDraftField = (typeof AI_DRAFT_FIELDS)[number];

/** Character limits (features: per line), as the server checks them. */
export const AI_LIMITS: Partial<Record<AiDraftField, number>> = {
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

/** Fields edited on one line (the others in a text area). */
const SINGLE_LINE: ReadonlySet<AiDraftField> = new Set([
  'name',
  'seo_title',
  'quote_title',
  'label',
]);

export function isSingleLine(field: AiDraftField): boolean {
  return SINGLE_LINE.has(field);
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

/** One review row per proposed field, in display order, all kept. */
export function initialReviews(
  fields: Record<string, unknown>,
  current: Record<string, unknown> | null | undefined,
): FieldReview[] {
  return AI_DRAFT_FIELDS.filter((field) => field in fields).map((field) => {
    const proposed = asText(fields[field]);
    return {
      field,
      choice: 'keep',
      text: proposed,
      proposed,
      current: asText(current?.[field]),
    };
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
  const limit = AI_LIMITS[review.field];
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
