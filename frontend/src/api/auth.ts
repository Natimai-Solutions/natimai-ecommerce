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

/** Signup, step 1: e-mails a code to the address (`headers`: the captcha). */
export async function requestSignupCode(
  email: string,
  headers: Record<string, string> = {},
): Promise<void> {
  await http.post('/signup/send-otp', { email }, { headers });
}

/** Signup, step 2: the code checked, a token to finish the account with. */
export async function checkSignupCode(email: string, code: string): Promise<string> {
  const data = await http.post<{ signup_token: string }>('/signup/verify-otp', { email, code });
  return data.signup_token;
}

/** Signup, step 3: the account is created and its session opened. */
export async function createAccount(
  signupToken: string,
  password: string,
  fullName: string | null,
): Promise<AccessTokenResponse> {
  return http.post<AccessTokenResponse>('/signup/complete', {
    signup_token: signupToken,
    password,
    full_name: fullName,
  });
}

/** Order without an account: a passwordless account and its session. */
export async function openGuestAccount(
  payload: { email: string; full_name: string; phone: string | null },
  headers: Record<string, string> = {},
): Promise<AccessTokenResponse> {
  return http.post<AccessTokenResponse>('/signup/guest', payload, { headers });
}
