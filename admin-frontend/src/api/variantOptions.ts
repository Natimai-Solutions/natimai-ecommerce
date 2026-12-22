import type { Page } from '@app/api-client';
import { http } from '@/boot/api';

type Translations = Record<string, Record<string, unknown>>;

/** A value of an option (« Noir »), with its swatch for a colour. */
export interface VariantOptionValue {
  id: string;
  value: string;
  position: number;
  swatch?: string | null;
  translations?: Translations;
  /** Variants (retired ones included) that carry it. */
  usage: number;
  translation_status: Record<string, string>;
}

/** An option of the referential (« Couleur ») with its values, in order. */
export interface VariantOption {
  id: string;
  name: string;
  position: number;
  is_color: boolean;
  translations?: Translations;
  values: VariantOptionValue[];
  usage: number;
  translation_status: Record<string, string>;
}

interface VariantOptionMergeResult {
  target: VariantOption;
  rewritten_variants: number;
}

const BASE = '/admin/variant-options';

export async function listVariantOptions(): Promise<VariantOption[]> {
  return http.list<VariantOption>(BASE);
}

export async function createVariantOption(payload: {
  name: string;
  is_color?: boolean;
  translations?: Translations;
}): Promise<VariantOption> {
  return http.post<VariantOption>(BASE, payload);
}

export async function updateVariantOption(
  id: string,
  payload: { name?: string; is_color?: boolean; translations?: Translations },
): Promise<VariantOption> {
  return http.patch<VariantOption>(`${BASE}/${id}`, payload);
}

export async function orderVariantOptions(ids: string[]): Promise<VariantOption[]> {
  const page = await http.put<Page<VariantOption>>(`${BASE}/order`, { ids });
  return page.data;
}

export async function deleteVariantOption(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** Merge ``id`` into ``targetId``: the variants follow, ``id`` goes away. */
export async function mergeVariantOption(
  id: string,
  targetId: string,
): Promise<VariantOptionMergeResult> {
  return http.post<VariantOptionMergeResult>(`${BASE}/${id}/merge`, {
    target_id: targetId,
  });
}

export async function createVariantOptionValue(
  optionId: string,
  payload: { value: string; swatch?: string | null; translations?: Translations },
): Promise<VariantOption> {
  return http.post<VariantOption>(`${BASE}/${optionId}/values`, payload);
}

export async function updateVariantOptionValue(
  optionId: string,
  valueId: string,
  payload: { value?: string; swatch?: string | null; translations?: Translations },
): Promise<VariantOption> {
  return http.patch<VariantOption>(`${BASE}/${optionId}/values/${valueId}`, payload);
}

export async function orderVariantOptionValues(
  optionId: string,
  ids: string[],
): Promise<VariantOption> {
  return http.put<VariantOption>(`${BASE}/${optionId}/values/order`, { ids });
}

export async function deleteVariantOptionValue(optionId: string, valueId: string): Promise<void> {
  await http.delete(`${BASE}/${optionId}/values/${valueId}`);
}

export async function mergeVariantOptionValue(
  optionId: string,
  valueId: string,
  targetId: string,
): Promise<VariantOption> {
  return http.post<VariantOption>(`${BASE}/${optionId}/values/${valueId}/merge`, {
    target_id: targetId,
  });
}

/** Ids with the one at ``index`` moved by ``step`` (−1 up, +1 down). */
export function moved<T extends { id: string }>(rows: T[], index: number, step: number): string[] {
  const ids = rows.map((r) => r.id);
  const to = index + step;
  if (to < 0 || to >= ids.length) return ids;
  [ids[index], ids[to]] = [ids[to]!, ids[index]!];
  return ids;
}
