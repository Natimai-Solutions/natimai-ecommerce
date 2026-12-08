<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('ai_page.title')">
      <template #hint>{{ $t('ai_page.hint') }}</template>
      <template #actions>
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="ph:stack"
          :label="$t('ai_page.new_batch')"
          data-testid="ai-new-batch"
          @click="openBatch({})"
        />
      </template>
    </PageHeader>

    <HelpPanel
      :title="$t('help.ai_title')"
      :items="helpItems"
      steps
      storage-key="ai_writing"
      class="q-mb-md"
    />

    <q-tabs v-model="tab" dense align="left" no-caps data-testid="ai-tabs">
      <q-tab name="review" data-testid="ai-tab-review">
        <span>{{ $t('ai_page.tab_review') }}</span>
        <q-badge v-if="aiPending.count > 0" rounded color="primary" class="q-ml-xs">
          {{ aiPending.count }}
        </q-badge>
      </q-tab>
      <q-tab
        name="translations"
        :label="$t('ai_page.tab_translations')"
        data-testid="ai-tab-translations"
      />
      <q-tab name="batches" :label="$t('ai_page.tab_batches')" data-testid="ai-tab-batches" />
      <q-tab name="costs" :label="$t('ai_page.tab_costs')" data-testid="ai-tab-costs" />
    </q-tabs>
    <q-separator class="q-mb-md" />

    <!-- ── Review queue ───────────────────────────────────────────── -->
    <section v-if="tab === 'review'" class="ai-review" data-testid="ai-review">
      <div class="ai-review__filters">
        <q-select
          v-model="filters.task"
          outlined
          dense
          clearable
          emit-value
          map-options
          :options="taskOptions"
          :label="$t('ai_page.f_task')"
        />
        <q-select
          v-model="filters.brand_id"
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
        <q-select
          v-model="filters.category_id"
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
          v-model="filters.warning"
          outlined
          dense
          clearable
          emit-value
          map-options
          :options="warningOptions"
          :label="$t('ai_page.f_warning')"
        />
        <q-chip
          v-if="filters.batch_id"
          removable
          dense
          icon="ph:stack"
          @remove="filters.batch_id = null"
        >
          {{ $t('ai_page.f_batch', { id: filters.batch_id.slice(0, 8) }) }}
        </q-chip>
      </div>
      <p class="text-subtle q-mt-sm q-mb-md">{{ $t('ai_page.keys_hint') }}</p>

      <AppNotice v-if="queueError" tone="error" class="q-mb-md">{{ queueError }}</AppNotice>

      <div class="ai-review__body">
        <aside class="ai-review__list app-panel">
          <p class="ai-review__count q-ma-none">
            {{ $t('ai_page.queue_count', { n: queueTotal }) }}
          </p>
          <q-linear-progress v-if="queueLoading" indeterminate />
          <q-list separator dense>
            <q-item
              v-for="(item, i) in queue"
              :key="item.id"
              clickable
              :active="i === current"
              active-class="ai-review__item--active"
              :data-testid="`ai-queue-${i}`"
              @click="select(i)"
            >
              <q-item-section>
                <q-item-label lines="1">{{ item.entity_label ?? item.entity_id }}</q-item-label>
                <q-item-label caption>
                  {{ taskLabel(item.task) }} ·
                  {{ new Date(item.created_at).toLocaleDateString(intlLocale()) }}
                </q-item-label>
              </q-item-section>
              <q-item-section v-if="blockingCount(item) > 0" side>
                <q-icon name="ph:warning" color="warning">
                  <q-tooltip>{{ $t('ai.blocked') }}</q-tooltip>
                </q-icon>
              </q-item-section>
            </q-item>
          </q-list>
          <p v-if="!queueLoading && queue.length === 0" class="text-subtle q-pa-md q-ma-none">
            {{ $t('ai_page.queue_empty') }}
          </p>
          <q-btn
            v-if="queue.length < queueTotal"
            flat
            no-caps
            class="full-width"
            :label="$t('ai_page.load_more')"
            :loading="queueLoading"
            @click="loadQueue(true)"
          />
        </aside>

        <div class="ai-review__detail">
          <AppNotice v-if="reviewError" tone="error" dense class="q-mb-sm">
            {{ reviewError }}
          </AppNotice>
          <q-linear-progress v-if="detailLoading" indeterminate class="q-mb-sm" />
          <template v-if="detail">
            <h2 class="ai-review__title">
              {{ queue[current]?.entity_label ?? detail.entity_id }}
              <router-link
                v-if="detail.entity_type === 'product'"
                :to="{ path: '/products', query: { edit: detail.entity_id } }"
                class="ai-review__open"
              >
                {{ $t('ai_page.open_product') }}
              </router-link>
            </h2>
            <AiDraftCompare
              ref="compare"
              :draft="detail"
              :busy="deciding"
              :can-force="canForce"
              :field-label="fieldLabel"
              :translatable="detail.kind !== 'translate'"
              :with-facts="detail.kind !== 'translate'"
              @accept="onAccept"
              @reject="onReject"
              @regenerate="onRegenerate"
            />
          </template>
        </div>
      </div>
    </section>

    <!-- ── Translations (lot 4) ───────────────────────────────────── -->
    <AiTranslationsPanel
      v-else-if="tab === 'translations'"
      @review="reviewTranslations"
      @sent="onBatchSent"
    />

    <!-- ── Batches ────────────────────────────────────────────────── -->
    <section v-else-if="tab === 'batches'" data-testid="ai-batches">
      <AppNotice v-if="batchError" tone="error" class="q-mb-md">{{ batchError }}</AppNotice>
      <q-table
        flat
        bordered
        row-key="id"
        :rows="batchRows"
        :columns="batchColumns"
        :loading="batchLoading"
        :pagination="{ rowsPerPage: 0 }"
        hide-pagination
        :no-data-label="$t('ai_page.batches_empty')"
      >
        <template #body-cell-status="props">
          <q-td :props="props">
            <StatusTag
              :tone="batchTone(props.row.status)"
              :label="$t(`ai_page.batch_status.${props.row.status}`)"
            />
            <div v-if="props.row.error_code" class="text-subtle text-caption">
              {{ errorText(props.row.error_code) }}
            </div>
          </q-td>
        </template>
        <template #body-cell-progress="props">
          <q-td :props="props">
            {{
              $t('ai_page.batch_progress', {
                ok: props.row.succeeded_count,
                total: props.row.items_total,
                waiting: batchWaiting(props.row),
              })
            }}
            <div v-if="problems(props.row) > 0" class="text-caption text-negative">
              {{ $t('ai_page.batch_problems', { n: problems(props.row) }) }}
            </div>
          </q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" class="text-right">
            <q-btn
              v-if="props.row.pending_drafts > 0"
              flat
              dense
              no-caps
              color="primary"
              :label="$t('ai_page.batch_review', { n: props.row.pending_drafts })"
              @click="reviewBatch(props.row.id)"
            />
            <q-btn
              flat
              dense
              no-caps
              :label="$t('ai_page.batch_detail')"
              @click="openDetail(props.row.id)"
            />
            <q-btn
              v-if="AI_OPEN_BATCH_STATUSES.has(props.row.status)"
              flat
              dense
              no-caps
              color="negative"
              :label="$t('ai_page.batch_cancel')"
              :loading="acting === props.row.id"
              @click="cancel(props.row)"
            />
            <q-btn
              v-else-if="props.row.resubmittable > 0"
              flat
              dense
              no-caps
              :label="$t('ai_page.batch_resubmit', { n: props.row.resubmittable })"
              :loading="acting === props.row.id"
              @click="resubmit(props.row)"
            />
          </q-td>
        </template>
      </q-table>
      <q-btn
        v-if="batchRows.length < batchTotal"
        flat
        no-caps
        class="q-mt-sm"
        :label="$t('ai_page.load_more')"
        :loading="batchLoading"
        @click="loadBatches(true)"
      />
    </section>

    <!-- ── Costs ──────────────────────────────────────────────────── -->
    <section v-else data-testid="ai-costs">
      <AppNotice v-if="usageError" tone="error" class="q-mb-md">{{ usageError }}</AppNotice>
      <q-linear-progress v-if="usageLoading && !usage" indeterminate />
      <template v-if="usage">
        <div class="app-panel ai-costs__gauge">
          <div class="row items-center justify-between">
            <strong>{{ $t('ai_page.month', { month: usage.month }) }}</strong>
            <StatusTag :tone="gaugeTone" :label="`${gauge} %`" />
          </div>
          <q-linear-progress
            :value="gauge / 100"
            size="12px"
            rounded
            :color="gaugeTone === 'ok' ? 'positive' : gaugeTone === 'warn' ? 'warning' : 'negative'"
            class="q-my-sm"
          />
          <p class="q-ma-none">
            {{
              $t('ai_page.month_spent', {
                spent: usd(usage.spent_usd),
                reserved: usd(usage.reserved_usd),
                budget: usd(usage.budget_usd),
              })
            }}
          </p>
        </div>

        <div class="ai-costs__tiles">
          <div class="app-panel ai-costs__tile">
            <span class="text-subtle">{{ $t('ai_page.drafts_pending') }}</span>
            <span class="ai-costs__value font-mono">{{ usage.drafts_pending }}</span>
          </div>
          <div class="app-panel ai-costs__tile">
            <span class="text-subtle">{{ $t('ai_page.drafts_reviewed') }}</span>
            <span class="ai-costs__value font-mono">{{ usage.drafts_reviewed }}</span>
          </div>
          <div class="app-panel ai-costs__tile">
            <span class="text-subtle">{{ $t('ai_page.edit_rate') }}</span>
            <span class="ai-costs__value font-mono">
              {{ usage.edit_rate === null ? '—' : `${Math.round(usage.edit_rate * 100)} %` }}
            </span>
            <span class="text-subtle text-caption">
              {{
                $t('ai_page.edit_rate_hint', {
                  edited: usage.fields_edited,
                  kept: usage.fields_accepted,
                })
              }}
            </span>
          </div>
          <div class="app-panel ai-costs__tile">
            <span class="text-subtle">{{ $t('ai_page.median_review') }}</span>
            <span class="ai-costs__value font-mono">
              {{ formatDuration(usage.median_review_seconds) }}
            </span>
          </div>
        </div>

        <div class="ai-costs__breakdowns">
          <div v-for="block in breakdowns" :key="block.title" class="app-panel">
            <h3 class="ai-costs__title">{{ block.title }}</h3>
            <p v-if="!block.lines.length" class="text-subtle q-ma-none">—</p>
            <table v-else class="ai-costs__table">
              <tbody>
                <tr v-for="line in block.lines" :key="line.key">
                  <td>{{ block.label(line.key) }}</td>
                  <td class="font-mono text-right">{{ line.count }}</td>
                  <td class="font-mono text-right">{{ usd(line.cost_usd) }} USD</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </section>

    <AiBatchDialog v-model="batchDialog" :initial="batchInitial" @sent="onBatchSent" />

    <q-dialog v-model="detailDialog">
      <q-card class="app-dialog ai-detail">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ $t('ai_page.detail_title', { id: batchDetail?.id.slice(0, 8) ?? '' }) }}
          </h2>
          <q-btn v-close-popup flat round dense icon="ph:x" :aria-label="$t('ai.close')" />
        </q-card-section>
        <q-card-section>
          <q-linear-progress v-if="!batchDetail" indeterminate />
          <q-list v-else separator dense>
            <q-item v-for="item in batchDetail.items" :key="item.generation_id">
              <q-item-section>
                <q-item-label lines="1">{{ item.entity_label ?? item.entity_id }}</q-item-label>
                <q-item-label v-if="item.error_code" caption>
                  {{ errorText(item.error_code) }}
                </q-item-label>
              </q-item-section>
              <q-item-section side>
                <StatusTag
                  :tone="itemTone(item.status)"
                  :label="$t(`ai_page.item_status.${item.status}`)"
                />
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { apiErrorText, intlLocale } from '@app/utils';

import {
  AI_OPEN_BATCH_STATUSES,
  acceptAiDraft,
  cancelAiBatch,
  getAiBatch,
  getAiDraft,
  getAiUsage,
  listAiBatches,
  listAiDrafts,
  rejectAiDraft,
  requestAiDraft,
  requestAiTranslation,
  resubmitAiBatch,
  type AiBatch,
  type AiBatchDetail,
  type AiBatchSelection,
  type AiDraft,
  type AiTask,
  type AiUsage,
} from '@/api/ai';
import { listBrands } from '@/api/brands';
import { categoryPathOptions, listCategories } from '@/api/categories';
import { apiErrorCode, extractApiError } from '@/api/errors';
import AiBatchDialog from '@/components/AiBatchDialog.vue';
import AiDraftCompare from '@/components/AiDraftCompare.vue';
import AiTranslationsPanel from '@/components/AiTranslationsPanel.vue';
import HelpPanel from '@/components/HelpPanel.vue';
import PageHeader from '@/components/PageHeader.vue';
import { currentLocale } from '@/i18n/global';
import { useAiPendingStore } from '@/stores/aiPending';
import {
  batchTone,
  batchWaiting,
  budgetPct,
  budgetTone,
  formatDuration,
  indexAfterRemoval,
  moveIndex,
  reviewAction,
} from '@/utils/aiQueue';
import { aiHelp } from '@/utils/helpTopics';

type Tab = 'review' | 'translations' | 'batches' | 'costs';
type Option = { label: string; value: string };

const { t } = useI18n();
const $q = useQuasar();
const route = useRoute();
const router = useRouter();
const aiPending = useAiPendingStore();

const TABS: Tab[] = ['review', 'translations', 'batches', 'costs'];
const tab = ref<Tab>(TABS.includes(route.query.tab as Tab) ? (route.query.tab as Tab) : 'review');
watch(tab, (value) => {
  void router.replace({ query: { ...route.query, tab: value } });
  if (value === 'batches') void loadBatches();
  if (value === 'costs') void loadUsage();
});

const helpItems = computed(() =>
  aiHelp(t, tab.value === 'batches' ? 'batch' : tab.value === 'review' ? 'review' : 'publish'),
);

function usd(value: string | number): string {
  return Number(value).toFixed(2);
}
function errorText(code: string): string {
  return apiErrorText(code, null, currentLocale()) ?? code;
}

const TASKS: AiTask[] = ['product_sheet', 'brand_sheet', 'brand_highlight', 'translate'];
const taskOptions = computed(() =>
  TASKS.map((value) => ({ value, label: t(`ai_page.task.${value}`) })),
);
function taskLabel(task: string | null | undefined): string {
  if (!task) return '—';
  const key = `ai_page.task.${task}`;
  const text = t(key);
  return text === key ? task : text;
}

const WARNING_CODES = [
  'placeholder',
  'unsupported_claim',
  'number_not_in_facts',
  'reference_not_in_facts',
  'brand_not_in_facts',
  'unsupported_compatibility',
  'service_claim_without_fact',
  'price',
  'contact',
  'too_long',
  'source_overlap',
  'language',
  'source_suspicious',
  // translations (lot 4)
  'number_mismatch',
  'reference_mismatch',
  'glossary_term_missing',
  'item_count_mismatch',
  'not_translated',
  'html_removed',
];
const warningOptions = computed(() => [
  { value: 'blocking', label: t('ai_page.warning_blocking') },
  ...WARNING_CODES.map((code) => ({
    value: code,
    label: t(`ai.warning.${code}`, { detail: '…' }),
  })),
]);

/* Fields of every task: the product form's labels, the brand screen's. */
const FIELD_LABELS: Record<string, string> = {
  name: 'product_form.f_name',
  description: 'product_form.f_description',
  long_description: 'product_form.f_long_description',
  features: 'product_form.f_features',
  seo_title: 'product_form.f_seo_title',
  seo_description: 'product_form.f_seo_description',
  quote_title: 'brands.quote_title',
  quote_text: 'brands.quote_text',
  label: 'brands.pick_label',
  pitch: 'brands.pick_pitch',
  // blog article (lot 4, translations)
  title: 'ai.field.title',
  excerpt: 'ai.field.excerpt',
  body_html: 'ai.field.body_html',
};
function fieldLabel(field: string): string {
  if (field.startsWith('product_label:')) return t('ai.field.product_label');
  const key = FIELD_LABELS[field];
  return key ? t(key) : field;
}

// --- Brand and category pickers ---
const brandAll = ref<Option[]>([]);
const brandShown = ref<Option[]>([]);
const categoryAll = ref<Option[]>([]);
const categoryShown = ref<Option[]>([]);

async function loadPickers() {
  try {
    const [brands, categories] = await Promise.all([listBrands({}), listCategories()]);
    brandAll.value = brands.data
      .map((b) => ({ value: b.id, label: b.name }))
      .sort((a, b) => a.label.localeCompare(b.label));
    categoryAll.value = categoryPathOptions(categories);
    brandShown.value = brandAll.value;
    categoryShown.value = categoryAll.value;
  } catch {
    // Filters stay empty; the queue itself reports a server problem.
  }
}
function narrow(all: Option[], needle: string): Option[] {
  const q = needle.trim().toLowerCase();
  return q ? all.filter((o) => o.label.toLowerCase().includes(q)) : all;
}
function filterBrands(val: string, update: (fn: () => void) => void) {
  update(() => (brandShown.value = narrow(brandAll.value, val)));
}
function filterCategories(val: string, update: (fn: () => void) => void) {
  update(() => (categoryShown.value = narrow(categoryAll.value, val)));
}

// --- Review queue ---
const PAGE_SIZE = 50;
const filters = reactive<{
  task: string | null;
  brand_id: string | null;
  category_id: string | null;
  warning: string | null;
  batch_id: string | null;
}>({
  task: null,
  brand_id: null,
  category_id: null,
  warning: null,
  batch_id: typeof route.query.batch === 'string' ? route.query.batch : null,
});
const queue = ref<AiDraft[]>([]);
const queueTotal = ref(0);
const queuePage = ref(1);
const queueLoading = ref(false);
const queueError = ref<string | null>(null);
const current = ref(-1);
const detail = ref<AiDraft | null>(null);
const detailLoading = ref(false);
const deciding = ref(false);
const canForce = ref(false);
const reviewError = ref<string | null>(null);
const compare = ref<InstanceType<typeof AiDraftCompare> | null>(null);
let queueRun = 0;
let detailRun = 0;

async function loadQueue(more = false) {
  queueRun += 1;
  const mine = queueRun;
  queueLoading.value = true;
  queueError.value = null;
  const page = more ? queuePage.value + 1 : 1;
  try {
    const data = await listAiDrafts({
      status: 'proposed',
      ...filters,
      // The oldest first: a batch is reviewed in the order it was written.
      oldest_first: true,
      page,
      size: PAGE_SIZE,
    });
    if (mine !== queueRun) return;
    queuePage.value = page;
    queueTotal.value = data.total;
    queue.value = more ? [...queue.value, ...data.items] : data.items;
    if (!more) await select(queue.value.length ? 0 : -1);
  } catch (err) {
    if (mine === queueRun) queueError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    if (mine === queueRun) queueLoading.value = false;
  }
}

watch(
  () => ({ ...filters }),
  () => void loadQueue(),
);

async function select(index: number) {
  detailRun += 1;
  const mine = detailRun;
  current.value = index;
  canForce.value = false;
  reviewError.value = null;
  const item = queue.value[index];
  if (!item) {
    detail.value = null;
    return;
  }
  // Another draft: drop the previous one at once so its fields never show
  // (or get accepted) under this item's title. The same draft reloading
  // (the queue refreshed) stays on screen.
  if (detail.value?.id !== item.id) detail.value = null;
  detailLoading.value = true;
  try {
    const full = await getAiDraft(item.id);
    if (mine === detailRun) detail.value = full;
  } catch (err) {
    if (mine === detailRun) {
      detail.value = null;
      reviewError.value = extractApiError(err) ?? t('common.network_error');
    }
  } finally {
    if (mine === detailRun) detailLoading.value = false;
  }
}

/** The draft on screen is the selected queue item (not a previous one still loading). */
function detailIsCurrent(): boolean {
  return !!detail.value && detail.value.id === queue.value[current.value]?.id;
}

/** The reviewed draft leaves the queue; the next one shows. */
async function dropCurrent() {
  const index = current.value;
  queue.value = queue.value.filter((_, i) => i !== index);
  queueTotal.value = Math.max(0, queueTotal.value - 1);
  void aiPending.refresh();
  await select(indexAfterRemoval(index, queue.value.length));
}

/**
 * The draft was settled elsewhere (brand or product form, another tab): this
 * queue was stale. Said once, the draft leaves the list, the counter refreshes.
 */
async function droppedWhenClosed(err: unknown): Promise<boolean> {
  if (apiErrorCode(err) !== 'ai.draft.closed') return false;
  $q.notify({ type: 'info', message: extractApiError(err) ?? t('common.network_error') });
  await dropCurrent();
  return true;
}

async function onAccept(
  fields: Record<string, string | string[] | null>,
  force: boolean,
  translate = false,
) {
  if (!detail.value || !detailIsCurrent()) return;
  deciding.value = true;
  reviewError.value = null;
  try {
    const done = await acceptAiDraft(detail.value.id, fields, force, translate);
    $q.notify({ type: 'positive', message: t('ai.accepted') });
    if (done.translation_generation_id) {
      $q.notify({ type: 'info', message: t('ai.translation.queued') });
    } else if (done.translation_error) {
      $q.notify({ type: 'warning', message: errorText(done.translation_error) });
    }
    await dropCurrent();
  } catch (err) {
    if (await droppedWhenClosed(err)) return;
    reviewError.value = extractApiError(err) ?? t('common.network_error');
    canForce.value = apiErrorCode(err) === 'ai.draft.conflict';
  } finally {
    deciding.value = false;
  }
}

async function onReject() {
  if (!detail.value || !detailIsCurrent()) return;
  deciding.value = true;
  reviewError.value = null;
  try {
    await rejectAiDraft(detail.value.id);
    $q.notify({ type: 'info', message: t('ai.rejected') });
    await dropCurrent();
  } catch (err) {
    if (await droppedWhenClosed(err)) return;
    reviewError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    deciding.value = false;
  }
}

/** A new proposal one by one: it replaces this draft once written. */
async function onRegenerate(instructions: string, humanFacts?: string) {
  const item = queue.value[current.value];
  if (!detail.value || !item || !detailIsCurrent()) return;
  const task = (item.task as AiTask | null) ?? 'product_sheet';
  // A blog assist answers the article form and leaves no draft here.
  if (task === 'blog_assist') return;
  deciding.value = true;
  reviewError.value = null;
  try {
    if (task === 'translate' || detail.value.kind === 'translate') {
      await requestAiTranslation(detail.value.entity_type, detail.value.entity_id, {
        lang: detail.value.lang,
        instructions,
      });
    } else {
      await requestAiDraft(task, {
        entity_id: detail.value.entity_id,
        instructions,
        human_facts: humanFacts ?? null,
      });
    }
    $q.notify({ type: 'info', message: t('ai_page.regenerating') });
    queue.value = queue.value.filter((_, i) => i !== current.value);
    queueTotal.value = Math.max(0, queueTotal.value - 1);
    await select(indexAfterRemoval(current.value, queue.value.length));
  } catch (err) {
    reviewError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    deciding.value = false;
  }
}

function blockingCount(item: AiDraft): number {
  return item.warnings.filter((w) => w.blocking).length;
}

function onKey(event: KeyboardEvent) {
  if (tab.value !== 'review' || batchDialog.value || detailDialog.value) return;
  const action = reviewAction(event);
  if (!action || deciding.value) return;
  event.preventDefault();
  if (action === 'accept') compare.value?.submit();
  else if (action === 'reject') void onReject();
  else void select(moveIndex(current.value, queue.value.length, action));
}

// --- Batches ---
const batchRows = ref<AiBatch[]>([]);
const batchTotal = ref(0);
const batchPage = ref(1);
const batchLoading = ref(false);
const batchError = ref<string | null>(null);
const acting = ref<string | null>(null);
const batchDialog = ref(false);
const batchInitial = ref<Partial<AiBatchSelection>>({});
const detailDialog = ref(false);
const batchDetail = ref<AiBatchDetail | null>(null);
let refreshTimer: ReturnType<typeof setInterval> | null = null;

const batchColumns = computed(() => [
  {
    name: 'created_at',
    label: t('ai_page.col_created'),
    field: (row: AiBatch) => new Date(row.created_at).toLocaleString(intlLocale()),
    align: 'left' as const,
  },
  { name: 'status', label: t('ai_page.col_status'), field: 'status', align: 'left' as const },
  { name: 'progress', label: t('ai_page.col_items'), field: 'items_total', align: 'left' as const },
  {
    name: 'cost',
    label: t('ai_page.col_cost'),
    field: (row: AiBatch) => `${usd(row.cost_usd ?? row.reserved_usd)} USD`,
    align: 'right' as const,
  },
  { name: 'actions', label: '', field: 'id', align: 'right' as const },
]);

function problems(row: AiBatch): number {
  return row.failed_count + row.expired_count + row.refused_count;
}

function itemTone(status: string): 'ok' | 'warn' | 'danger' | 'neutral' {
  if (status === 'succeeded') return 'ok';
  if (status === 'queued' || status === 'running') return 'warn';
  if (status === 'failed' || status === 'refused') return 'danger';
  return 'neutral';
}

async function loadBatches(more = false) {
  batchLoading.value = true;
  batchError.value = null;
  const page = more ? batchPage.value + 1 : 1;
  try {
    const data = await listAiBatches(page, 20);
    batchPage.value = page;
    batchTotal.value = data.total;
    batchRows.value = more ? [...batchRows.value, ...data.items] : data.items;
  } catch (err) {
    batchError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    batchLoading.value = false;
  }
}

function openBatch(initial: Partial<AiBatchSelection>) {
  batchInitial.value = initial;
  batchDialog.value = true;
}

function onBatchSent() {
  tab.value = 'batches';
  void loadBatches();
}

async function openDetail(id: string) {
  batchDetail.value = null;
  detailDialog.value = true;
  try {
    batchDetail.value = await getAiBatch(id);
  } catch (err) {
    detailDialog.value = false;
    batchError.value = extractApiError(err) ?? t('common.network_error');
  }
}

/** The translation drafts waiting for review. */
function reviewTranslations() {
  filters.task = 'translate';
  tab.value = 'review';
}

function reviewBatch(id: string) {
  filters.batch_id = id;
  tab.value = 'review';
}

async function cancel(row: AiBatch) {
  acting.value = row.id;
  batchError.value = null;
  try {
    await cancelAiBatch(row.id);
    $q.notify({ type: 'info', message: t('ai_page.batch_canceled') });
    await loadBatches();
  } catch (err) {
    batchError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    acting.value = null;
  }
}

async function resubmit(row: AiBatch) {
  acting.value = row.id;
  batchError.value = null;
  try {
    const created = await resubmitAiBatch(row.id);
    $q.notify({
      type: 'positive',
      message: t('ai_page.batch_sent', { n: created.batch?.items_total ?? 0 }),
    });
    await loadBatches();
  } catch (err) {
    batchError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    acting.value = null;
  }
}

// --- Costs ---
const usage = ref<AiUsage | null>(null);
const usageLoading = ref(false);
const usageError = ref<string | null>(null);
const gauge = computed(() =>
  usage.value
    ? budgetPct(usage.value.spent_usd, usage.value.reserved_usd, usage.value.budget_usd)
    : 0,
);
const gaugeTone = computed(() => budgetTone(gauge.value, usage.value?.alert_pct ?? 80));
const breakdowns = computed(() => {
  const u = usage.value;
  if (!u) return [];
  return [
    { title: t('ai_page.by_task'), lines: u.by_task, label: taskLabel },
    { title: t('ai_page.by_model'), lines: u.by_model, label: (key: string) => key },
    {
      title: t('ai_page.by_mode'),
      lines: u.by_mode,
      label: (key: string) => {
        const k = `ai_page.mode.${key}`;
        const text = t(k);
        return text === k ? key : text;
      },
    },
  ];
});

async function loadUsage() {
  usageLoading.value = true;
  usageError.value = null;
  try {
    usage.value = await getAiUsage();
  } catch (err) {
    usageError.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    usageLoading.value = false;
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKey);
  void loadPickers();
  void loadQueue();
  if (tab.value === 'batches') void loadBatches();
  if (tab.value === 'costs') void loadUsage();
  // Open batches move at Anthropic's pace: refresh them while shown.
  refreshTimer = setInterval(() => {
    if (document.visibilityState !== 'visible' || tab.value !== 'batches') return;
    if (batchRows.value.some((b) => AI_OPEN_BATCH_STATUSES.has(b.status))) void loadBatches();
  }, 30_000);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
  if (refreshTimer !== null) clearInterval(refreshTimer);
  queueRun += 1;
  detailRun += 1;
});
</script>

<style scoped>
.ai-review__filters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px;
  align-items: center;
}
.ai-review__body {
  display: grid;
  grid-template-columns: minmax(220px, 300px) 1fr;
  gap: 16px;
  align-items: start;
}
@media (max-width: 1023px) {
  .ai-review__body {
    grid-template-columns: 1fr;
  }
}
.ai-review__list {
  max-height: 75vh;
  overflow-y: auto;
  padding: 0;
}
.ai-review__count {
  padding: 8px 12px;
  font-weight: 600;
}
.ai-review__item--active {
  background: var(--n-accent-soft);
}
.ai-review__title {
  font-size: 1.1rem;
  margin: 0 0 12px;
  display: flex;
  gap: 12px;
  align-items: baseline;
  flex-wrap: wrap;
}
.ai-review__open {
  font-size: 0.85rem;
  font-weight: 400;
}
.ai-costs__gauge {
  margin-bottom: 16px;
}
.ai-costs__tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.ai-costs__tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ai-costs__value {
  font-size: 1.4rem;
}
.ai-costs__breakdowns {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 12px;
}
.ai-costs__title {
  font-size: 1rem;
  margin: 0 0 8px;
}
.ai-costs__table {
  width: 100%;
  border-collapse: collapse;
}
.ai-costs__table td {
  padding: 4px 0;
}
.ai-detail {
  width: 640px;
  max-width: 100%;
}
</style>
