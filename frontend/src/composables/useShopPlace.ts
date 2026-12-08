import { computed, type ComputedRef } from 'vue';
import { useI18n } from 'vue-i18n';

import { useShopModulesStore } from '@/stores/shopModules';
import { shopPlace } from '@/utils/localSeo';

/** The place named in the local wording, in the language shown ('' when
 *  the shop's settings name none): see {@link shopPlace}. */
export function useShopPlace(): ComputedRef<string> {
  const shop = useShopModulesStore();
  const { locale } = useI18n({ useScope: 'global' });
  return computed(() => shopPlace(shop.config, locale.value));
}
