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

/** One field of a content type, as `GET /admin/ai/content-types` describes
 * it (lot 6). */
export interface FieldDescriptor {
  name: string;
  limit?: number | null;
  html?: boolean;
  list?: boolean;
  single_line?: boolean;
  min_items?: number | null;
  max_items?: number | null;
}
export interface ContentDescriptor {
  entity_type: string;
  fields: FieldDescriptor[];
}

/** The content types of lots 1-5 as the server describes them: used until
 * its descriptors are loaded (`setDescriptors`), and by the tests. */
export const DEFAULT_DESCRIPTORS: readonly ContentDescriptor[] = [
  {
    entity_type: 'product',
    fields: [
      { name: 'name', limit: 100, single_line: true },
      { name: 'description', limit: 500 },
      { name: 'long_description', limit: 20000, html: true },
      { name: 'features', limit: 120, list: true, min_items: 3, max_items: 6 },
      { name: 'seo_title', limit: 70, single_line: true },
      { name: 'seo_description', limit: 160 },
    ],
  },
  {
    entity_type: 'brand',
    fields: [
      { name: 'description', limit: 500 },
      { name: 'long_description', limit: 20000, html: true },
      { name: 'quote_title', limit: 120, single_line: true },
      { name: 'quote_text', limit: 300 },
    ],
  },
  {
    entity_type: 'brand_highlight',
    fields: [
      { name: 'label', limit: 60, single_line: true },
      { name: 'pitch', limit: 240 },
    ],
  },
  {
    entity_type: 'blog_post',
    fields: [
      { name: 'title', limit: 200, single_line: true },
      { name: 'excerpt', limit: 300 },
      { name: 'body_html', html: true },
      { name: 'seo_title', limit: 70, single_line: true },
      { name: 'seo_description', limit: 160 },
    ],
  },
];

let descriptors: readonly ContentDescriptor[] = DEFAULT_DESCRIPTORS;

/** Use the server's descriptors (the `aiContentTypes` store, once loaded). */
export function setDescriptors(list: readonly ContentDescriptor[]): void {
  const known = new Set(list.map((d) => d.entity_type));
  descriptors = [...list, ...DEFAULT_DESCRIPTORS.filter((d) => !known.has(d.entity_type))];
}

/** The descriptor of a field of `entityType`, if any. */
export function fieldOf(entityType: string, field: string): FieldDescriptor | undefined {
  return descriptors
    .find((d) => d.entity_type === entityType)
    ?.fields.find((f) => f.name === field);
}

/** By name, first type wins (the lots 1-2 view): `types` in order. */
function byName(
  types: readonly string[],
  pick: (field: FieldDescriptor) => boolean,
): FieldDescriptor[] {
  const out = new Map<string, FieldDescriptor>();
  for (const type of types) {
    for (const field of DEFAULT_DESCRIPTORS.find((d) => d.entity_type === type)?.fields ?? []) {
      if (pick(field) && !out.has(field.name)) out.set(field.name, field);
    }
  }
  return [...out.values()];
}

const WRITE_TYPES = ['product', 'brand', 'brand_highlight'];

/** Character limits of a writing draft (features: per line), as the server
 * checks them (derived from the descriptors; HTML fields are not counted
 * here). */
export const AI_LIMITS: Partial<Record<KnownField, number>> = Object.fromEntries(
  byName(WRITE_TYPES, (f) => !f.html && !!f.limit).map((f) => [f.name, f.limit]),
);

/** Limits of a translation: the target columns' (a translated highlight
 * line may be longer than a written one; no count of lines). */
const TRANSLATION_LIMITS: Partial<Record<KnownField, number>> = {
  ...Object.fromEntries(
    byName([...WRITE_TYPES, 'blog_post'], (f) => !f.html && !!f.limit).map((f) => [
      f.name,
      f.limit,
    ]),
  ),
  features: 300,
};
const PRODUCT_LABEL_MAX = 80;

/** The limit of `field` (features: per line), `undefined` when none; of
 * the field of `entityType` when given (lot 6: the server's descriptor). */
export function limitOf(
  field: AiDraftField,
  kind: AiDraftKind = 'write',
  entityType?: string,
): number | undefined {
  if (isProductLabel(field)) return PRODUCT_LABEL_MAX;
  if (kind === 'write' && entityType) {
    const spec = fieldOf(entityType, field);
    if (spec) return !spec.html && spec.limit ? spec.limit : undefined;
  }
  return (kind === 'translate' ? TRANSLATION_LIMITS : AI_LIMITS)[field];
}

/** Fields edited on one line (the others in a text area). */
const SINGLE_LINE: ReadonlySet<string> = new Set(
  byName([...WRITE_TYPES, 'blog_post'], (f) => !!f.single_line).map((f) => f.name),
);

export function isSingleLine(field: AiDraftField, entityType?: string): boolean {
  if (isProductLabel(field)) return true;
  const spec = entityType ? fieldOf(entityType, field) : undefined;
  return spec ? !!spec.single_line : SINGLE_LINE.has(field);
}

const HTML_FIELDS: ReadonlySet<string> = new Set(
  byName([...WRITE_TYPES, 'blog_post'], (f) => !!f.html).map((f) => f.name),
);

/** HTML fields (shown as text in the review). */
export function isHtmlField(field: AiDraftField, entityType?: string): boolean {
  const spec = entityType ? fieldOf(entityType, field) : undefined;
  return spec ? !!spec.html : HTML_FIELDS.has(field);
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
  options: {
    kind?: AiDraftKind;
    source?: Record<string, unknown> | null;
    entityType?: string;
  } = {},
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
    const limit = limitOf(field, kind, options.entityType);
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
