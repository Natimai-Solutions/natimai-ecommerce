import type { FileImportResolutionRow } from '@/api/suppliers';

type Translate = (key: string, named?: Record<string, unknown>) => string;
type HasMessage = (key: string) => boolean;

/** The minimums a dry-run row was judged on (`quantité < 5 ou prix < 10`). */
function limitsText(details: Record<string, string>, t: Translate): string {
  return (['min_quantity', 'min_price'] as const)
    .filter((name) => details[name] !== undefined)
    .map((name) => t(`suppliers.reason.${name}`, { value: details[name] }))
    .join(` ${t('suppliers.reason.or')} `);
}

/**
 * Why a dry-run row resolves as it does, in the interface language: its
 * `reason` key worded by the admin's own i18n (`suppliers.reason.<key>`),
 * else the API's English `message` (a reason this admin does not know yet).
 */
export function resolutionNote(
  row: Pick<FileImportResolutionRow, 'reason' | 'reason_details' | 'message'>,
  t: Translate,
  te: HasMessage,
): string | null {
  const key = row.reason ? `suppliers.reason.${row.reason}` : null;
  if (!key || !te(key)) return row.message;
  const details = row.reason_details ?? {};
  return t(key, { ...details, limits: limitsText(details, t) });
}
