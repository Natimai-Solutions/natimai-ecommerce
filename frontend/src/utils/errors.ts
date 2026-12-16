import { apiErrorMessageIn, type ApiErrorFallbacks } from '@app/utils';

import { currentLocale } from '@/i18n/global';

/**
 * Readable text of an API error in the interface language: the code
 * translated from the shared catalogue (`@app/utils`, `apiErrors/{en,fr}.json`),
 * else the server's text (English, a fallback for an uncatalogued code), else
 * the fallback of the HTTP status (404, 403). The code and the status
 * themselves: `apiErrorCode` / `apiErrorStatus` of `@app/utils`.
 */
export function apiErrorMessage(err: unknown, fallbacks: ApiErrorFallbacks = {}): string | null {
  return apiErrorMessageIn(err, currentLocale(), fallbacks);
}
