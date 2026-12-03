import { api } from '@/boot/api';
import type { components } from '@app/api-types';

/** AI writing (module « ai_writing »): drafts a human reviews (lot 1:
 * product sheets; lot 2: brand sheets and « Notre sélection » hooks). */
export type AiEstimate = components['schemas']['AiEstimate'];
export type AiGeneration = components['schemas']['GenerationPublic'];
export type AiDraft = components['schemas']['DraftPublic'];
export type AiDraftWarning = components['schemas']['DraftWarning'];
export type AiGenerationCreate = components['schemas']['GenerationCreate'];

/** Generation states the admin keeps polling. */
export const AI_OPEN_STATUSES = new Set(['queued', 'running']);

export async function getAiEstimate(): Promise<AiEstimate> {
  const { data } = await api.get<AiEstimate>('/admin/ai/estimate');
  return data;
}

/** The journal's task names (lots 1-5; lot 6: plain strings on the API). */
export type AiTask =
  'product_sheet' | 'brand_sheet' | 'brand_highlight' | 'translate' | 'blog_assist';
/** A content type of the AI help (`GET /admin/ai/content-types`). */
export type AiEntityType = string;

/** The writing tasks (in the shop's language) and the entity each writes
 * for (the server refuses another pairing). A translation (`translate`,
 * lot 4) is about any translatable entity: see `requestAiTranslation`. */
export type AiWriteTask = Exclude<AiTask, 'translate' | 'blog_assist'>;
export const AI_TASK_ENTITY: Record<AiWriteTask, AiEntityType> = {
  product_sheet: 'product',
  brand_sheet: 'brand',
  brand_highlight: 'brand_highlight',
};

export interface AiDraftRequest {
  entity_id: string;
  instructions?: string | null;
  human_facts?: string | null;
  force?: boolean;
}

/** Ask for a draft: it is written in the background (poll the generation). */
export async function requestAiDraft(
  task: AiWriteTask,
  payload: AiDraftRequest,
): Promise<AiGeneration> {
  const body: AiGenerationCreate = {
    task,
    entity_type: AI_TASK_ENTITY[task],
    entity_id: payload.entity_id,
    mode: 'fill',
    instructions: payload.instructions || null,
    human_facts: payload.human_facts || null,
    force: payload.force ?? false,
  };
  const { data } = await api.post<AiGeneration>('/admin/ai/generations', body);
  return data;
}

/** Ask for the translation of an entity's accepted texts (effort low; by
 * default into the first offered language after the shop's). */
export async function requestAiTranslation(
  entityType: AiEntityType,
  entityId: string,
  options: { lang?: string | null; instructions?: string | null } = {},
): Promise<AiGeneration> {
  const body: AiGenerationCreate = {
    task: 'translate',
    entity_type: entityType,
    entity_id: entityId,
    mode: 'fill',
    lang: options.lang || null,
    instructions: options.instructions || null,
    force: false,
  };
  const { data } = await api.post<AiGeneration>('/admin/ai/generations', body);
  return data;
}

/* ── Lot 6: the shared base (one button, one panel, every content type) ── */

export type AiContentType = components['schemas']['ContentType'];
export type AiContentField = components['schemas']['ContentTypeField'];
export type AiPreview = components['schemas']['AiPreview'];
export type AiAdvice = components['schemas']['AdviceResult'];
export type AiAdviceSuggestion = components['schemas']['AdviceSuggestion'];
export type AiAssistMode = 'fill' | 'advise';

/** What the AI help offers on each content type, for the current user. */
export async function getAiContentTypes(): Promise<AiContentType[]> {
  const { data } = await api.get<AiContentType[]>('/admin/ai/content-types');
  return data;
}

/** Ask for a fill or an advice (the generic payload of lot 6). */
export async function requestAiAssist(body: AiGenerationCreate): Promise<AiGeneration> {
  const { data } = await api.post<AiGeneration>('/admin/ai/generations', body);
  return data;
}

/** The facts the model would see and what it would cost: no call, no journal. */
export async function previewAiAssist(body: AiGenerationCreate): Promise<AiPreview> {
  const { data } = await api.post<AiPreview>('/admin/ai/preview', body);
  return data;
}

export async function getAiGeneration(id: string): Promise<AiGeneration> {
  const { data } = await api.get<AiGeneration>(`/admin/ai/generations/${id}`);
  return data;
}

/** The open draft of an entity, if any (newest first): a writing draft
 * (`write`, the shop's language) or a translation (`translate`). */
export async function findOpenDraft(
  entityType: AiEntityType,
  entityId: string,
  kind: AiDraftKind = 'write',
): Promise<AiDraft | null> {
  const { data } = await api.get<{ items: AiDraft[] }>('/admin/ai/drafts', {
    params: { entity_type: entityType, entity_id: entityId, status: 'proposed', kind, size: 1 },
  });
  const first = data.items[0];
  return first ? getAiDraft(first.id) : null;
}

export type AiDraftKind = 'write' | 'translate';

export async function getAiDraft(id: string): Promise<AiDraft> {
  const { data } = await api.get<AiDraft>(`/admin/ai/drafts/${id}`);
  return data;
}

/** Keep the fields given (final text; `null` = ignored). `translate`: once
 * accepted, queue the translation of the entity (a writing draft only; the
 * answer then carries `translation_generation_id` or `translation_error`). */
export async function acceptAiDraft(
  id: string,
  fields: Record<string, string | string[] | null>,
  force = false,
  translate = false,
): Promise<AiDraft> {
  const { data } = await api.post<AiDraft>(`/admin/ai/drafts/${id}/accept`, {
    fields,
    force,
    translate,
  });
  return data;
}

export async function rejectAiDraft(id: string): Promise<AiDraft> {
  const { data } = await api.post<AiDraft>(`/admin/ai/drafts/${id}/reject`);
  return data;
}

/* ── Lot 3: the review queue, catalogue batches and costs ─────────────── */

export type AiDraftPage = components['schemas']['DraftPage'];
export type AiBatch = components['schemas']['BatchPublic'];
export type AiBatchDetail = components['schemas']['BatchDetail'];
export type AiBatchItem = components['schemas']['BatchItem'];
export type AiBatchEstimate = components['schemas']['BatchEstimate'];
export type AiBatchCreated = components['schemas']['BatchCreated'];
export type AiBatchSelection = components['schemas']['BatchSelection'];
export type AiBatchPage = components['schemas']['BatchPage'];
export type AiUsage = components['schemas']['AiUsage'];
export type AiContentFilter = NonNullable<AiBatchSelection['filters']>[number];

/** Content filters shared by the product list and a batch selection. */
export const AI_CONTENT_FILTERS: AiContentFilter[] = [
  'ai_draft',
  'no_long_text',
  'raw_title',
  'no_icecat',
];

/** Batch states still moving (the « Lots » tab keeps refreshing them). */
export const AI_OPEN_BATCH_STATUSES = new Set(['building', 'submitted']);

export interface AiDraftFilters {
  status?: string;
  task?: string | null;
  brand_id?: string | null;
  category_id?: string | null;
  /** A checker code, or `blocking`. */
  warning?: string | null;
  kind?: AiDraftKind | null;
  entity_type?: AiEntityType | null;
  batch_id?: string | null;
  oldest_first?: boolean;
  page?: number;
  size?: number;
}

/** The review queue (drop the empty filters: the server reads « » as a value). */
export async function listAiDrafts(filters: AiDraftFilters = {}): Promise<AiDraftPage> {
  const params: Record<string, string | number | boolean> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value !== null && value !== undefined && value !== '') params[key] = value;
  }
  const { data } = await api.get<AiDraftPage>('/admin/ai/drafts', { params });
  return data;
}

/** How many drafts wait for review (the menu counter). */
export async function countPendingDrafts(): Promise<number> {
  const page = await listAiDrafts({ status: 'proposed', size: 1 });
  return page.total;
}

/** Which of `ids` have a draft waiting (the list badges). */
export async function pendingAiEntities(
  ids: string[],
  entityType: AiEntityType = 'product',
): Promise<Set<string>> {
  if (!ids.length) return new Set();
  // Repeated `entity_id=…`: the API client has no parameter serializer.
  const params = new URLSearchParams({ entity_type: entityType });
  for (const id of ids.slice(0, 200)) params.append('entity_id', id);
  const { data } = await api.get<string[]>('/admin/ai/pending', { params });
  return new Set(data);
}

export type AiBatchTask = 'product_sheet' | 'translate';

/** Estimate (`dryRun`) or send a catalogue batch: product sheets, or
 * translations (`selection.entity_type` / `entity_ids`). */
export async function postAiBatch(
  selection: AiBatchSelection,
  dryRun: boolean,
  task: AiBatchTask = 'product_sheet',
): Promise<AiBatchCreated> {
  const { data } = await api.post<AiBatchCreated>('/admin/ai/batches', {
    task,
    selection,
    dry_run: dryRun,
  });
  return data;
}

export async function listAiBatches(page = 1, size = 20): Promise<AiBatchPage> {
  const { data } = await api.get<AiBatchPage>('/admin/ai/batches', { params: { page, size } });
  return data;
}

export async function getAiBatch(id: string): Promise<AiBatchDetail> {
  const { data } = await api.get<AiBatchDetail>(`/admin/ai/batches/${id}`);
  return data;
}

export async function cancelAiBatch(id: string): Promise<AiBatch> {
  const { data } = await api.post<AiBatch>(`/admin/ai/batches/${id}/cancel`);
  return data;
}

/** A new batch with the failed, expired and canceled items of `id`. */
export async function resubmitAiBatch(id: string): Promise<AiBatchCreated> {
  const { data } = await api.post<AiBatchCreated>(`/admin/ai/batches/${id}/resubmit-failed`);
  return data;
}

export async function getAiUsage(): Promise<AiUsage> {
  const { data } = await api.get<AiUsage>('/admin/ai/usage');
  return data;
}

/* ── Lot 4: translations ──────────────────────────────────────────────── */

export type AiTranslationTodo = components['schemas']['TranslationTodo'];
export type AiTranslationTodoPage = components['schemas']['TranslationTodoPage'];
export type AiTranslatableType = 'product' | 'brand' | 'brand_highlight' | 'blog_post';
export const AI_TRANSLATABLE_TYPES: AiTranslatableType[] = [
  'product',
  'brand',
  'brand_highlight',
  'blog_post',
];

export interface AiTranslationFilters {
  entity_type?: AiTranslatableType | null;
  status?: 'missing' | 'stale' | null;
  lang?: string | null;
  q?: string | null;
  page?: number;
  size?: number;
}

/** What is left to translate (missing or stale), with the counts by type. */
export async function listAiTranslations(
  filters: AiTranslationFilters = {},
): Promise<AiTranslationTodoPage> {
  const params: Record<string, string | number> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value !== null && value !== undefined && value !== '') params[key] = value;
  }
  const { data } = await api.get<AiTranslationTodoPage>('/admin/ai/translations', { params });
  return data;
}

/* ── Lot 5: the blog « Conseils » assist (editorial roles) ────────────── */

export type BlogAssistRequest = components['schemas']['BlogAssistRequest'];
export type BlogAssistMode = BlogAssistRequest['mode'];
export type BlogAssistTexts = components['schemas']['BlogAssistTexts'];
export type BlogAssistResult = components['schemas']['BlogAssistResult'];
export type BlogSuggestion = components['schemas']['BlogSuggestion'];
