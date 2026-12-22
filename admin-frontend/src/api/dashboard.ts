import type { components } from '@app/api-types';

import { http } from '@/boot/api';

/** `GET /admin/dashboard` — files d'attente et activité récente. */
export type AdminDashboard = components['schemas']['AdminDashboard'];
export type DashboardTodo = components['schemas']['DashboardTodo'];

export async function getDashboard(): Promise<AdminDashboard> {
  return http.get<AdminDashboard>('/admin/dashboard');
}

/** `GET /admin/setup-checklist` — ce qui manque avant la première commande. */
export type SetupChecklist = components['schemas']['SetupChecklist'];
export type SetupChecklistItem = components['schemas']['SetupChecklistItem'];

export async function getSetupChecklist(): Promise<SetupChecklist> {
  return http.get<SetupChecklist>('/admin/setup-checklist');
}

/** `POST /admin/setup-checklist/{key}/confirm` — « c'est voulu », pour les valeurs actuelles. */
export async function confirmSetupItem(key: string): Promise<SetupChecklist> {
  return http.post<SetupChecklist>(`/admin/setup-checklist/${key}/confirm`);
}
