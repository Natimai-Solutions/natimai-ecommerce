import type { RequestScope } from './requestScope';

/** What `sendRenderedPage` needs of the request scopes (an `AsyncLocalStorage`). */
export interface ScopeRunner {
  run<R>(store: RequestScope, callback: () => R): R;
}

/** What `sendRenderedPage` needs of the Express response. */
export interface PageResponse {
  status(code: number): unknown;
  send(body: string): unknown;
}

/**
 * Renders a page inside its own request scope (audit 2026-11, F1) and sends
 * it with the status the render asked for: 404 for the catch-all route or a
 * page whose entity is missing ({@link markNotFound}), else 200.
 *
 * Kept out of `src-ssr/middlewares/render.ts` (which imports `#q-app`) so it
 * can be tested on its own. Errors (redirects, route not found, crashes) are
 * thrown to the middleware, which handles them as before.
 */
export async function sendRenderedPage<C>(
  scopes: ScopeRunner,
  render: (ssrContext: C) => Promise<string>,
  ssrContext: C,
  res: PageResponse,
): Promise<void> {
  const scope: RequestScope = {};
  const html = await scopes.run(scope, () => render(ssrContext));
  if (scope.status && scope.status !== 200) res.status(scope.status);
  res.send(html);
}
