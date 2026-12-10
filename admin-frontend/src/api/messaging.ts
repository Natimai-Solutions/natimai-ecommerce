import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type StaffConversation = components['schemas']['StaffConversation'];
export type StaffConversationDetail = components['schemas']['StaffConversationDetail'];
export type ConversationPage = components['schemas']['ConversationPage'];
export type ConversationSummaryCounts = components['schemas']['Summary'];
export type TeamMember = components['schemas']['TeamMember'];
export type ConversationTab = 'todo' | 'mine' | 'pending' | 'resolved' | 'all';

export async function listConversations(params: {
  tab: ConversationTab;
  channel?: string | null;
  q?: string | null;
  skip?: number;
  limit?: number;
}): Promise<ConversationPage> {
  return http.get<ConversationPage>('/admin/conversations', { params });
}

export async function conversationsSummary(): Promise<ConversationSummaryCounts> {
  return http.get<ConversationSummaryCounts>('/admin/conversations/summary');
}

/** Who a conversation of ``channel`` can be transferred to. */
export async function conversationTeam(channel?: string): Promise<TeamMember[]> {
  return http.get<TeamMember[]>('/admin/conversations/team', {
    params: channel ? { channel } : {},
  });
}

export async function getConversation(
  id: string,
  after?: string,
): Promise<StaffConversationDetail> {
  return http.get<StaffConversationDetail>(`/admin/conversations/${id}`, {
    params: after ? { after } : {},
  });
}

export async function postStaffMessage(
  id: string,
  body: string,
  kind: 'message' | 'note',
): Promise<StaffConversationDetail> {
  return http.post<StaffConversationDetail>(`/admin/conversations/${id}/messages`, {
    body,
    kind,
  });
}

export async function readConversation(id: string): Promise<void> {
  await http.post(`/admin/conversations/${id}/read`);
}

type Action = 'claim' | 'release' | 'resolve';

export async function conversationAction(
  id: string,
  action: Action,
  force = false,
): Promise<StaffConversationDetail> {
  return http.post<StaffConversationDetail>(`/admin/conversations/${id}/${action}`, null, {
    params: force ? { force: true } : {},
  });
}

export async function transferConversation(
  id: string,
  userId: string,
  force = false,
): Promise<StaffConversationDetail> {
  return http.post<StaffConversationDetail>(`/admin/conversations/${id}/transfer`, {
    user_id: userId,
    force,
  });
}

export async function moveConversation(
  id: string,
  channel: string,
  topic: string,
): Promise<StaffConversationDetail> {
  return http.put<StaffConversationDetail>(`/admin/conversations/${id}/topic`, {
    channel,
    topic,
  });
}

/** Channels and their topics, in display order (mirrors the backend). */
export const CHANNEL_TOPICS: Record<string, string[]> = {
  customer_service: ['order_tracking', 'delivery', 'payment_invoice', 'account'],
  technical: ['setup_usage', 'fault', 'warranty_return'],
  sales: ['pre_sale', 'quote', 'volume', 'price_group'],
};

export async function postStaffFile(
  id: string,
  file: File,
  body: string,
  kind: 'message' | 'note',
): Promise<StaffConversationDetail> {
  const form = new FormData();
  form.append('file', file);
  form.append('body', body);
  form.append('kind', kind);
  return http.post<StaffConversationDetail>(`/admin/conversations/${id}/attachments`, form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
}

export async function downloadStaffFile(
  conversationId: string,
  attachmentId: string,
  filename: string,
): Promise<void> {
  await http.download(
    `/admin/conversations/${conversationId}/attachments/${attachmentId}`,
    filename,
  );
}

export type CannedReply = components['schemas']['CannedReplyPublic'];
export type CannedReplyWrite = components['schemas']['CannedReplyWrite'];

export async function listCannedReplies(): Promise<CannedReply[]> {
  return http.get<CannedReply[]>('/admin/canned-replies');
}

export async function saveCannedReply(
  payload: CannedReplyWrite,
  id?: string,
): Promise<CannedReply> {
  return http.save<CannedReply>('/admin/canned-replies', payload, id);
}

export async function deleteCannedReply(id: string): Promise<void> {
  await http.delete(`/admin/canned-replies/${id}`);
}

/** A prepared answer in the customer's language, its variables filled. */
export function fillCannedReply(
  reply: CannedReply,
  locale: string | null | undefined,
  values: { prenom: string; commande: string; numero: string },
): string {
  const translated = locale ? reply.translations?.[locale]?.['body'] : undefined;
  const body = translated || reply.body;
  return body
    .replaceAll('{prenom}', values.prenom)
    .replaceAll('{commande}', values.commande)
    .replaceAll('{numero}', values.numero);
}
