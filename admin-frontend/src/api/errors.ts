import { apiErrorMessageIn, apiErrorText } from '@app/utils';

import { currentLocale } from '@/i18n/global';

/**
 * Readable text of an API error in the interface language. The backend is
 * language-agnostic: its `{ error: { code, message, details } }` is translated
 * from the shared catalogue (`@app/utils`, `apiErrors/{en,fr}.json`); the
 * server's English text is only the fallback of an uncatalogued code. The
 * code and the status themselves: `apiErrorCode` / `apiErrorStatus` of
 * `@app/utils`.
 */
export function extractApiError(err: unknown): string | null {
  return apiErrorMessageIn(err, currentLocale());
}

/**
 * Text of an error the API recorded instead of raising it (a rejected import
 * row, a failed background import): its `code` translated like an API error,
 * else the `fallback` (the recorded English text).
 */
export function recordedErrorText(
  code: string | null | undefined,
  details: Record<string, unknown> | null | undefined,
  fallback: string,
): string {
  return apiErrorText(code, details, currentLocale()) ?? fallback;
}
