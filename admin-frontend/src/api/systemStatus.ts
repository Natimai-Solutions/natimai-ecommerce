import type { components } from '@app/api-types';
import { http } from '@/boot/api';

export type SystemStatus = components['schemas']['SystemStatus'];
export type TaskRun = components['schemas']['TaskRunPublic'];
export type AbandonedDelivery = components['schemas']['AbandonedDelivery'];

/** Hand an abandoned delivery to the workers again. */
export async function replayAbandonedDelivery(id: string): Promise<void> {
  await http.post(`/admin/system-status/abandoned/${id}/replay`);
}

/** Give an event the poller gave up on back to it. */
export async function replayFailedEvent(id: string): Promise<void> {
  await http.post(`/admin/system-status/failed-events/${id}/replay`);
}

/** Close an event that is not to be processed any more. */
export async function dismissFailedEvent(id: string): Promise<void> {
  await http.post(`/admin/system-status/failed-events/${id}/dismiss`);
}

/** « État du système » : tasks, outbox, e-mails, currency rates. */
export async function getSystemStatus(): Promise<SystemStatus> {
  return http.get<SystemStatus>('/admin/system-status');
}
