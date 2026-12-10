import { saveBlob } from '@app/api-client';
import { api, http } from '@/boot/api';

/** Identité du client connecté (`GET /users/me`). */
export interface MyProfile {
  id: string;
  email: string;
  full_name: string | null;
  phone: string | null;
  is_verified: boolean;
  /** Opened at checkout without a password (« commande sans compte »). */
  is_guest?: boolean;
  created_at: string | null;
}

export interface MyProfileUpdate {
  full_name?: string | null;
  phone?: string | null;
}

export async function getMyProfile(): Promise<MyProfile> {
  return http.get<MyProfile>('/users/me');
}

export async function updateMyProfile(payload: MyProfileUpdate): Promise<MyProfile> {
  return http.patch<MyProfile>('/users/me', payload);
}

/**
 * Change le mot de passe. Toutes les sessions sont fermées ensuite, celle-ci
 * comprise : l'appelant reconduit le client vers la connexion.
 */
export async function changeMyPassword(
  currentPassword: string,
  newPassword: string,
): Promise<void> {
  await http.post('/users/me/password', {
    current_password: currentPassword,
    new_password: newPassword,
  });
}

/**
 * Download everything the shop holds about me as a JSON file (R8 / U8). The
 * file travels as a blob so the bearer token goes with the request.
 */
export async function downloadMyData(): Promise<void> {
  // The raw response, not `http`: the file's name is in its Content-Disposition.
  const response = await api.get<Blob>('/users/me/export', { responseType: 'blob' });
  const disposition = String(response.headers['content-disposition'] ?? '');
  const match = /filename="([^"]+)"/.exec(disposition);
  saveBlob(response.data, match?.[1] ?? 'mes-donnees.json');
}

/**
 * Erase my account (R8 / U8): the e-mail typed back, and the password when
 * the account has one. Every session is closed afterwards.
 */
export async function deleteMyAccount(confirmation: string, password: string): Promise<void> {
  await http.post('/users/me/delete', {
    confirmation,
    password: password || null,
  });
}

/**
 * Guest account: e-mail the link that sets its password (« créer mon
 * compte »). Returns the acknowledgement naming the address.
 */
export async function sendGuestActivationLink(): Promise<string> {
  const data = await http.post<{ message: string }>('/signup/guest/activation-link');
  return data.message;
}
