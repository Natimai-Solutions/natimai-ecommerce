<template>
  <div class="storefront-address" data-testid="storefront-address">
    <template v-if="!warnOnly">
      <p class="storefront-address__url q-ma-none">
        {{ $t('storefront_link.address', { url: label }) }}
      </p>
      <p class="admin-hint q-ma-none">{{ $t('storefront_link.address_hint') }}</p>
    </template>
    <AppNotice v-if="issue" tone="warning" dense data-testid="storefront-address-issue">
      {{ $t(`storefront_link.issue_${issue}`) }}
    </AppNotice>
  </div>
</template>

<script setup lang="ts">
/** The storefront address the API links to (FRONTEND_HOST), with a warning
 *  when it cannot be right from where the back office runs. */
import { computed } from 'vue';
import AppNotice from '@app/ui/AppNotice.vue';

import { storefrontIssue, storefrontLabel } from '@/utils/storefront';

const props = defineProps<{ url: string; warnOnly?: boolean }>();

const label = computed(() => storefrontLabel(props.url));
const issue = computed(() =>
  typeof window === 'undefined' ? null : storefrontIssue(props.url, window.location),
);
</script>

<style scoped>
.storefront-address {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.storefront-address__url {
  overflow-wrap: anywhere;
}
</style>
