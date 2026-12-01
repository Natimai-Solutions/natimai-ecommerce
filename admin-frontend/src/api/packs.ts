import { api } from '@/boot/api';
import type { components } from '@app/api-types';

export type AdminPack = components['schemas']['AdminPack'];
export type PackWrite = components['schemas']['PackWrite'];
export type PackProductChoice = components['schemas']['PackProductChoice'];

/** Every configuration (lot D1), published or not. */
export async function listPacks(): Promise<AdminPack[]> {
  const { data } = await api.get<AdminPack[]>('/admin/packs');
  return data;
}

export async function savePack(body: PackWrite, id?: string): Promise<AdminPack> {
  const { data } = id
    ? await api.put<AdminPack>(`/admin/packs/${id}`, body)
    : await api.post<AdminPack>('/admin/packs', body);
  return data;
}

export async function deletePack(id: string): Promise<void> {
  await api.delete(`/admin/packs/${id}`);
}

/** Products to add to a configuration, variants included (with their
 * parent's name and option values). */
export async function searchPackProducts(search: string): Promise<PackProductChoice[]> {
  const { data } = await api.get<PackProductChoice[]>('/admin/packs/products', {
    params: { search, limit: 20 },
  });
  return data;
}
