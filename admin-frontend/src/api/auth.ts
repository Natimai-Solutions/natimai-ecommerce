import { http } from '@/boot/api';

/** A session's access token (the refresh token stays an HttpOnly cookie). */
export interface AccessTokenResponse {
  access_token: string;
  expires_in: number;
}

/**
 * `POST /login/access-token`: signs in with the password, and the code of the
 * authenticator app once the API asked for it (`login.totp.required`).
 */
export async function requestAccessToken(
  email: string,
  password: string,
  totpCode?: string,
): Promise<AccessTokenResponse> {
  const form = new URLSearchParams();
  form.set('username', email);
  form.set('password', password);
  if (totpCode) form.set('totp_code', totpCode.trim());
  return http.post<AccessTokenResponse>('/login/access-token', form, {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  });
}

/** `POST /login/refresh-token`: a new access token from the refresh cookie. */
export async function refreshAccessToken(): Promise<AccessTokenResponse> {
  return http.post<AccessTokenResponse>('/login/refresh-token');
}

/** `POST /login/logout`: the server revokes the refresh cookie's session. */
export async function revokeSession(): Promise<void> {
  await http.post('/login/logout');
}
