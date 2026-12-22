import { http } from '@/boot/api';

export interface SpecDefinition {
  id: string;
  key: string;
  label_fr: string;
  type: string;
  unit: string | null;
  /** Shop categories (ids) the spec applies to. */
  category_ids: string[];
  /** Supplier category keywords (Ingram, Icecat) it also applies to. */
  categories: string[];
  aliases: string[];
  is_active: boolean;
  created_at: string;
  updated_at: string;
  /** Translated label per language (R9 / T3): `{ en: { label_fr: 'Memory' } }`. */
  translations: Record<string, Record<string, unknown>>;
  translation_status: Record<string, string>;
}

export interface SpecDefinitionCreate {
  key: string;
  label_fr: string;
  type: string;
  unit?: string | null;
  category_ids: string[];
  categories: string[];
  aliases: string[];
  is_active?: boolean;
  translations?: Record<string, Record<string, unknown>>;
}

export type SpecDefinitionUpdate = Partial<Omit<SpecDefinitionCreate, 'key'>>;

export async function listSpecDefinitions(): Promise<SpecDefinition[]> {
  return http.list<SpecDefinition>('/admin/spec-definitions');
}

export async function createSpecDefinition(payload: SpecDefinitionCreate): Promise<SpecDefinition> {
  return http.post<SpecDefinition>('/admin/spec-definitions', payload);
}

export async function updateSpecDefinition(
  key: string,
  payload: SpecDefinitionUpdate,
): Promise<SpecDefinition> {
  return http.put<SpecDefinition>(`/admin/spec-definitions/${key}`, payload);
}

/** Soft-delete (sets is_active=false server-side). */
export async function deleteSpecDefinition(key: string): Promise<void> {
  await http.delete(`/admin/spec-definitions/${key}`);
}
