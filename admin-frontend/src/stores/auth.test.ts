import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { ref } from 'vue';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/boot/api', () => ({ accessToken: ref<string | null>(null), http: { post } }));
vi.mock('@/i18n/global', () => ({ gt: (key: string) => key, currentLocale: () => 'fr' }));

import { accessToken } from '@/boot/api';
import { useAuthStore } from './auth';

function apiError(code: string, message: string, status = 401) {
  return Object.assign(new Error(message), {
    response: { status, data: { error: { code, message, details: {} } } },
  });
}

describe('back-office sign-in with a second factor', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    post.mockReset();
    accessToken.value = null;
  });

  it('asks for the authenticator code instead of showing an error', async () => {
    post.mockRejectedValueOnce(apiError('login.totp.required', 'Enter the code.'));
    const store = useAuthStore();

    expect(await store.login('admin@example.com', 'secret')).toBe(false);
    expect(store.needsSecondFactor).toBe(true);
    expect(store.loginError).toBeNull();
    expect(store.loggingIn).toBe(false);
    const [url, form, config] = post.mock.calls[0] as [string, URLSearchParams, unknown];
    expect(url).toBe('/login/access-token');
    expect(form.get('username')).toBe('admin@example.com');
    expect(form.get('password')).toBe('secret');
    expect(form.has('totp_code')).toBe(false);
    expect(config).toEqual({ headers: { 'Content-Type': 'application/x-www-form-urlencoded' } });
  });

  it('sends the code with the password and opens the session', async () => {
    post.mockRejectedValueOnce(apiError('login.totp.required', 'Enter the code.'));
    post.mockResolvedValueOnce({ access_token: 'jwt', expires_in: 900 });
    const store = useAuthStore();
    await store.login('admin@example.com', 'secret');

    expect(await store.login('admin@example.com', 'secret', ' 123456 ')).toBe(true);
    expect(store.needsSecondFactor).toBe(false);
    expect(store.isAuthenticated).toBe(true);
    expect(accessToken.value).toBe('jwt');
    const [, form] = post.mock.calls[1] as [string, URLSearchParams];
    expect(form.get('totp_code')).toBe('123456');
  });

  it('a failure without an API error shows the fallback text', async () => {
    post.mockRejectedValueOnce(new Error('Network Error'));
    const store = useAuthStore();

    expect(await store.login('admin@example.com', 'secret')).toBe(false);
    expect(store.needsSecondFactor).toBe(false);
    expect(store.loginError).toBe('login.failed');
    expect(accessToken.value).toBeNull();
  });
});

describe('back-office session', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    post.mockReset();
    accessToken.value = null;
  });

  it('restores the session from the refresh cookie, or stays signed out', async () => {
    post.mockResolvedValueOnce({ access_token: 'restored', expires_in: 900 });
    const store = useAuthStore();
    await store.tryRestore();
    expect(post).toHaveBeenCalledWith('/login/refresh-token');
    expect(accessToken.value).toBe('restored');

    post.mockRejectedValueOnce(apiError('auth.refresh.invalid', 'Session expired.'));
    await store.tryRestore();
    expect(accessToken.value).toBeNull();
  });

  it('signs out locally even when the server cannot be reached', async () => {
    accessToken.value = 'jwt';
    post.mockImplementationOnce(() => {
      // The token is gone before the server is asked.
      expect(accessToken.value).toBeNull();
      return Promise.reject(new Error('offline'));
    });
    const store = useAuthStore();

    await expect(store.logout()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledWith('/login/logout');
    expect(store.isAuthenticated).toBe(false);
  });
});
