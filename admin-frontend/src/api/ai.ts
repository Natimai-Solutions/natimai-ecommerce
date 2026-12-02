import { api } from '@/boot/api';
import type { components } from '@app/api-types';

/** AI writing, lot 1 (module « ai_writing »): drafts a human reviews. */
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

export async function requestProductDraft(payload: {
  entity_id: string;
  instructions?: string | null;
  human_facts?: string | null;
  force?: boolean;
}): Promise<AiGeneration> {
  const body: AiGenerationCreate = {
    task: 'product_sheet',
    entity_type: 'product',
    entity_id: payload.entity_id,
    instructions: payload.instructions || null,
    human_facts: payload.human_facts || null,
    force: payload.force ?? false,
  };
  const { data } = await api.post<AiGeneration>('/admin/ai/generations', body);
  return data;
}

export async function getAiGeneration(id: string): Promise<AiGeneration> {
  const { data } = await api.get<AiGeneration>(`/admin/ai/generations/${id}`);
  return data;
}

/** The open draft of a product, if any (newest first). */
export async function findOpenProductDraft(productId: string): Promise<AiDraft | null> {
  const { data } = await api.get<{ items: AiDraft[] }>('/admin/ai/drafts', {
    params: { entity_type: 'product', entity_id: productId, status: 'proposed', size: 1 },
  });
  const first = data.items[0];
  return first ? getAiDraft(first.id) : null;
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
