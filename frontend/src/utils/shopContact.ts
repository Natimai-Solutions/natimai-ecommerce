import { isLegalPlaceholder } from '@/config/legalEntity';

/**
 * How to reach the shop when neither a quote nor a message can be sent (both
 * modules off): its contact e-mail, else its contact phone (legal identity,
 * `legal_contact_*`). The contact page is no fallback: it sends a message,
 * and is switched off with the messaging module. None: no action to offer
 * (the admin's setup checklist warns about it).
 */
export type ShopContactLink =
  | { kind: 'mail'; href: string }
  | { kind: 'phone'; href: string; phone: string };

function filled(value: string | null | undefined): string | null {
  const text = (value ?? '').trim();
  return text && !isLegalPlaceholder(text) ? text : null;
}

export function shopContactLink(
  email: string | null | undefined,
  phone: string | null | undefined,
  subject?: string,
): ShopContactLink | null {
  const address = filled(email);
  if (address) {
    return {
      kind: 'mail',
      href: subject
        ? `mailto:${address}?subject=${encodeURIComponent(subject)}`
        : `mailto:${address}`,
    };
  }
  const number = filled(phone);
  if (number) {
    // « +689 40 50 60 70 » → tel:+68940506070 (a leading + kept, digits only).
    const dialled = `${number.startsWith('+') ? '+' : ''}${number.replace(/\D/g, '')}`;
    if (dialled.replace('+', '')) return { kind: 'phone', href: `tel:${dialled}`, phone: number };
  }
  return null;
}
