/**
 * Addresses of the site icon chosen in the back-office (R9 / T9) on the
 * storefront's own origin: the SSR server relays them from the API
 * (`src-ssr/middlewares/siteIcon.ts`), so a search engine reading the home
 * page finds the icon on the same host.
 */

/** `branding.icon.base` ends with `/branding/{asset id}`. */
const BRANDING_ID = /\/branding\/([0-9a-f-]{36})$/;

/** The icon's asset id, from `branding.icon.base`; null when it has none. */
export function siteIconId(base: string): string | null {
  return BRANDING_ID.exec(base)?.[1] ?? null;
}

/** Same-origin address of one icon size; the API's own when the base is not
 *  one the server relays. */
export function siteIconPath(base: string, size: number): string {
  const id = siteIconId(base);
  return id ? `/branding/${id}/icon-${size}.png` : `${base}/icon-${size}.png`;
}
