/**
 * The storefront address the API builds its links from (FRONTEND_HOST) can be
 * wrong without anything failing: a default left in place sends the preview
 * to a port nothing listens on. The back office cannot know the right value,
 * but it can spot the addresses that cannot be right from where it runs.
 */

/** Why a storefront address looks wrong; `null` when nothing suggests it. */
export type StorefrontIssue = 'invalid' | 'same_origin' | 'localhost' | 'other_domain';

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1', '0.0.0.0']);

function isLocal(hostname: string): boolean {
  return LOCAL_HOSTS.has(hostname) || hostname.endsWith('.localhost');
}

/**
 * Checks `storefrontUrl` against the back office's own address (`admin`,
 * usually `window.location`):
 * - `same_origin`: it is the back office itself;
 * - `localhost`: a local address while the back office is not served locally
 *   (only this computer could open it);
 * - `other_domain`: the back office is on `admin.<domain>` (the deployment's
 *   route) and the storefront on neither `<domain>` nor one of its subdomains.
 */
export function storefrontIssue(
  storefrontUrl: string,
  admin: { origin: string; hostname: string },
): StorefrontIssue | null {
  let shop: URL;
  try {
    shop = new URL(storefrontUrl);
  } catch {
    return 'invalid';
  }
  if (shop.protocol !== 'http:' && shop.protocol !== 'https:') return 'invalid';
  if (shop.origin === admin.origin) return 'same_origin';
  const adminHost = admin.hostname.toLowerCase();
  const shopHost = shop.hostname.toLowerCase();
  if (isLocal(shopHost)) return isLocal(adminHost) ? null : 'localhost';
  if (adminHost.startsWith('admin.')) {
    const domain = adminHost.slice('admin.'.length);
    if (shopHost !== domain && !shopHost.endsWith(`.${domain}`)) return 'other_domain';
  }
  return null;
}

/** The address without its trailing slash, as shown to the operator. */
export function storefrontLabel(storefrontUrl: string): string {
  return storefrontUrl.replace(/\/+$/, '');
}
