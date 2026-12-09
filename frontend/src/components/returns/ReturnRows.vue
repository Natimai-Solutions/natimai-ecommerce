<template>
  <ul class="app-rows">
    <li
      v-for="item in returns"
      :key="item.id"
      class="app-row"
      :data-testid="`return-row-${item.number}`"
    >
      <q-icon name="ph:arrow-u-up-left" size="20px" class="text-subtle" />
      <div class="app-row__main">
        <span class="app-row__title font-mono">{{ item.number }}</span>
        <span class="app-row__meta">
          {{ $t(returnReasonKey(item.reason)) }} ·
          {{ $t('returns.units', { n: item.units }, item.units) }} ·
          {{ $t('returns.requested_on', { date: formatDate(item.requested_at) }) }}
        </span>
        <router-link
          v-if="showOrder"
          :to="{ name: 'order-tracking', params: { id: item.order_id } }"
          class="app-row__meta text-link"
        >
          {{ $t('returns.order_ref', { ref: orderRef(item.order_number, item.order_id) }) }}
        </router-link>
      </div>
      <StatusTag
        :tone="returnStatusTone(item.status)"
        :label="$t(returnStatusKey(item.status))"
        :data-testid="`return-status-${item.number}`"
      />
    </li>
  </ul>
</template>

<script setup lang="ts">
import { formatDate, orderRef } from '@app/utils';

import StatusTag from '@app/ui/StatusTag.vue';
import type { ReturnSummary } from '@/api/returns';
import { returnReasonKey, returnStatusKey, returnStatusTone } from '@/utils/returns';

/** Return requests with their reason, units and status. */
defineProps<{ returns: ReturnSummary[]; showOrder?: boolean }>();
</script>
