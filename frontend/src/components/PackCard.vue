<template>
  <router-link
    :to="{ name: 'pack', params: { slug: pack.slug } }"
    class="pack-card"
    data-testid="pack-card"
  >
    <img
      v-if="pack.image"
      class="pack-card__image"
      :src="pack.image.src"
      :srcset="pack.image.srcset ?? undefined"
      sizes="(max-width: 599px) 100vw, 320px"
      :width="pack.image.width ?? undefined"
      :height="pack.image.height ?? undefined"
      alt=""
      loading="lazy"
    />
    <span class="pack-card__name">{{ pack.name }}</span>
    <span v-if="pack.summary" class="pack-card__summary">{{ pack.summary }}</span>
    <span class="pack-card__price">
      <template v-if="pack.price_from != null">
        {{ $t('pack.from') }}
        <span class="font-mono">{{ currency.format(String(pack.price_from)) }}</span>
      </template>
      <template v-else>{{ $t('pack.on_quote') }}</template>
    </span>
    <span v-if="Number(pack.discount_pct) > 0" class="pack-card__deal">{{
      $t('pack.discount_short', { pct: Number(pack.discount_pct) })
    }}</span>
    <span v-if="pack.lead_days != null" class="pack-card__lead" data-testid="pack-card-lead">
      <q-icon name="ph:truck" size="16px" />
      {{ $t('pack.lead_days', { n: pack.lead_days }, pack.lead_days) }}
    </span>
    <span class="pack-card__count">{{ $t('pack.n_parts', { n: pack.item_count }) }}</span>
  </router-link>
</template>

<script setup lang="ts">
import type { PackSummary } from '@/api/packs';
import { useCurrencyStore } from '@/stores/currency';

defineProps<{ pack: PackSummary }>();
const currency = useCurrencyStore();
</script>

<style scoped lang="scss">
.pack-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 16px;
  border: 1px solid var(--n-line);
  border-radius: 12px;
  background: var(--n-paper);
  color: inherit;
  text-decoration: none;
  transition: border-color 0.15s;

  &:hover,
  &:focus-visible {
    border-color: var(--q-primary);
  }
}

.pack-card__image {
  width: 100%;
  height: 160px;
  object-fit: contain;
  margin-bottom: 6px;
}

.pack-card__name {
  font-size: 17px;
  font-weight: 600;
}

.pack-card__summary {
  color: var(--n-ink-2);
  font-size: 14px;
}

.pack-card__price {
  margin-top: 4px;
  font-weight: 600;
}

.pack-card__deal {
  font-size: 13px;
  font-weight: 600;
  color: var(--n-ok);
}

.pack-card__lead {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  color: var(--n-ink-2);
}

.pack-card__count {
  font-size: 13px;
  color: var(--n-ink-2);
}
</style>
