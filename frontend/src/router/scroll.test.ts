import { describe, expect, it } from 'vitest';
import type { RouteLocationNormalized } from 'vue-router';
import { ANCHOR_OFFSET, scrollBehavior } from './scroll';

function route(path: string, hash = ''): RouteLocationNormalized {
  return { path, hash } as RouteLocationNormalized;
}

describe('scrollBehavior', () => {
  it('keeps the anchor the URL names', () => {
    expect(scrollBehavior(route('/marques', '#marques-m'), route('/marques'), null)).toEqual({
      el: '#marques-m',
      top: ANCHOR_OFFSET,
    });
  });

  it('goes to the top of a new page', () => {
    expect(scrollBehavior(route('/marque/hp'), route('/marques', '#marques-h'), null)).toEqual({
      left: 0,
      top: 0,
    });
  });
});
