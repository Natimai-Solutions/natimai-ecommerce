/**
 * The site icon chosen in the back-office (R9 / T9), served from the
 * storefront's own origin.
 *
 * The API derives the icon sizes (`/api/v1/branding/{id}/icon-{size}.png`,
 * on the API's host). Search engines take a site's favicon from its home
 * page and fetch it like any other file: one on another host is one more
 * host that must answer them, and `/favicon.ico` — the address they and old
 * browsers try first — would still give the bundled icon. So:
 *
 * - `/branding/{id}/icon-{size}.png` relays the API's PNG of the chosen icon
 *   (immutable: a new icon is a new id), and App.vue links the icon sizes
 *   there;
 * - `/favicon.ico` gives the chosen icon's 48 px PNG (a multiple of 48 px, the
 *   sizes Google shows in its results), the bundled icon while none is chosen
 *   or the API cannot be reached.
 */
import { type Request, type Response } from 'express';
import { defineSsrMiddleware } from '#q-app';
import { siteIconId } from '../../src/utils/siteIcon';

const FETCH_TIMEOUT_MS = 10_000;
/** The icon setting changes rarely: read at most every 5 minutes. */
const CONFIG_TTL_MS = 5 * 60 * 1000;
/** Least time between two reads of the configuration asked by a request
 *  naming an id not known yet. */
const FORCED_READ_MS = 30 * 1000;
/** Size `/favicon.ico` answers with. */
const FAVICON_SIZE = 48;
/** The sizes the API derives (`ICON_SIZES` in `app/features/media/branding.py`). */
const ICON_SIZES = [16, 32, 48, 96, 180, 192, 512] as const;

function apiBase(): string {
  return (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
}

/** The API's answer for one icon size; null when it failed or refused. */
async function fetchIcon(assetId: string, size: number): Promise<Buffer | null> {
  const apiUrl = apiBase();
  if (!apiUrl) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/branding/${assetId}/icon-${size}.png`, {
      signal: controller.signal,
    });
    if (!response.ok) return null;
    return Buffer.from(await response.arrayBuffer());
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** Id of the chosen icon (`branding.icon.base` ends with it); null when none
 *  is chosen, undefined when the API could not be read. */
async function fetchIconId(): Promise<string | null | undefined> {
  const apiUrl = apiBase();
  if (!apiUrl) return undefined;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/system/config`, { signal: controller.signal });
    if (!response.ok) return undefined;
    const config = (await response.json()) as { branding?: { icon?: { base?: string } | null } };
    const base = config.branding?.icon?.base;
    return base ? siteIconId(base) : null;
  } catch {
    return undefined;
  } finally {
    clearTimeout(timer);
  }
}

export default defineSsrMiddleware(({ app, resolve }) => {
  let config: { id: string | null; readAt: number } | null = null;

  let forcedAt = 0;

  async function chosenIconId(fresh = false): Promise<string | null> {
    // A forced read at most every 30 s: unknown ids cannot flood the API.
    if (fresh && Date.now() - forcedAt < FORCED_READ_MS) fresh = false;
    if (fresh) forcedAt = Date.now();
    if (!fresh && config && Date.now() - config.readAt < CONFIG_TTL_MS) return config.id;
    const id = await fetchIconId();
    // An unreachable API keeps the last answer (or none) and asks again soon.
    if (id === undefined) return config?.id ?? null;
    config = { id, readAt: Date.now() };
    return id;
  }

  // Only the icon the shop has chosen is relayed, under the id and the size
  // the server knows: nothing from the request reaches the API's address.
  app.get(resolve.urlPath('/branding/:id/:file'), async (req: Request, res: Response, next) => {
    const size = ICON_SIZES.find((s) => req.params.file === `icon-${s}.png`);
    if (size === undefined) {
      next();
      return;
    }
    let id = await chosenIconId();
    // Just changed in the back-office: the page names an id not read yet.
    if (id !== req.params.id) id = await chosenIconId(true);
    const body = id !== null && id === req.params.id ? await fetchIcon(id, size) : null;
    if (!body) {
      res.status(404).end();
      return;
    }
    res.setHeader('Content-Type', 'image/png');
    res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.send(body);
  });

  app.get(resolve.urlPath('/favicon.ico'), async (_req: Request, res: Response) => {
    const id = await chosenIconId();
    const body = id ? await fetchIcon(id, FAVICON_SIZE) : null;
    if (body) {
      res.setHeader('Content-Type', 'image/png');
      // Not immutable: the address stays when the operator changes the icon.
      res.setHeader('Cache-Control', 'public, max-age=86400');
      res.send(body);
      return;
    }
    res.setHeader('Cache-Control', 'public, max-age=3600');
    res.sendFile(resolve.public('icons/favicon.ico'));
  });
});
