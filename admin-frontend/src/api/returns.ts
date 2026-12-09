import type { components } from '@app/api-types';
import type { StatusTone } from '@app/ui/statusTone';

import { api } from '@/boot/api';
import { labels } from '@/i18n/global';

/** Returns and withdrawals, back office (chantier « Retours », lot 3). */
export type ReturnStatus = components['schemas']['ReturnStatus'];
export type ReturnReason = components['schemas']['ReturnReason'];
export type ReturnCondition = components['schemas']['ReturnCondition'];
export type AdminReturnListItem = components['schemas']['AdminReturnListItem'];
export type AdminReturnDetail = components['schemas']['AdminReturnDetail'];
export type AdminReturnLine = components['schemas']['AdminReturnLine'];
export type AdminReturnPhoto = components['schemas']['AdminReturnPhoto'];
export type AdminReturnCounts = components['schemas']['AdminReturnCounts'];
export type ReceivedLineIn = components['schemas']['ReceivedLineIn'];

/** What the signed-in user may do on a return (`actions` of the detail). */
export type ReturnAction = 'accept' | 'reject' | 'receive' | 'close';

export const RETURN_STATUSES: readonly ReturnStatus[] = [
  'requested',
  'accepted',
  'rejected',
  'received',
  'refunded',
  'closed',
];
export const RETURN_REASONS: readonly ReturnReason[] = ['withdrawal', 'defect', 'wrong_item'];
export const RETURN_CONDITIONS: readonly ReturnCondition[] = ['resellable', 'damaged', 'defective'];

export interface ReturnFilters {
  status?: ReturnStatus | null;
  reason?: ReturnReason | null;
  search?: string | null;
  orderId?: string | null;
  skip?: number;
  limit?: number;
}

export async function listReturns(
  filters: ReturnFilters = {},
): Promise<components['schemas']['AdminReturnsPage']> {
  const params: Record<string, string | number> = {};
  if (filters.status) params.status = filters.status;
  if (filters.reason) params.reason = filters.reason;
  const search = filters.search?.trim();
  if (search) params.search = search;
  if (filters.orderId) params.order_id = filters.orderId;
  if (filters.skip) params.skip = filters.skip;
  if (filters.limit) params.limit = filters.limit;
  const { data } = await api.get<components['schemas']['AdminReturnsPage']>('/admin/returns', {
    params,
  });
  return data;
}

/** The work queues (menu badge): returns to decide, parcels to receive. */
export async function countReturns(): Promise<AdminReturnCounts> {
  const { data } = await api.get<AdminReturnCounts>('/admin/returns/count');
  return data;
}

export async function getReturn(id: string): Promise<AdminReturnDetail> {
  const { data } = await api.get<AdminReturnDetail>(`/admin/returns/${id}`);
  return data;
}

export async function acceptReturn(id: string, message: string | null): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/accept`, {
    message: message?.trim() || null,
  });
  return data;
}

export async function rejectReturn(id: string, reason: string): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/reject`, {
    reason: reason.trim(),
  });
  return data;
}

export async function receiveReturn(
  id: string,
  lines: ReceivedLineIn[],
): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/receive`, { lines });
  return data;
}

export async function closeReturn(id: string, note: string | null): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/close`, {
    note: note?.trim() || null,
  });
  return data;
}

export async function updateReturnNote(
  id: string,
  staffNote: string | null,
): Promise<AdminReturnDetail> {
  const { data } = await api.patch<AdminReturnDetail>(`/admin/returns/${id}`, {
    staff_note: staffNote?.trim() || null,
  });
  return data;
}

/** One photo of the return, as a blob (the route needs the staff token). */
export async function fetchReturnPhoto(returnId: string, photoId: string): Promise<Blob> {
  const { data } = await api.get<Blob>(`/admin/returns/${returnId}/photos/${photoId}`, {
    responseType: 'blob',
  });
  return data;
}

const STATUS_LABELS: Record<ReturnStatus, string> = labels({
  requested: 'returns.status.requested',
  accepted: 'returns.status.accepted',
  rejected: 'returns.status.rejected',
  received: 'returns.status.received',
  refunded: 'returns.status.refunded',
  closed: 'returns.status.closed',
});

const REASON_LABELS: Record<ReturnReason, string> = labels({
  withdrawal: 'returns.reason.withdrawal',
  defect: 'returns.reason.defect',
  wrong_item: 'returns.reason.wrong_item',
});

const CONDITION_LABELS: Record<ReturnCondition, string> = labels({
  resellable: 'returns.condition.resellable',
  damaged: 'returns.condition.damaged',
  defective: 'returns.condition.defective',
});

export function returnStatusLabel(status: string): string {
  return STATUS_LABELS[status as ReturnStatus] ?? status;
}

export function returnReasonLabel(reason: string): string {
  return REASON_LABELS[reason as ReturnReason] ?? reason;
}

export function returnConditionLabel(condition: string): string {
  return CONDITION_LABELS[condition as ReturnCondition] ?? condition;
}

export function returnStatusTone(status: string): StatusTone {
  // `requested` waits for the customer service, `accepted` for the parcel.
  if (status === 'requested') return 'danger';
  if (status === 'accepted') return 'warn';
  if (status === 'received' || status === 'refunded') return 'ok';
  return 'neutral';
}
