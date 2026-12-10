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
export type AdminRefundProposal = components['schemas']['AdminRefundProposal'];
export type AdminReturnRefund = components['schemas']['AdminReturnRefund'];
export type ReturnRefundIn = components['schemas']['ReturnRefundIn'];
export type ReturnIban = components['schemas']['ReturnIbanOut'];

/** What the signed-in user may do on a return (`actions` of the detail). */
export type ReturnAction =
  | 'accept'
  | 'reject'
  | 'receive'
  | 'close'
  | 'refund'
  | 'retry_refund'
  | 'confirm_refund'
  | 'confirm_transfer'
  | 'mark_refund_failed'
  | 'reveal_iban';

export const RETURN_STATUSES: readonly ReturnStatus[] = [
  'requested',
  'accepted',
  'rejected',
  'received',
  'refund_pending',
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

/** What refunding the received return would give (lines, fees, payments,
 *  blockers as error codes); read only, accountant or administrator. */
export async function getRefundProposal(id: string): Promise<AdminRefundProposal> {
  const { data } = await api.get<AdminRefundProposal>(`/admin/returns/${id}/refund-proposal`);
  return data;
}

/** Refund the received return; answers the detail even when a provider failed. */
export async function refundReturn(id: string, body: ReturnRefundIn): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/refund`, body);
  return data;
}

/** How a retry gives the outstanding amount back: the order's payments
 *  again, or the customer's wallet (a card that can no longer be refunded). */
export type RetryRefundMethod = components['schemas']['RetryRefundIn']['method'];

/** Refund again what failed (only the outstanding amount). */
export async function retryReturnRefund(
  id: string,
  method: RetryRefundMethod = 'original',
): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/refunds/retry`, {
    method,
  });
  return data;
}

/** A pending refund that never happened (checked at the provider or the
 *  bank): failed, its amount outstanding again. */
export async function markReturnRefundFailed(
  id: string,
  refundId: string,
): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(
    `/admin/returns/${id}/refunds/${refundId}/mark-failed`,
  );
  return data;
}

/** The refunds the provider left pending were done in its back office. */
export async function confirmReturnRefunds(id: string): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(`/admin/returns/${id}/refunds/confirm`);
  return data;
}

/** The team made the transfer: the credit note follows, the IBAN is erased. */
export async function confirmReturnTransfer(
  id: string,
  transferReference: string | null,
): Promise<AdminReturnDetail> {
  const { data } = await api.post<AdminReturnDetail>(
    `/admin/returns/${id}/refunds/confirm-transfer`,
    { transfer_reference: transferReference?.trim() || null },
  );
  return data;
}

/** The customer's IBAN in clear, to make the transfer (each reading is audited). */
export async function revealReturnIban(id: string): Promise<ReturnIban> {
  const { data } = await api.get<ReturnIban>(`/admin/returns/${id}/iban`);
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
  refund_pending: 'returns.status.refund_pending',
  refunded: 'returns.status.refunded',
  closed: 'returns.status.closed',
});

const REASON_LABELS: Record<ReturnReason, string> = labels({
  withdrawal: 'returns.reason.withdrawal',
  defect: 'returns.reason.defect',
  wrong_item: 'returns.reason.wrong_item',
});

const REFUND_STATUS_LABELS: Record<string, string> = labels({
  processing: 'returns.refund_status.processing',
  pending: 'returns.refund_status.pending',
  completed: 'returns.refund_status.completed',
  failed: 'returns.refund_status.failed',
});

const REFUND_KIND_LABELS: Record<string, string> = labels({
  provider: 'returns.refund_kind.provider',
  manual: 'returns.refund_kind.manual',
  store_credit: 'returns.refund_kind.store_credit',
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

export function refundStatusLabel(status: string): string {
  return REFUND_STATUS_LABELS[status] ?? status;
}

export function refundKindLabel(kind: string): string {
  return REFUND_KIND_LABELS[kind] ?? kind;
}

export function refundStatusTone(status: string): StatusTone {
  if (status === 'completed') return 'ok';
  if (status === 'failed') return 'danger';
  if (status === 'pending' || status === 'processing') return 'warn';
  return 'neutral';
}

export function returnStatusTone(status: string): StatusTone {
  // `requested` waits for the customer service, `accepted` for the parcel,
  // `refund_pending` for the accountant (a transfer, a retry, a confirmation).
  if (status === 'requested') return 'danger';
  if (status === 'accepted' || status === 'refund_pending') return 'warn';
  if (status === 'received' || status === 'refunded') return 'ok';
  return 'neutral';
}
