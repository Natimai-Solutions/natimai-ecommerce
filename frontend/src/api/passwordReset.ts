import { http } from '@/boot/api';

/**
 * Ask for a reset link.
 *
 * The backend answers the same whether the address has an account or not —
 * on purpose, or the endpoint would tell which accounts exist. The page says
 * so in its own words (its i18n), without reading anything into the answer.
 */
export async function requestPasswordReset(email: string): Promise<void> {
  await http.post('/login/forgot-password', { email });
}

export async function resetPassword(token: string, password: string): Promise<void> {
  await http.post('/login/reset-password', { token, password });
}
