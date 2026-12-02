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

export type AiTask = NonNullable<AiGenerationCreate['task']>;
export type AiEntityType = NonNullable<AiGenerationCreate['entity_type']>;

/** The entity each task writes for (the server refuses another pairing). */
export const AI_TASK_ENTITY: Record<AiTask, AiEntityType> = {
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
export async function requestAiDraft(task: AiTask, payload: AiDraftRequest): Promise<AiGeneration> {
  const body: AiGenerationCreate = {
    task,
    entity_type: AI_TASK_ENTITY[task],
    entity_id: payload.entity_id,
    instructions: payload.instructions || null,
    human_facts: payload.human_facts || null,
    force: payload.force ?? false,
  };
  const { data } = await api.post<AiGeneration>('/admin/ai/generations', body);
  return data;
}

export function requestProductDraft(payload: AiDraftRequest): Promise<AiGeneration> {
  return requestAiDraft('product_sheet', payload);
}

export async function getAiGeneration(id: string): Promise<AiGeneration> {
  const { data } = await api.get<AiGeneration>(`/admin/ai/generations/${id}`);
  return data;
}

/** The open draft of an entity, if any (newest first). */
export async function findOpenDraft(
  entityType: AiEntityType,
  entityId: string,
): Promise<AiDraft | null> {
  const { data } = await api.get<{ items: AiDraft[] }>('/admin/ai/drafts', {
    params: { entity_type: entityType, entity_id: entityId, status: 'proposed', size: 1 },
  });
  const first = data.items[0];
  return first ? getAiDraft(first.id) : null;
}

export function findOpenProductDraft(productId: string): Promise<AiDraft | null> {
  return findOpenDraft('product', productId);
}

export async function getAiDraft(id: string): Promise<AiDraft> {
  const { data } = await api.get<AiDraft>(`/admin/ai/drafts/${id}`);
  return data;
}

/** Keep the fields given (final text; `null` = ignored). */
export async function acceptAiDraft(
  id: string,
  fields: Record<string, string | string[] | null>,
  force = false,
): Promise<AiDraft> {
  const { data } = await api.post<AiDraft>(`/admin/ai/drafts/${id}/accept`, { fields, force });
  return data;
}

export async function rejectAiDraft(id: string): Promise<AiDraft> {
  const { data } = await api.post<AiDraft>(`/admin/ai/drafts/${id}/reject`);
  return data;
}
