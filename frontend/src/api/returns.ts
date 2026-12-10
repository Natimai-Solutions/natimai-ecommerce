import type { components } from '@app/api-types';

import { http } from '@/boot/api';

/** What the return form offers for one order (`ReturnEligibility`). */
export type ReturnEligibility = components['schemas']['ReturnEligibility'];
export type ReturnEligibilityLine = components['schemas']['ReturnEligibilityLine'];
/** The form's body (`ReturnRequestIn`). */
export type ReturnRequestIn = components['schemas']['ReturnRequestIn'];
export type ReturnReason = components['schemas']['ReturnReason'];
/** A return in a list (`ReturnRequestSummary`). */
export type ReturnSummary = components['schemas']['ReturnRequestSummary'];
/** One return with its lines and photos; the IBAN only masked (`ReturnRequestDetail`). */
export type ReturnDetail = components['schemas']['ReturnRequestDetail'];

/** Lines, reasons, deadline and IBAN need for one of my orders. */
export async function getReturnEligibility(orderId: string): Promise<ReturnEligibility> {
  return http.get<ReturnEligibility>(`/orders/me/${orderId}/returns/eligibility`);
}

/** Ask to return articles of one of my orders. */
export async function createReturnRequest(
  orderId: string,
  body: ReturnRequestIn,
): Promise<ReturnDetail> {
  return http.post<ReturnDetail>(`/orders/me/${orderId}/returns`, body);
}

/** Add a photo (defect, wrong article) to a return still being studied. */
export async function uploadReturnPhoto(returnId: string, file: File): Promise<ReturnDetail> {
  const form = new FormData();
  form.append('file', file);
  return http.post<ReturnDetail>(`/returns/me/${returnId}/photos`, form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
}

/** My returns, most recent first; `orderId` keeps one order's. */
export async function listMyReturns(options: { orderId?: string } = {}): Promise<ReturnSummary[]> {
  return http.get<ReturnSummary[]>('/returns/me', {
    params: options.orderId ? { order_id: options.orderId } : undefined,
  });
}

export async function getMyReturn(returnId: string): Promise<ReturnDetail> {
  return http.get<ReturnDetail>(`/returns/me/${returnId}`);
}
