/**
 * The AI help of any content type (lot 6): the pure logic behind
 * `useAiAssist`, `AiAssistButton.vue` and `AiAssistPanel.vue` (tested
 * without mounting; no `@/` import here, the root vitest maps `@` to the
 * storefront).
 *
 * A content type is described by the server (`GET /admin/ai/content-types`):
 * the modes the current user may ask for (`fill`: a draft reviewed field by
 * field; `advise`: suggestions that only go back to the form), its fields,
 * whether its translation can be asked for.
 */

/** Wait between two reads of a running generation, and how many reads. */
export const AI_POLL_MS = 2000;
export const AI_POLL_MAX = 150; // 5 minutes

/** A generation still being written. */
export const AI_RUNNING = new Set(['queued', 'running']);

export type AiMode = 'fill' | 'advise';

/** What the button and the panel read of a content type's descriptor. */
export interface AssistDescriptor {
  entity_type: string;
  modes: readonly string[];
  advice_kinds?: readonly string[];
  translatable?: boolean;
  can_request: boolean;
  can_accept?: boolean;
}

export interface GenerationLike {
  id: string;
  status: string;
}

/**
 * Read a generation until it is no longer running (at most `max` reads,
 * `ms` apart). `null` when `stale()` says the request was superseded
 * (another request, a reset, the component gone).
 */
export async function pollGeneration<G extends GenerationLike>(
  start: G,
  read: (id: string) => Promise<G>,
  stale: () => boolean,
  options: { ms?: number; max?: number; sleep?: (ms: number) => Promise<void> } = {},
): Promise<G | null> {
  const ms = options.ms ?? AI_POLL_MS;
  const max = options.max ?? AI_POLL_MAX;
  const sleep = options.sleep ?? ((wait: number) => new Promise<void>((r) => setTimeout(r, wait)));
  let generation = start;
  for (let i = 0; i < max && AI_RUNNING.has(generation.status); i += 1) {
    await sleep(ms);
    if (stale()) return null;
    generation = await read(generation.id);
  }
  return generation;
}

/**
 * The i18n key of « too little to write from » for a content type: its own
 * (`ai.insufficient.<type>`) when the file has one, else the default.
 */
export function insufficientKey(entityType: string, has: (key: string) => boolean): string {
  const own = `ai.insufficient.${entityType}`;
  return has(own) ? own : 'ai.insufficient.default';
}

export type ButtonState = 'hidden' | 'disabled' | 'ready';

/**
 * Whether the AI button of a form shows: hidden when the module is off,
 * the type unknown to the server (`null`) or nothing is allowed to this
 * user for `mode`; disabled while the entity is not saved yet (the help
 * reads the saved record). `undefined`: the descriptors are not loaded
 * (yet, or the call failed): the button shows as before lot 6 and the
 * server answers for the rights.
 */
export function aiButtonState(
  descriptor: AssistDescriptor | null | undefined,
  options: { moduleOn: boolean; entityId?: string | null | undefined; mode?: AiMode },
): ButtonState {
  if (!options.moduleOn || descriptor === null) return 'hidden';
  const mode = options.mode ?? 'fill';
  if (descriptor) {
    if (!descriptor.can_request || !descriptor.modes.includes(mode)) return 'hidden';
    if (mode === 'advise' && !descriptor.advice_kinds?.length) return 'hidden';
  }
  return options.entityId ? 'ready' : 'disabled';
}

/** A trimmed text, or `null` when empty (the server reads `null` as none). */
export function textOrNull(value: string | null | undefined): string | null {
  const text = (value ?? '').trim();
  return text ? text : null;
}

export interface FillOptions {
  instructions?: string | null;
  humanFacts?: string | null;
  force?: boolean;
  /** Ask for these fields only (all of the type's when absent). */
  fields?: readonly string[] | null;
  /** The media library images to read (an alternative text from an image). */
  imageIds?: readonly string[] | null | undefined;
}

export interface AdviseOptions {
  kind: string;
  /** The brief (an outline) or any instruction. */
  instructions?: string | null;
  /** Short labelled context (`audience`, `kind`…); empty values dropped. */
  context?: Record<string, string | null | undefined>;
  /** The texts as the form holds them (not saved yet). */
  texts?: Record<string, string>;
  lang?: string | null;
  /** The media library images to read (an advice on images). */
  imageIds?: readonly string[] | null | undefined;
}

/** `image_ids` when some are given (absent otherwise: the server picks). */
function imageIdsOf(ids: readonly string[] | null | undefined) {
  return ids?.length ? { image_ids: [...new Set(ids)] } : {};
}

/** The body of `POST /admin/ai/generations` for a fill (lot 6 payload; the
 * server reads it as the type's own task). */
export function fillBody(entityType: string, entityId: string, options: FillOptions = {}) {
  return {
    entity_type: entityType,
    entity_id: entityId,
    mode: 'fill' as const,
    instructions: options.instructions || null,
    human_facts: options.humanFacts || null,
    force: options.force ?? false,
    ...(options.fields?.length ? { fields: [...options.fields] } : {}),
    ...imageIdsOf(options.imageIds),
  };
}

/** The panel's inputs a new proposal is asked with. */
export interface RegenerateInputs {
  instructions: string;
  humanFacts: string;
}

/**
 * « Régénérer » from a review: the instructions (and facts) as the review
 * now holds them, else the panel's. The panel takes them, so that it shows
 * what was last asked and a later proposal starts from it.
 */
export function takeRegenerate(
  inputs: RegenerateInputs,
  instructions?: string,
  humanFacts?: string,
): RegenerateInputs {
  if (instructions !== undefined) inputs.instructions = instructions;
  if (humanFacts !== undefined) inputs.humanFacts = humanFacts;
  return { instructions: inputs.instructions, humanFacts: inputs.humanFacts };
}

/** The body of `POST /admin/ai/generations` for an advice. */
export function adviseBody(entityType: string, entityId: string, options: AdviseOptions) {
  const context: Record<string, string> = {};
  for (const [key, value] of Object.entries(options.context ?? {})) {
    const text = textOrNull(value);
    if (text) context[key] = text;
  }
  return {
    entity_type: entityType,
    entity_id: entityId,
    mode: 'advise' as const,
    advice_kind: options.kind,
    instructions: textOrNull(options.instructions),
    context,
    texts: { ...(options.texts ?? {}) },
    lang: options.lang ?? null,
    force: false,
    ...imageIdsOf(options.imageIds),
  };
}

/** The fact lines of a preview, grouped as the panel lists them. */
export interface FactLineLike {
  id: string;
  label: string;
  value: string;
}

export function factText(line: FactLineLike): string {
  return line.label ? `${line.label} : ${line.value}` : line.value;
}

/** A warning of the checker on an advice: on a proposed field, or on
 * suggestion `n` (`suggestion:n`), or on the whole sheet (`_sheet`). */
export interface AdviceWarning {
  field: string;
  code: string;
  blocking: boolean;
  detail?: string | null;
}

/** The warnings of a proposed field, or of suggestion `n` (`suggestion:n`). */
export function warningsFor(
  warnings: readonly AdviceWarning[],
  field: string | number,
): AdviceWarning[] {
  const key = typeof field === 'number' ? `suggestion:${field}` : field;
  return warnings.filter((w) => w.field === key);
}

/** Chip tone of a warning: red when blocking, orange otherwise. */
export function warningTone(warning: AdviceWarning): 'danger' | 'warn' {
  return warning.blocking ? 'danger' : 'warn';
}

/** The proposed fields of an advice, in the type's order (unknown keys and
 * empty texts dropped). */
export function proposedIn(
  order: readonly string[],
  fields: Record<string, string> | null | undefined,
): string[] {
  return order.filter((field) => !!fields?.[field]?.trim());
}

/** The AI help of one field (a rich text or a plain input): the entity it
 * belongs to, the field, the language the field is in. */
export interface AiFieldTarget {
  entityType: string;
  entityId: string | null | undefined;
  field: string;
  /** The field's language; absent: the shop's own. */
  lang?: string | null;
}

/**
 * Whether a field shows its own AI button: only on the text in the shop's
 * language (`sourceLang`): the AI writes the source text, a translation is
 * asked for from the form's own button.
 */
export function fieldAiTarget(
  target: AiFieldTarget | null | undefined,
  sourceLang: string,
): AiFieldTarget | null {
  if (!target || !target.entityType || !target.field) return null;
  if (target.lang && target.lang !== sourceLang) return null;
  return target;
}

/**
 * Whether an open draft is one a field's own button may review (lot 6):
 * every field it holds is among `fields`. A draft holding other fields is
 * reviewed from the form's own button, which shows them all; reviewed from
 * one field, the others would be saved by the server and left stale in the
 * form. No `fields` (the form's button): every draft.
 */
export function draftWithin(
  draft: { fields: Record<string, unknown> } | null | undefined,
  fields: readonly string[] | null | undefined,
): boolean {
  if (!draft) return true;
  if (!fields?.length) return true;
  return Object.keys(draft.fields).every((name) => fields.includes(name));
}

/** Whether one of the open drafts holds a field outside `fields`: a new
 * request limited to `fields` would replace it unreviewed (one open draft
 * per entity, language and kind), so the server refuses it
 * (`ai.draft.other_pending`) and the button says why first. */
export function otherDraftWaiting(
  drafts: readonly ({ fields: Record<string, unknown> } | null | undefined)[],
  fields: readonly string[],
): boolean {
  return drafts.some((draft) => !!draft && !draftWithin(draft, fields));
}

/** The texts an accept kept (ignored fields, `null`, dropped; lists joined
 * one per line). */
export function keptTexts(
  fields: Record<string, string | readonly string[] | null>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [name, value] of Object.entries(fields)) {
    if (value === null || value === undefined) continue;
    out[name] = typeof value === 'string' ? value : value.join('\n');
  }
  return out;
}

/** `text` with the first `original` replaced (a proofreading suggestion);
 * `null` when the passage is no longer there. */
export function replaceOnce(text: string, original: string, replacement: string): string | null {
  if (!original) return null;
  const at = text.indexOf(original);
  if (at < 0) return null;
  return text.slice(0, at) + replacement + text.slice(at + original.length);
}

// -- images (lot 6, step 3) ----------------------------------------------

/** The image action « write the alternative text » (a draft, or an advice
 * to copy when the user cannot accept one). */
export const IMAGE_ALT_ACTION = 'alt';

/** How many images an image action reads at most (as the server caps it:
 * one for an alternative text or a check, six for an advice). */
export function imageLimit(action: string): number {
  return action === IMAGE_ALT_ACTION || action === 'image_check' ? 1 : 6;
}

/** The actions of the images tab: the alternative text as a draft first
 * (when allowed), then the type's image advice kinds. */
export function imageActions(
  descriptor: { image_alt?: boolean; image_kinds?: readonly string[] } | null | undefined,
): string[] {
  const list: string[] = [];
  if (descriptor?.image_alt) list.push(IMAGE_ALT_ACTION);
  for (const kind of descriptor?.image_kinds ?? []) {
    if (!list.includes(kind)) list.push(kind);
  }
  return list;
}

/** Toggle `id` in a selection limited to `most` images: a single choice
 * replaces the previous one, otherwise the oldest goes when full. */
export function toggleImage(selected: readonly string[], id: string, most: number): string[] {
  if (selected.includes(id)) return selected.filter((x) => x !== id);
  if (most <= 1) return [id];
  return [...selected, id].slice(-most);
}

/** The warnings about the images as a whole (`_images`) or about one
 * image (`image:<id>`), not about a suggestion or a field. */
export function imageWarnings(warnings: readonly AdviceWarning[]): AdviceWarning[] {
  return warnings.filter((w) => w.field === '_images' || w.field.startsWith('image:'));
}
