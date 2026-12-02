<template>
  <section class="ai-tr" data-testid="ai-translations">
    <p class="text-subtle q-mt-none">{{ $t('ai_tr.hint') }}</p>

    <div class="ai-tr__filters">
      <q-btn-toggle
        v-model="entityType"
        no-caps
        dense
        unelevated
        toggle-color="primary"
        class="ai-tr__types"
        :options="typeOptions"
        data-testid="ai-tr-type"
      />
      <q-select
        v-model="status"
        outlined
        dense
        clearable
        emit-value
        map-options
        :options="statusOptions"
        :label="$t('ai_tr.f_status')"
      />
      <q-input
        v-model="search"
        outlined
        dense
        clearable
        debounce="300"
        :placeholder="$t('ai_tr.search')"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
    </div>

    <div class="ai-tr__actions">
      <q-btn
        unelevated
        no-caps
        color="primary"
        icon="ph:stack"
        :label="$t('ai_tr.batch_selected', { n: selected.length })"
        :disable="!selected.length || !!busy"
        :loading="busy === 'batch-selected'"
        data-testid="ai-tr-batch-selected"
        @click="
          batch(
            selected.map((row) => row.entity_id),
            'batch-selected',
          )
        "
      />
      <q-btn
        outline
        no-caps
        color="primary"
        icon="ph:stack"
        :label="$t('ai_tr.batch_all', { n: counts[entityType] ?? 0 })"
        :disable="!(counts[entityType] ?? 0) || !!busy"
        :loading="busy === 'batch-all'"
        data-testid="ai-tr-batch-all"
        @click="batch([], 'batch-all')"
      />
    </div>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <q-table
      v-model:selected="selected"
      flat
      bordered
      row-key="entity_id"
      selection="multiple"
      :rows="rows"
      :columns="columns"
      :loading="loading"
      :pagination="{ rowsPerPage: 0 }"
      hide-pagination
      :no-data-label="$t('ai_tr.empty')"
    >
      <template #body-cell-status="props">
        <q-td :props="props">
          <StatusTag
            :tone="props.row.status === 'stale' ? 'warn' : 'neutral'"
            :label="$t(`translations.st_${props.row.status}`)"
          />
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" class="text-right">
          <q-btn
            v-if="props.row.pending_draft_id"
            flat
            dense
            no-caps
            color="primary"
            icon="ph:sparkle"
            :label="$t('translations.ai_review')"
            @click="emit('review')"
          />
          <StatusTag
            v-else-if="props.row.in_progress"
            tone="warn"
            :label="$t('ai_tr.in_progress')"
          />
          <q-btn
            v-else
            flat
            dense
            no-caps
            color="primary"
            icon="ph:translate"
            :label="$t('ai.translation.propose')"
            :loading="busy === props.row.entity_id"
            :disable="!!busy"
            :data-testid="`ai-tr-propose-${props.row.entity_id}`"
            @click="propose(props.row)"
          />
        </q-td>
      </template>
    </q-table>
    <q-btn
      v-if="rows.length < total"
      flat
      no-caps
      class="q-mt-sm"
      :label="$t('ai_page.load_more')"
      :loading="loading"
      @click="load(true)"
    />
  </section>
</template>

<script setup lang="ts">
/**
 * The « Traductions » tab of /ai (lot 4): every text whose translation is
 * missing or stale, by type, proposed one by one or sent in a batch (half
 * price, effort low). Nothing is written before a person reviews the draft.
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';

import {
  AI_TRANSLATABLE_TYPES,
  listAiTranslations,
  postAiBatch,
  requestAiTranslation,
  type AiTranslatableType,
  type AiTranslationTodo,
} from '@/api/ai';
import { extractApiError } from '@/api/errors';

const emit = defineEmits<{ review: []; sent: [] }>();

const { t } = useI18n();
const $q = useQuasar();

const PAGE_SIZE = 100;
const entityType = ref<AiTranslatableType>('product');
const status = ref<'missing' | 'stale' | null>(null);
const search = ref<string | null>('');
const rows = ref<AiTranslationTodo[]>([]);
const total = ref(0);
const page = ref(1);
const counts = ref<Record<string, number>>({});
const selected = ref<AiTranslationTodo[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
/** What is being sent: a row's id, or a batch. */
const busy = ref<string | null>(null);
let run = 0;

const typeOptions = computed(() =>
  AI_TRANSLATABLE_TYPES.map((value) => ({
    value,
    label: `${t(`ai_tr.type.${value}`)} (${counts.value[value] ?? 0})`,
  })),
);
const statusOptions = computed(() =>
  (['missing', 'stale'] as const).map((value) => ({
    value,
    label: t(`translations.st_${value}`),
  })),
);
const columns = computed(() => [
  { name: 'label', label: t('ai_tr.col_text'), field: 'label', align: 'left' as const },
  { name: 'status', label: t('ai_tr.col_status'), field: 'status', align: 'left' as const },
  { name: 'actions', label: '', field: 'entity_id', align: 'right' as const },
]);

async function load(more = false) {
  run += 1;
  const mine = run;
  loading.value = true;
  error.value = null;
  const next = more ? page.value + 1 : 1;
  try {
    const data = await listAiTranslations({
      entity_type: entityType.value,
      status: status.value,
      q: search.value?.trim() || null,
      page: next,
      size: PAGE_SIZE,
    });
    if (mine !== run) return;
    page.value = next;
    total.value = data.total;
    counts.value = data.counts;
    rows.value = more ? [...rows.value, ...data.items] : data.items;
    if (!more) selected.value = [];
  } catch (err) {
    if (mine === run) error.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    if (mine === run) loading.value = false;
  }
}

watch([entityType, status, search], () => void load());

async function propose(row: AiTranslationTodo) {
  busy.value = row.entity_id;
  error.value = null;
  try {
    await requestAiTranslation(row.entity_type as AiTranslatableType, row.entity_id, {
      lang: row.lang,
    });
    row.in_progress = true;
    $q.notify({ type: 'info', message: t('ai.translation.queued') });
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    busy.value = null;
  }
}

/** Estimate a translation batch (the picked rows, or every text of the
 * type when `ids` is empty), confirm, send. */
async function batch(ids: string[], key: string) {
  busy.value = key;
  error.value = null;
  const selection = {
    only_enriched: false,
    include_locked: false,
    entity_type: entityType.value,
    entity_ids: ids,
  };
  try {
    const { estimate } = await postAiBatch(selection, true, 'translate');
    if (!estimate.items) {
      error.value = t('ai_tr.batch_nothing');
      return;
    }
    const skipped =
      estimate.skipped.pending_draft +
      estimate.skipped.in_progress +
      estimate.skipped.nothing_to_translate;
    const confirmed = await new Promise<boolean>((resolve) => {
      $q.dialog({
        title: t('ai_tr.batch_title'),
        message: t('ai_tr.batch_confirm', {
          n: estimate.items,
          cost: Number(estimate.estimated_usd).toFixed(2),
          skipped,
        }),
        cancel: true,
        persistent: true,
      })
        .onOk(() => resolve(true))
        .onCancel(() => resolve(false))
        .onDismiss(() => resolve(false));
    });
    if (!confirmed) return;
    const created = await postAiBatch(selection, false, 'translate');
    $q.notify({
      type: 'positive',
      message: t('ai_page.batch_sent', { n: created.batch?.items_total ?? 0 }),
    });
    emit('sent');
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    busy.value = null;
  }
}

onMounted(() => void load());
defineExpose({ load });
</script>

<style scoped>
.ai-tr__filters {
  display: grid;
  grid-template-columns: auto minmax(160px, 220px) minmax(180px, 1fr);
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}
@media (max-width: 1023px) {
  .ai-tr__filters {
    grid-template-columns: 1fr;
  }
}
.ai-tr__types {
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  flex-wrap: wrap;
}
.ai-tr__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
</style>
