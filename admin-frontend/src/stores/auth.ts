import { defineStore } from 'pinia';
import { apiErrorCode } from '@app/utils';
import { extractApiError } from '@/api/errors';
import { computed, ref } from 'vue';
import { refreshAccessToken, requestAccessToken, revokeSession } from '@/api/auth';
import { accessToken } from '@/boot/api';
import { gt } from '@/i18n/global';

export const useAuthStore = defineStore('auth', () => {
  const loginError = ref<string | null>(null);
  const loggingIn = ref(false);
  /** The account has two-factor authentication: the code is asked next. */
  const needsSecondFactor = ref(false);

  const isAuthenticated = computed(() => accessToken.value !== null);

  async function login(email: string, password: string, totpCode?: string): Promise<boolean> {
    loggingIn.value = true;
    loginError.value = null;
    try {
      const data = await requestAccessToken(email, password, totpCode);
      accessToken.value = data.access_token;
      needsSecondFactor.value = false;
      return true;
    } catch (err: unknown) {
      const code = apiErrorCode(err);
      if (code === 'login.totp.required') {
        // Password accepted: the second factor is asked, not an error.
        needsSecondFactor.value = true;
        return false;
      }
      loginError.value = extractErrorMessage(err) ?? gt('login.failed');
      return false;
    } finally {
      loggingIn.value = false;
    }
  }

  function resetSecondFactor(): void {
    needsSecondFactor.value = false;
    loginError.value = null;
  }

  /**
   * Silently restore the session on app start from the HttpOnly refresh cookie.
   * Safe to call when logged out (it simply leaves the session empty).
   */
  async function tryRestore(): Promise<void> {
    try {
      const data = await refreshAccessToken();
      accessToken.value = data.access_token;
    } catch {
      accessToken.value = null;
    }
  }

  async function logout(): Promise<void> {
    // Clear the in-memory token first so the UI reflects logout immediately.
    accessToken.value = null;
    try {
      await revokeSession();
    } catch {
      // Best effort — the cookie is HttpOnly; server-side revocation may fail
      // offline but the local session is already cleared.
    }
  }

  return {
    isAuthenticated,
    loginError,
    loggingIn,
    needsSecondFactor,
    login,
    resetSecondFactor,
    tryRestore,
    logout,
  };
});

function extractErrorMessage(err: unknown): string | null {
  // The code translated from the shared catalogue, else the server's text.
  return extractApiError(err);
}
