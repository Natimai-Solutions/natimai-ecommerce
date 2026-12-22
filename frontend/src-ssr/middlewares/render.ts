import { AsyncLocalStorage } from 'node:async_hooks';
import { type Request, type Response } from 'express';
import {
  defineSsrMiddleware,
  type SsrRenderRedirectError,
  type SsrRenderRouteNotFoundError,
} from '#q-app';
import { sendRenderedPage } from '../../src/ssr/sendRenderedPage';

function isRedirectError(err: unknown): err is SsrRenderRedirectError {
  return (
    typeof err === 'object' &&
    err !== null &&
    'redirectUrl' in err &&
    'redirectHttpStatusCode' in err
  );
}

function isRouteNotFoundError(err: unknown): err is SsrRenderRouteNotFoundError {
  return typeof err === 'object' && err !== null && 'routeNotFound' in err;
}

/**
 * One scope per render: language, formatting context and i18n composer of
 * this request only (audit 2026-11, F1 — see src/ssr/requestScope.ts, which
 * reads it through the same `Symbol.for` key).
 */
const requestScopes = new AsyncLocalStorage<Record<string, unknown>>();
(globalThis as Record<symbol, unknown>)[Symbol.for('natimai.storefront.requestScope')] =
  requestScopes;

// This middleware should execute as last one
// since it captures everything and tries to
// render the page with Vue

export default defineSsrMiddleware(({ app, resolve, render, serve }) => {
  // we capture any other Express route and hand it
  // over to Vue and Vue Router to render our page
  app.get(resolve.urlPath('{*path}'), async (req: Request, res: Response) => {
    res.setHeader('Content-Type', 'text/html');
    // The language of a page without `?lang=` follows the visitor's cookie,
    // else their `Accept-Language`: a shared cache (CDN, proxy) must never
    // hand one visitor's language to another. No render cache here.
    res.vary('Accept-Language');
    res.vary('Cookie');

    try {
      // The page is sent with the status its render asked for: 404 for the
      // catch-all route or a missing product / brand / configuration.
      await sendRenderedPage(requestScopes, render, { req, res }, res);
    } catch (err) {
      // oops, we had an error while rendering the page

      if (isRouteNotFoundError(err)) {
        // Vue Router could not find the requested route. Not reached: the
        // catch-all route renders ErrorNotFound.vue, which asks for the 404
        // itself (markNotFound).
        res.status(404).send('404 | Page Not Found');
        return;
      }

      if (isRedirectError(err)) {
        // we were told to redirect to another URL
        res.redirect(err.redirectHttpStatusCode, err.redirectUrl);
        return;
      }

      if (import.meta.env.QUASAR_DEV) {
        // well, we treat any other code as error;
        // if we're in dev mode, then we can use Quasar CLI
        // to display a nice error page that contains the stack
        // and other useful information

        // serve.devError is available on dev only
        const { errorHeaders, errorHtml } = serve.devError({ err, req });
        res.set(errorHeaders).status(500).send(errorHtml);
        return;
      }

      if (import.meta.env.QUASAR_DEBUG) {
        console.error(err instanceof Error ? err.stack : (err ?? 'Unknown error'));
      }

      // we're in production, so we should have another method
      // to display something to the client when we encounter an error
      // (for security reasons, it's not ok to display the same wealth
      // of information as we do in development)

      // Render Error Page on production or
      // create a route (/src/routes) for an error page and redirect to it
      res.status(500).send('500 | Internal Server Error');
    }
  });
});
