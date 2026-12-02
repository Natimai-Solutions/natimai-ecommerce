import { AsyncLocalStorage } from 'node:async_hooks';
import { afterAll, describe, expect, it } from 'vitest';

import {
  REQUEST_SCOPE_KEY,
  markNotFound,
  markNotFoundIf,
  setResponseStatus,
  type RequestScope,
} from './requestScope';
import { sendRenderedPage, type PageResponse } from './sendRenderedPage';

/**
 * Work plan §7: the server render answered HTTP 200 for the catch-all route
 * and for a product, brand or configuration that does not exist (« soft
 * 404 »), and search engines indexed those pages.
 */
describe('HTTP status of the server render', () => {
  const storage = new AsyncLocalStorage<RequestScope>();
  (globalThis as Record<symbol, unknown>)[REQUEST_SCOPE_KEY] = storage;

  afterAll(() => {
    delete (globalThis as Record<symbol, unknown>)[REQUEST_SCOPE_KEY];
  });

  function fakeResponse() {
    const sent: { status: number; body: string | null } = { status: 200, body: null };
    const res: PageResponse = {
      status(code: number) {
        sent.status = code;
        return res;
      },
      send(body: string) {
        sent.body = body;
        return res;
      },
    };
    return { res, sent };
  }

  const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

  it('answers 200 for a page that exists', async () => {
    const { res, sent } = fakeResponse();
    await sendRenderedPage(storage, () => Promise.resolve('<p>ok</p>'), {}, res);
    expect(sent).toEqual({ status: 200, body: '<p>ok</p>' });
  });

  it('answers 404 with the rendered page when the render marks it missing', async () => {
    const { res, sent } = fakeResponse();
    await sendRenderedPage(
      storage,
      async () => {
        await tick(); // preFetch awaits the API
        markNotFoundIf('not_found');
        return '<h1>Page introuvable</h1>';
      },
      {},
      res,
    );
    expect(sent).toEqual({ status: 404, body: '<h1>Page introuvable</h1>' });
  });

  it('keeps 200 for another load error (the page says it failed)', async () => {
    const { res, sent } = fakeResponse();
    await sendRenderedPage(
      storage,
      async () => {
        await tick();
        markNotFoundIf('unknown');
        markNotFoundIf(null);
        return '<p>load failed</p>';
      },
      {},
      res,
    );
    expect(sent.status).toBe(200);
  });

  it('keeps each render its own status when renders interleave', async () => {
    const missing = fakeResponse();
    const found = fakeResponse();
    await Promise.all([
      sendRenderedPage(
        storage,
        async () => {
          await tick();
          markNotFound();
          return 'missing';
        },
        {},
        missing.res,
      ),
      sendRenderedPage(
        storage,
        async () => {
          await tick();
          await tick();
          return 'found';
        },
        {},
        found.res,
      ),
    ]);
    expect(missing.sent).toEqual({ status: 404, body: 'missing' });
    expect(found.sent).toEqual({ status: 200, body: 'found' });
  });

  it('hands the ssrContext to the render and lets its errors through', async () => {
    const { res, sent } = fakeResponse();
    const redirect = Object.assign(new Error('redirect'), {
      redirectUrl: '/catalogue',
      redirectHttpStatusCode: 301,
    });
    const context = { url: '/old' };
    let seen: unknown = null;
    await expect(
      sendRenderedPage(
        storage,
        async (ctx) => {
          seen = ctx;
          await tick();
          throw redirect;
        },
        context,
        res,
      ),
    ).rejects.toBe(redirect);
    expect(seen).toBe(context);
    expect(sent.body).toBeNull();
  });

  it('does nothing outside a server render (client navigation)', () => {
    expect(() => {
      markNotFound();
      setResponseStatus(410);
    }).not.toThrow();
  });
});
