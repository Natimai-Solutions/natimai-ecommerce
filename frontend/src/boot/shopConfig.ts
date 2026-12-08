import { defineBoot } from '#q-app';

import { currentLocale } from '@/i18n/global';
import { useAnnouncementStore } from '@/stores/announcement';
import { useShopModulesStore } from '@/stores/shopModules';

/**
 * Shop configuration before the first server render.
 *
 * Quasar evaluates a `useMeta` callback once, at component setup, on the
 * server: the icon links of App.vue (the site icon chosen in the back-office,
 * R9 / T9) are therefore only right if `GET /system/config` has already been
 * read when the app is created. A boot file is awaited before that; the
 * layout's own prefetch then finds the store loaded. On the client the
 * server state is hydrated and the layout reloads it on mount.
 *
 * The announcement the layout shows above the header is read at the same
 * time (in the request's language, set by the i18n boot): its prefetch then
 * finds it loaded, instead of waiting for the configuration first.
 */
export default defineBoot(async ({ store, ssrContext }) => {
  if (!(import.meta.env.QUASAR_SERVER && ssrContext)) return;
  await Promise.all([
    useShopModulesStore(store).load(),
    useAnnouncementStore(store).load(currentLocale()),
  ]);
});
