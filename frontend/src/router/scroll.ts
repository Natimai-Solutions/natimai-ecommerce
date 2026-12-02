import type { RouterScrollBehavior } from 'vue-router';

/** Height kept above an in-page anchor: the sticky header (see the
 * ``scroll-margin-top`` of the anchored sections). */
export const ANCHOR_OFFSET = 96;

/**
 * Where a navigation leaves the page: at the anchor the URL names (the
 * letter bar of /marques, say), else at the top. An in-page anchor link
 * fires ``popstate``, which the router handles as a navigation: always
 * returning to the top would undo the browser's jump to the anchor.
 */
export const scrollBehavior: RouterScrollBehavior = (to) =>
  to.hash ? { el: to.hash, top: ANCHOR_OFFSET } : { left: 0, top: 0 };
