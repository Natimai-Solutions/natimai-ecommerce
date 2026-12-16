import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type AdminPack = components['schemas']['AdminPack'];
export type PackWrite = components['schemas']['PackWrite'];
export type PackProductChoice = components['schemas']['PackProductChoice'];

/** Every configuration (lot D1), published or not. */
export async function listPacks(): Promise<AdminPack[]> {
  return http.get<AdminPack[]>('/admin/packs');
}

export async function savePack(body: PackWrite, id?: string): Promise<AdminPack> {
  return http.save<AdminPack>('/admin/packs', body, id);
}

export async function deletePack(id: string): Promise<void> {
  await http.delete(`/admin/packs/${id}`);
}

/** Products to add to a configuration, variants included (with their
 * parent's name and option values). */
export async function searchPackProducts(search: string): Promise<PackProductChoice[]> {
  return http.get<PackProductChoice[]>('/admin/packs/products', {
    params: { search, limit: 20 },
  });
}
