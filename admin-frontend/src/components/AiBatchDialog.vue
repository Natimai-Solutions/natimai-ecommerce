<template>
  <q-dialog :model-value="modelValue" @update:model-value="emit('update:modelValue', $event)">
    <q-card class="app-dialog ai-batch" data-testid="ai-batch-dialog">
      <q-card-section class="app-dialog__head">
        <h2 class="app-dialog__title">{{ $t('ai_page.batch_title') }}</h2>
        <q-btn v-close-popup flat round dense icon="ph:x" :aria-label="$t('ai.close')" />
      </q-card-section>

      <q-card-section class="q-gutter-sm">
        <p class="text-subtle q-ma-none">{{ $t('ai_page.batch_hint') }}</p>

        <p v-if="handPicked" class="q-ma-none" data-testid="ai-batch-picked">
          {{ $t('ai_page.batch_picked', { n: selection.product_ids?.length ?? 0 }) }}
        </p>
        <template v-else>
          <q-select
            v-model="selection.category_id"
            outlined
            dense
            clearable
            emit-value
            map-options
            use-input
            input-debounce="0"
            :options="categoryShown"
            :label="$t('ai_page.f_category')"
            @filter="filterCategories"
          />
          <q-select
            v-model="selection.brand_id"
            outlined
            dense
            clearable
            emit-value
            map-options
            use-input
            input-debounce="0"
            :options="brandShown"
            :label="$t('ai_page.f_brand')"
            @filter="filterBrands"
          />
        </template>
        <q-select
          v-model="selection.filters"
          outlined
          dense
          multiple
          emit-value
          map-options
          use-chips
          :options="filterOptions"
          :label="$t('ai_page.f_content')"
        />
        <q-toggle v-model="selection.only_enriched" :label="$t('ai_page.only_enriched')" />
        <q-toggle v-model="selection.include_locked" :label="$t('ai_page.include_locked')" />
      </q-card-section>

      <q-card-section class="ai-batch__estimate" aria-live="polite">
        <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
        <q-linear-progress v-else-if="estimating && !estimate" indeterminate />
        <template v-if="estimate">
          <p class="ai-batch__items q-ma-none" data-testid="ai-batch-items">
            {{ $t('ai_page.batch_items', { n: estimate.items, max: estimate.max_items }) }}
          </p>
          <ul v-if="skipped > 0" class="ai-batch__skipped">
            <li v-for="line in skippedLines" :key="line.key">{{ line.text }}</li>
          </ul>
          <p class="q-ma-none">
            {{
              $t('ai_page.batch_cost', {
                cost: usd(estimate.estimated_usd),
                model: estimate.model,
              })
            }}
          </p>
          <p class="text-subtle q-ma-none">
            {{ $t('ai_page.batch_translation', { cost: usd(estimate.translation_usd) }) }}
          </p>
          <p class="text-subtle q-ma-none">
            {{
              $t('ai_page.batch_budget', {
                spent: usd(Number(estimate.spent_usd) + Number(estimate.reserved_usd)),
                budget: usd(estimate.budget_usd),
              })
            }}
          </p>
          <AppNotice v-if="!estimate.fits_budget" tone="warning" dense>
            {{ $t('ai_page.batch_over_budget') }}
          </AppNotice>
          <p class="text-subtle q-ma-none">{{ $t('ai_page.batch_delay') }}</p>
        </template>
      </q-card-section>

      <q-card-actions align="right">
        <q-btn v-close-popup flat no-caps :label="$t('common.cancel')" />
        <q-btn
          unelevated
          no-caps
          color="primary"
          :label="$t('ai_page.batch_send', { n: estimate?.items ?? 0 })"
          :loading="sending"
          :disable="!canSend"
          data-testid="ai-batch-send"
          @click="send"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';

import {
  AI_CONTENT_FILTERS,
  postAiBatch,
  type AiBatch,
  type AiBatchEstimate,
  type AiBatchSelection,
} from '@/api/ai';
import { listBrands } from '@/api/brands';
import { categoryPathOptions, listCategories } from '@/api/categories';
import { extractApiError } from '@/api/errors';
import { skippedTotal } from '@/utils/aiQueue';

type Option = { label: string; value: string };

const props = defineProps<{
  modelValue: boolean;
  /** What the batch starts from (the product list's selection or filters). */
  initial?: Partial<AiBatchSelection>;
}>();
const emit = defineEmits<{
  'update:modelValue': [value: boolean];
  sent: [batch: AiBatch];
}>();

const { t } = useI18n();
const $q = useQuasar();

function blank(): AiBatchSelection {
  return {
    category_id: null,
    brand_id: null,
    product_ids: [],
    only_enriched: false,
    include_locked: false,
    filters: [],
  };
}

const selection = reactive<AiBatchSelection>(blank());
const estimate = ref<AiBatchEstimate | null>(null);
const estimating = ref(false);
const sending = ref(false);
const error = ref<string | null>(null);

const handPicked = computed(() => (selection.product_ids?.length ?? 0) > 0);
const skipped = computed(() => (estimate.value ? skippedTotal(estimate.value.skipped) : 0));
const skippedLines = computed(() => {
  const s = estimate.value?.skipped;
  if (!s) return [];
  return (['insufficient_data', 'pending_draft', 'locked', 'in_progress'] as const)
    .filter((key) => (s[key] ?? 0) > 0)
    .map((key) => ({ key, text: t(`ai_page.skipped_${key}`, { n: s[key] ?? 0 }) }));
});
const canSend = computed(
  () =>
    !!estimate.value &&
    estimate.value.items > 0 &&
    estimate.value.fits_budget &&
    !estimating.value &&
    !error.value,
);

const filterOptions = computed(() =>
  AI_CONTENT_FILTERS.map((value) => ({ value, label: t(`ai_page.filter_${value}`) })),
);

function usd(value: string | number): string {
  return Number(value).toFixed(2);
}

// --- Category and brand pickers (loaded once) ---
const categoryAll = ref<Option[]>([]);
const categoryShown = ref<Option[]>([]);
const brandAll = ref<Option[]>([]);
const brandShown = ref<Option[]>([]);
let pickersLoaded = false;

async function loadPickers() {
  if (pickersLoaded) return;
  pickersLoaded = true;
  try {
    const [categories, brands] = await Promise.all([listCategories(), listBrands({})]);
    categoryAll.value = categoryPathOptions(categories);
    brandAll.value = brands.data
      .map((b) => ({ value: b.id, label: b.name }))
      .sort((a, b) => a.label.localeCompare(b.label));
    categoryShown.value = categoryAll.value;
    brandShown.value = brandAll.value;
  } catch {
    pickersLoaded = false; // the estimate reports what is wrong
  }
}

function narrow(all: Option[], needle: string): Option[] {
  const q = needle.trim().toLowerCase();
  return q ? all.filter((o) => o.label.toLowerCase().includes(q)) : all;
}
function filterCategories(val: string, update: (fn: () => void) => void) {
  update(() => (categoryShown.value = narrow(categoryAll.value, val)));
}
function filterBrands(val: string, update: (fn: () => void) => void) {
  update(() => (brandShown.value = narrow(brandAll.value, val)));
}

// --- Estimate (dry run), again on every change ---
let run = 0;
let timer: ReturnType<typeof setTimeout> | null = null;

async function refreshEstimate() {
  run += 1;
  const mine = run;
  estimating.value = true;
  error.value = null;
  try {
    const { estimate: e } = await postAiBatch({ ...selection }, true);
    if (mine === run) estimate.value = e;
  } catch (err) {
    if (mine === run) {
      estimate.value = null;
      error.value = extractApiError(err) ?? t('common.network_error');
    }
  } finally {
    if (mine === run) estimating.value = false;
  }
}

function scheduleEstimate() {
  if (timer !== null) clearTimeout(timer);
  timer = setTimeout(() => void refreshEstimate(), 300);
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) {
      run += 1;
      return;
    }
    Object.assign(selection, blank(), props.initial ?? {});
    estimate.value = null;
    error.value = null;
    if (!handPicked.value) void loadPickers();
    void refreshEstimate();
  },
  { immediate: true },
);

watch(
  () => [
    selection.category_id,
    selection.brand_id,
    selection.only_enriched,
    selection.include_locked,
    [...(selection.filters ?? [])].join(','),
  ],
  () => {
    if (props.modelValue) scheduleEstimate();
  },
);

async function send() {
  if (!canSend.value) return;
  sending.value = true;
  error.value = null;
  try {
    const created = await postAiBatch({ ...selection }, false);
    if (created.batch) {
      $q.notify({
        type: 'positive',
        message: t('ai_page.batch_sent', { n: created.batch.items_total }),
      });
      emit('sent', created.batch);
    }
    emit('update:modelValue', false);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    sending.value = false;
  }
}
</script>

<style scoped>
.ai-batch {
  width: 560px;
  max-width: 100%;
}
.ai-batch__estimate {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ai-batch__items {
  font-weight: 600;
}
.ai-batch__skipped {
  margin: 0;
  padding-left: 18px;
}
</style>
