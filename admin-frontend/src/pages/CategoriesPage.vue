<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('categories.title')">
      <template #hint>
        {{ $t('categories.hint') }}
      </template>
      <template #actions>
        <q-toggle v-model="showMerged" :label="$t('categories.show_merged')" />
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="loading"
          @click="load"
        />
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('categories.new')"
          data-testid="category-create"
          @click="openCreate"
        />
      </template>
    </PageHeader>

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <div class="admin-toolbar justify-end">
      <ColumnChooser
        :options="columnView.options.value"
        :hidden="columnView.hidden.value"
        @toggle="columnView.setHidden"
        @reset="columnView.reset"
      />
    </div>

    <q-table
      :rows="visibleRows"
      :columns="columns"
      :visible-columns="columnView.visibleColumns.value"
      row-key="id"
      :loading="loading"
      flat
      bordered
      :rows-per-page-options="[0]"
      hide-pagination
      @row-click="onRowClick"
    >
      <template #body-cell-title="props">
        <q-td :props="props">
          <!-- Arbre : une sous-catégorie est décalée sous son parent. -->
          <div
            class="category-row"
            :style="{ paddingLeft: `${Math.min(props.row.depth, 6) * 20}px` }"
            :data-depth="props.row.depth"
          >
            <q-icon
              v-if="props.row.depth > 0"
              name="ph:arrow-elbow-down-right"
              size="14px"
              class="text-subtle q-mr-xs"
            />
            <div>
              <div class="text-body2">
                <RowLink
                  v-if="!props.row.merged_into_id"
                  :title="props.row.title"
                  @open="openEdit(props.row)"
                  >{{ props.row.title }}</RowLink
                >
                <template v-else>{{ props.row.title }}</template>
                <q-icon
                  v-if="props.row.mirror_of_id"
                  name="ph:arrow-square-out"
                  size="14px"
                  class="text-muted q-ml-xs"
                  :title="
                    $t('categories.mirror_badge', { path: props.row.mirror_of_path.join(' › ') })
                  "
                />
                <span v-if="props.row.children_count" class="text-caption text-muted">
                  · {{ $t('categories.children_n', { n: props.row.children_count }) }}
                </span>
                <span v-if="props.row.mirror_count" class="text-caption text-muted">
                  · {{ $t('categories.mirrors_n', { n: props.row.mirror_count }) }}
                </span>
              </div>
              <div
                v-if="props.row.display_name && !props.row.mirror_of_id"
                class="text-caption text-muted"
              >
                {{ $t('categories.original_name', { name: props.row.name }) }}
              </div>
              <div v-if="props.row.depth > 0" class="text-caption text-subtle">
                {{ props.row.path.slice(0, -1).join(' › ') }}
              </div>
            </div>
          </div>
        </q-td>
      </template>
      <template #body-cell-status="props">
        <q-td :props="props">
          <StatusTag
            v-if="props.row.merged_into_id"
            tone="neutral"
            icon="ph:git-merge"
            :label="$t('categories.merged_into', { name: props.row.merged_into_name ?? '?' })"
          />
          <StatusTag
            v-else-if="props.row.mirror_of_id"
            :tone="props.row.is_active && mirrorTargetShown(props.row) ? 'neutral' : 'warn'"
            icon="ph:arrow-square-out"
            :label="$t('categories.mirror_badge', { path: props.row.mirror_of_path.join(' › ') })"
            :title="
              mirrorTargetShown(props.row) ? undefined : $t('categories.mirror_target_hidden')
            "
          />
          <StatusTag
            v-else-if="props.row.is_active"
            tone="ok"
            icon="ph:check-circle"
            :label="$t('categories.active')"
          />
          <StatusTag
            v-else
            tone="neutral"
            icon="ph:minus-circle"
            :label="$t('categories.inactive')"
          />
        </q-td>
      </template>
      <template #body-cell-sources="props">
        <q-td :props="props">
          <div v-if="props.row.supplier_sources.length" class="category-sources">
            <q-chip
              v-for="source in props.row.supplier_sources"
              :key="source"
              dense
              size="sm"
              icon="ph:storefront"
              :label="source"
            />
          </div>
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-customs="props">
        <q-td :props="props">
          <span v-if="props.row.default_customs_rate_pct" class="font-mono"
            >{{ props.row.default_customs_rate_pct }} %</span
          >
          <span
            v-else-if="props.row.inherited_customs_rate_pct"
            class="font-mono text-muted"
            :title="
              $t('categories.inherited_from', { name: props.row.inherited_customs_rate_from })
            "
            >{{ props.row.inherited_customs_rate_pct }} %
            <q-icon name="ph:arrow-bend-left-up" size="12px"
          /></span>
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-tax="props">
        <q-td :props="props">
          <span v-if="props.row.default_tax_rate_id">{{
            taxLabel(props.row.default_tax_rate_id)
          }}</span>
          <span
            v-else-if="props.row.inherited_tax_rate_id"
            class="text-muted"
            :title="$t('categories.inherited_from', { name: props.row.inherited_tax_rate_from })"
            >{{ taxLabel(props.row.inherited_tax_rate_id) }}
            <q-icon name="ph:arrow-bend-left-up" size="12px"
          /></span>
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-margin="props">
        <q-td :props="props">
          <span v-if="props.row.default_margin_rate_pct" class="font-mono"
            >{{ props.row.default_margin_rate_pct }} %</span
          >
          <span
            v-else-if="props.row.inherited_margin_rate_pct"
            class="font-mono text-muted"
            :title="$t('categories.inherited_from', { name: props.row.inherited_margin_rate_from })"
            >{{ props.row.inherited_margin_rate_pct }} %
            <q-icon name="ph:arrow-bend-left-up" size="12px"
          /></span>
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" class="table-actions-cell">
          <RowActionsMenu v-if="!props.row.merged_into_id" :loading="busyIds.has(props.row.id)">
            <RowAction
              icon="ph:pencil-simple"
              :label="$t('categories.edit')"
              @click="openEdit(props.row)"
            />
            <RowAction
              v-if="!props.row.mirror_of_id"
              icon="ph:git-merge"
              :label="$t('categories.merge_into')"
              @click="openMerge(props.row)"
            />
            <RowAction
              :icon="props.row.is_active ? 'ph:eye-slash' : 'ph:eye'"
              :label="props.row.is_active ? $t('categories.disable') : $t('categories.enable')"
              :danger="props.row.is_active"
              :disable="busyIds.has(props.row.id)"
              @click="onToggleActive(props.row)"
            />
            <RowAction
              icon="ph:trash"
              :label="$t('common.delete')"
              danger
              :disable="busyIds.has(props.row.id)"
              @click="onDelete(props.row)"
            />
          </RowActionsMenu>
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">{{ $t('categories.none') }}</div>
      </template>
    </q-table>

    <div class="text-caption text-muted q-mt-sm">
      {{ $t('categories.count', { n: visibleRows.length }) }}
    </div>

    <!-- One form to create and to edit: a new category is filled in here,
         in one go, instead of a name-only dialog followed by this one. -->
    <q-dialog
      :model-value="editDialog"
      :persistent="guard.persistent.value"
      @update:model-value="guard.onToggle"
    >
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <div class="row items-center no-wrap q-gutter-sm">
            <h2 class="app-dialog__title col">
              {{ editing ? editing.title : $t('categories.new_title') }}
            </h2>
            <AiTextAssist
              v-if="editing && !mirrorMode"
              entity-type="category"
              :entity-id="editing?.id"
              :field-label="categoryFieldLabel"
              translate
              testid="category-ai"
              @accepted="onCategoryAccepted"
            />
          </div>
          <p class="app-dialog__text">
            {{ editing ? $t('categories.sync_safe') : $t('categories.new_intro') }}
          </p>
        </q-card-section>
        <q-form @submit.prevent="submitEdit">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <AppNotice v-if="editing?.mirror_of_id" tone="info" dense>{{
              $t('categories.mirror_notice', { path: editing.mirror_of_path.join(' › ') })
            }}</AppNotice>
            <ContentLanguageTabs
              v-model="content.lang.value"
              :source="content.source.value"
              :locales="content.locales.value"
              :status-of="content.statusOf"
              :reviewed="content.reviewed.value"
              @review="content.markReviewed"
            />
            <AiField
              v-model="texts.display_name"
              :ai="{
                entityType: 'category',
                entityId: editing?.id,
                field: 'display_name',
                lang: content.lang.value,
              }"
              :field-label="categoryFieldLabel"
              :label="mirrorMode ? $t('categories.name_label') : $t('categories.name')"
              :hint="mirrorMode && !editing ? $t('categories.name_hint_mirror') : nameHint"
              outlined
              dense
              clearable
              :autofocus="!editing"
              data-testid="category-name"
            />
            <AiField
              v-if="!mirrorMode"
              v-model="texts.description"
              :ai="{
                entityType: 'category',
                entityId: editing?.id,
                field: 'description',
                lang: content.lang.value,
              }"
              :field-label="categoryFieldLabel"
              :label="$t('categories.description')"
              type="textarea"
              autogrow
              outlined
              dense
            />
            <q-select
              v-model="editForm.parent_id"
              :options="parentOptions"
              :label="$t('categories.parent')"
              :hint="$t('categories.parent_hint')"
              emit-value
              map-options
              outlined
              dense
              clearable
              use-input
              hide-selected
              fill-input
              input-debounce="0"
              :placeholder="$t('categories.search_placeholder')"
              options-dense
              popup-content-class="category-select-menu"
              data-testid="category-parent"
              @filter="filterParents"
            />
            <q-select
              v-if="!editing"
              v-model="editForm.mirror_of_id"
              :options="mirrorOptions"
              :label="$t('categories.mirror_of')"
              :hint="$t('categories.mirror_of_hint')"
              emit-value
              map-options
              outlined
              dense
              clearable
              use-input
              hide-selected
              fill-input
              input-debounce="0"
              :placeholder="$t('categories.search_placeholder')"
              options-dense
              popup-content-class="category-select-menu"
              data-testid="category-mirror-of"
              @filter="filterMirrors"
            />
            <q-select
              v-if="!mirrorMode"
              v-model="editForm.suggested_category_ids"
              :options="suggestionOptions"
              :label="$t('categories.suggested')"
              :hint="$t('categories.suggested_hint')"
              emit-value
              map-options
              multiple
              use-chips
              outlined
              dense
              clearable
              use-input
              input-debounce="0"
              :placeholder="$t('categories.search_placeholder')"
              options-dense
              popup-content-class="category-select-menu"
              data-testid="category-suggested"
              @filter="filterSuggestions"
            />
            <ImageDropTarget
              v-if="!mirrorMode"
              kind="category"
              :label="$t('categories.tile')"
              @uploaded="onImageDropped"
            >
              <q-input
                v-model="editForm.image_url"
                :label="$t('categories.tile')"
                :hint="$t('categories.tile_hint')"
                outlined
                dense
              >
                <template v-if="editForm.image_url" #prepend>
                  <img :src="editForm.image_url" alt="" class="image-field__thumb" />
                </template>
                <template #append>
                  <q-btn
                    flat
                    dense
                    no-caps
                    icon="ph:images"
                    :label="$t('categories.media')"
                    @click="mediaPickerOpen = true"
                  />
                </template>
              </q-input>
            </ImageDropTarget>
            <q-input
              v-if="imageMediaId && !mirrorMode"
              v-model="editForm.image_alt"
              :label="$t('categories.image_alt')"
              :hint="$t('categories.image_alt_hint')"
              outlined
              dense
              bottom-slots
              data-testid="category-image-alt"
            >
              <template #append>
                <AiImageAssist
                  entity-type="media_asset"
                  :entity-id="imageMediaId"
                  :only="['alt']"
                  compact
                  :label="$t('ai.images.alt_button')"
                  testid="category-image-ai"
                  @accepted="onImageAltAccepted"
                />
              </template>
            </q-input>
            <q-select
              v-if="!mirrorMode"
              v-model="editForm.default_tax_rate_id"
              :options="taxRateOptions"
              :label="$t('categories.vat')"
              :hint="inheritedHint('tax') ?? $t('categories.vat_hint')"
              outlined
              dense
              emit-value
              map-options
              clearable
              data-testid="category-tax-rate"
            />
            <q-input
              v-if="customsOn && !mirrorMode"
              v-model="editForm.default_customs_rate_pct"
              :label="$t('categories.customs')"
              :hint="inheritedHint('customs') ?? $t('categories.customs_hint')"
              type="number"
              step="0.01"
              min="0"
              outlined
              dense
              clearable
              data-testid="category-customs-rate"
            />
            <q-input
              v-if="!mirrorMode"
              v-model="editForm.default_margin_rate_pct"
              :label="$t('categories.margin')"
              :hint="inheritedHint('margin') ?? $t('categories.margin_hint')"
              type="number"
              step="0.01"
              min="0"
              outlined
              dense
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" @click="guard.requestClose()" />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="editing ? $t('common.save') : $t('categories.create')"
              :loading="saving"
              data-testid="category-save"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Fusion -->
    <q-dialog v-model="mergeDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ $t('categories.merge_title', { title: merging?.title }) }}
          </h2>
        </q-card-section>
        <q-form @submit.prevent="submitMerge">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-select
              v-model="mergeTarget"
              :options="mergeTargets"
              :label="$t('categories.target')"
              outlined
              dense
              emit-value
              map-options
              use-input
              hide-selected
              fill-input
              input-debounce="0"
              :placeholder="$t('categories.search_placeholder')"
              options-dense
              popup-content-class="category-select-menu"
              @filter="filterTargets"
            />
            <AppNotice tone="warning" dense>
              <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
              <span
                v-html="$t('categories.merge_notice', { n: merging?.product_count ?? 0 })"
              ></span>
            </AppNotice>
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="negative"
              unelevated
              no-caps
              :label="$t('categories.merge')"
              :loading="saving"
              :disable="!mergeTarget"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
    <MediaPicker
      v-model="mediaPickerOpen"
      kind="category"
      @select="onPickImage"
      @updated="onMediaUpdated"
    />
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { intlLocale } from '@app/utils';
import { computed, onMounted, reactive, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import ImageDropTarget from '@/components/ImageDropTarget.vue';
import AiField from '@/components/ai/AiField.vue';
import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import MediaPicker from '@/components/MediaPicker.vue';
import AiImageAssist from '@/components/ai/AiImageAssist.vue';
import { getMedia, updateMedia, type MediaAsset } from '@/api/media';
import { mediaIdFromUrl } from '@/utils/media';
import ContentLanguageTabs from '@/components/ContentLanguageTabs.vue';
import { provideAiForm } from '@/composables/useAiForm';
import { useConfirm } from '@/composables/useConfirm';
import { useDialogGuard, useFormSnapshot } from '@/composables/useUnsavedGuard';
import {
  cloneTranslations,
  useContentTranslations,
  type Translations,
} from '@/composables/useContentTranslations';
import PageHeader from '@/components/PageHeader.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import RowAction from '@/components/table/RowAction.vue';
import RowActionsMenu from '@/components/table/RowActionsMenu.vue';
import RowLink from '@/components/table/RowLink.vue';
import { useColumnChooser, useRowOpen } from '@/composables/useTableView';
import {
  createAdminCategory,
  deleteAdminCategory,
  listAdminCategories,
  mergeCategory,
  updateAdminCategory,
  type AdminCategory,
} from '@/api/categories';
import { extractApiError } from '@/api/errors';
import {
  listTaxRates,
  setCategoryCustomsRate,
  setCategoryTaxRate,
  type TaxRate,
} from '@/api/taxRates';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const { confirmDelete } = useConfirm();
const shopConfig = useShopConfigStore();
/** The customs module decides whether a customs rate is asked here. */
const customsOn = computed(() => shopConfig.moduleOn('customs'));

const rows = ref<AdminCategory[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const showMerged = ref(false);

const visibleRows = computed(() =>
  showMerged.value ? rows.value : rows.value.filter((c) => !c.merged_into_id),
);

const columns = computed<QTableColumn[]>(() => [
  {
    name: 'title',
    label: t('categories.col_category'),
    field: 'title',
    align: 'left',
    required: true,
  },
  { name: 'status', label: t('categories.col_status'), field: 'is_active', align: 'left' },
  {
    name: 'product_count',
    label: t('categories.col_products'),
    field: 'product_count',
    align: 'right',
    classes: 'font-mono',
  },
  { name: 'sources', label: t('categories.col_sources'), field: 'supplier_sources', align: 'left' },
  {
    name: 'customs',
    label: t('categories.col_customs'),
    field: 'default_customs_rate_pct',
    align: 'left',
  },
  {
    name: 'tax',
    label: t('categories.col_vat'),
    field: (r) => taxLabel(r.default_tax_rate_id),
    align: 'left',
  },
  {
    name: 'margin',
    label: t('categories.col_margin'),
    field: (r) => (r.default_margin_rate_pct ? `${r.default_margin_rate_pct} %` : '—'),
    align: 'left',
  },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
const columnView = useColumnChooser('categories', columns);
/** The whole row opens the edit form (a merged category stays read-only). */
const onRowClick = useRowOpen<AdminCategory>((row) => {
  if (!row.merged_into_id) openEdit(row);
});

// --- Hiérarchie : parents proposés (actives, non fusionnées, hors la
// catégorie éditée et ses sous-catégories, qui boucleraient).
const parentOptions = ref<{ label: string; value: string }[]>([]);

function descendantsOf(id: string): Set<string> {
  const out = new Set<string>();
  let frontier = [id];
  while (frontier.length) {
    const next: string[] = [];
    for (const row of rows.value) {
      if (row.parent_id && frontier.includes(row.parent_id) && !out.has(row.id)) {
        out.add(row.id);
        next.push(row.id);
      }
    }
    frontier = next;
  }
  return out;
}

function allParents(exclude?: string): { label: string; value: string }[] {
  const below = exclude ? descendantsOf(exclude) : new Set<string>();
  return rows.value
    .filter(
      (c) =>
        c.is_active &&
        !c.merged_into_id &&
        // A mirror holds no subcategory.
        !c.mirror_of_id &&
        c.id !== exclude &&
        !below.has(c.id),
    )
    .map((c) => ({ label: c.path.join(' › '), value: c.id }))
    .sort((a, b) => a.label.localeCompare(b.label, 'fr', { numeric: true }));
}

function filterParents(needle: string, update: (fn: () => void) => void) {
  update(() => {
    const q = needle.trim().toLowerCase();
    parentOptions.value = allParents(editing.value?.id).filter(
      (o) => !q || o.label.toLowerCase().includes(q),
    );
  });
}

// --- Miroirs : une entrée de menu sous son parent qui mène à une catégorie
// principale rangée ailleurs. Choisi à la création seulement.
const mirrorOptions = ref<{ label: string; value: string }[]>([]);

/** Main categories a new mirror may lead to (the server checks the rest:
 * no loop, no duplicate under the same parent). */
function allMirrorTargets(): { label: string; value: string }[] {
  return rows.value
    .filter((c) => !c.merged_into_id && !c.mirror_of_id && c.id !== editForm.parent_id)
    .map((c) => ({ label: c.path.join(' › '), value: c.id }))
    .sort((a, b) => a.label.localeCompare(b.label, 'fr', { numeric: true }));
}

function filterMirrors(needle: string, update: (fn: () => void) => void) {
  update(() => {
    const q = needle.trim().toLowerCase();
    mirrorOptions.value = allMirrorTargets().filter((o) => !q || o.label.toLowerCase().includes(q));
  });
}

/** The form edits (or creates) a mirror: only its title and place. */
const mirrorMode = computed(() =>
  editing.value ? !!editing.value.mirror_of_id : !!editForm.mirror_of_id,
);

/** A mirror is shown in the shop only while its main category is. */
function mirrorTargetShown(row: AdminCategory): boolean {
  const target = rows.value.find((c) => c.id === row.mirror_of_id);
  return !!target && target.is_active && !target.merged_into_id;
}

/** « Vide : héritée de Réseau (12,5 %) » — shown under a field left blank. */
function inheritedHint(kind: 'tax' | 'customs' | 'margin'): string | null {
  const row = editing.value;
  if (!row) return null;
  if (kind === 'tax' && !editForm.default_tax_rate_id && row.inherited_tax_rate_from) {
    return t('categories.inherited_value', {
      name: row.inherited_tax_rate_from,
      value: taxLabel(row.inherited_tax_rate_id),
    });
  }
  if (kind === 'customs' && !editForm.default_customs_rate_pct && row.inherited_customs_rate_from) {
    return t('categories.inherited_value', {
      name: row.inherited_customs_rate_from,
      value: `${row.inherited_customs_rate_pct} %`,
    });
  }
  if (kind === 'margin' && !editForm.default_margin_rate_pct && row.inherited_margin_rate_from) {
    return t('categories.inherited_value', {
      name: row.inherited_margin_rate_from,
      value: `${row.inherited_margin_rate_pct} %`,
    });
  }
  return null;
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    rows.value = await listAdminCategories();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

// Activation
const busyIds = ref(new Set<string>());

async function onToggleActive(category: AdminCategory) {
  notice.value = null;
  error.value = null;
  busyIds.value = new Set(busyIds.value).add(category.id);
  try {
    await updateAdminCategory(category.id, { is_active: !category.is_active });
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('categories.edit_failed');
  } finally {
    const next = new Set(busyIds.value);
    next.delete(category.id);
    busyIds.value = next;
  }
}

/**
 * Deleting is for a category nothing uses (created by mistake, misnamed):
 * the server refuses as long as products, sub-categories, supplier rules…
 * hang on it, and says so.
 */
async function onDelete(category: AdminCategory) {
  if (!(await confirmDelete(category.title, t('categories.delete_warning')))) return;
  notice.value = null;
  error.value = null;
  busyIds.value = new Set(busyIds.value).add(category.id);
  try {
    await deleteAdminCategory(category.id);
    notice.value = t('categories.deleted', { title: category.title });
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('categories.delete_failed');
  } finally {
    const next = new Set(busyIds.value);
    next.delete(category.id);
    busyIds.value = next;
  }
}

// Édition
const editDialog = ref(false);
const editing = ref<AdminCategory | null>(null);
const saving = ref(false);
const dialogError = ref<string | null>(null);
const editForm = reactive<{
  display_name: string;
  description: string;
  image_url: string;
  /** Alt text of the media-library image behind image_url (03/10/2026). */
  image_alt: string;
  default_margin_rate_pct: string;
  default_customs_rate_pct: string;
  default_tax_rate_id: string | null;
  translations: Translations;
  suggested_category_ids: string[];
  parent_id: string | null;
  /** Creating a mirror of this main category (null: a main category). */
  mirror_of_id: string | null;
}>({
  display_name: '',
  description: '',
  image_url: '',
  image_alt: '',
  default_margin_rate_pct: '',
  default_customs_rate_pct: '',
  default_tax_rate_id: null,
  translations: {},
  suggested_category_ids: [],
  parent_id: null,
  mirror_of_id: null,
});

/** Categories a product of the edited one may suggest (R9 / T7): the live ones, itself excluded. */
const allSuggestions = computed(() =>
  rows.value
    .filter(
      (c) => c.is_active && !c.merged_into_id && !c.mirror_of_id && c.id !== editing.value?.id,
    )
    .map((c) => ({ value: c.id, label: c.path.join(' › ') }))
    .sort((a, b) => a.label.localeCompare(b.label, 'fr', { numeric: true })),
);
const suggestionNeedle = ref('');
const suggestionOptions = computed(() => {
  const q = suggestionNeedle.value;
  // The chosen ones stay in the options, so their chips keep their label.
  return allSuggestions.value.filter(
    (o) =>
      !q || o.label.toLowerCase().includes(q) || editForm.suggested_category_ids.includes(o.value),
  );
});

function filterSuggestions(needle: string, update: (fn: () => void) => void) {
  update(() => {
    suggestionNeedle.value = needle.trim().toLowerCase();
  });
}
const content = useContentTranslations({
  form: editForm,
  fields: ['display_name', 'description'],
  status: () => editing.value?.translation_status,
});
const texts = content.texts;

/** The AI help (lot 6): the server saved the texts; the form shows them. */
function categoryFieldLabel(field: string): string {
  return field === 'display_name' ? t('categories.name_label') : t('categories.description');
}

function onCategoryAccepted(payload: {
  mode: 'write' | 'translate';
  lang: string;
  fields: Record<string, string>;
}) {
  for (const [field, value] of Object.entries(payload.fields)) {
    if (field !== 'display_name' && field !== 'description') continue;
    if (payload.mode === 'write') editForm[field] = value;
    else (editForm.translations[payload.lang] ??= {})[field] = value;
  }
  void load();
}
// Unsaved edits are not lost on Escape, backdrop or navigation (R9 / T5).
const snapshot = useFormSnapshot(() => editForm);
// The AI help asks to save first while the form holds unsaved edits.
provideAiForm(snapshot);
const guard = useDialogGuard({
  isOpen: () => editDialog.value,
  close: () => (editDialog.value = false),
  isDirty: snapshot.isDirty,
});

// Taux de TVA en vigueur, pour le taux par défaut d'une catégorie.
const taxRates = ref<TaxRate[]>([]);
const taxRateOptions = computed(() =>
  taxRates.value.map((rate) => ({
    value: rate.id,
    label: `${rate.label} — ${Number(rate.rate_pct).toLocaleString(intlLocale())} %`,
  })),
);

function taxLabel(taxRateId: string | null | undefined): string {
  if (!taxRateId) return '—';
  const rate = taxRates.value.find((r) => r.id === taxRateId);
  return rate ? `${Number(rate.rate_pct).toLocaleString(intlLocale())} %` : '—';
}

async function loadTaxRates() {
  try {
    taxRates.value = await listTaxRates({ valid: true });
  } catch {
    // Non bloquant : le sélecteur reste vide.
  }
}

// The tile image's alt text lives on the media asset: shown and edited here
// when image_url comes from the library, saved with the category.
const imageMediaId = computed(() => mediaIdFromUrl(editForm.image_url));
const loadedImageAlt = ref('');

async function loadImageAlt(url: string | null | undefined) {
  const id = mediaIdFromUrl(url);
  if (!id) return;
  try {
    const asset = await getMedia(id);
    if (mediaIdFromUrl(editForm.image_url) !== id) return;
    editForm.image_alt = asset.alt ?? '';
    loadedImageAlt.value = asset.alt ?? '';
    snapshot.take();
  } catch {
    // An image deleted from the library: the URL stays editable as is.
  }
}

function onPickImage(asset: MediaAsset) {
  editForm.image_url = asset.url;
  editForm.image_alt = asset.alt ?? '';
  loadedImageAlt.value = asset.alt ?? '';
}

/** A tile image dropped on the field, uploaded without opening the library. */
function onImageDropped(assets: MediaAsset[]) {
  const asset = assets[assets.length - 1];
  if (asset) onPickImage(asset);
}

/** An alternative text written from the image and accepted: the server
 * saved it on the media asset. */
function onImageAltAccepted(payload: { mode: string; fields: Record<string, string> }) {
  if (payload.mode !== 'write' || payload.fields.alt === undefined) return;
  editForm.image_alt = payload.fields.alt;
  loadedImageAlt.value = payload.fields.alt;
}

function onMediaUpdated(asset: MediaAsset) {
  if (mediaIdFromUrl(editForm.image_url) !== asset.id) return;
  editForm.image_alt = asset.alt ?? '';
  loadedImageAlt.value = asset.alt ?? '';
}

/**
 * The « Name » field is the storefront title (`display_name`), shown with
 * the original name while none was chosen. The original name itself stays
 * what the supplier sync matches on, so renaming here never detaches a
 * category from its supplier rows.
 */
const nameHint = computed(() => {
  const row = editing.value;
  if (!row) return t('categories.name_hint_new');
  const shown = (editForm.display_name ?? '').trim();
  return shown === row.name
    ? t('categories.name_hint')
    : t('categories.name_hint_renamed', { name: row.name });
});

function openCreate() {
  dialogError.value = null;
  notice.value = null;
  editing.value = null;
  editForm.display_name = '';
  editForm.description = '';
  editForm.image_url = '';
  editForm.image_alt = '';
  loadedImageAlt.value = '';
  editForm.default_margin_rate_pct = '';
  editForm.default_customs_rate_pct = '';
  editForm.default_tax_rate_id = null;
  editForm.parent_id = null;
  editForm.mirror_of_id = null;
  parentOptions.value = allParents();
  mirrorOptions.value = allMirrorTargets();
  editForm.translations = {};
  editForm.suggested_category_ids = [];
  content.reset();
  snapshot.take();
  editDialog.value = true;
}

function openEdit(category: AdminCategory) {
  dialogError.value = null;
  editing.value = category;
  editForm.display_name = category.display_name ?? category.name;
  editForm.description = category.description ?? '';
  editForm.image_url = category.image_url ?? '';
  editForm.image_alt = '';
  loadedImageAlt.value = '';
  void loadImageAlt(category.image_url);
  editForm.default_margin_rate_pct = category.default_margin_rate_pct ?? '';
  editForm.default_customs_rate_pct = category.default_customs_rate_pct ?? '';
  editForm.default_tax_rate_id = category.default_tax_rate_id ?? null;
  editForm.parent_id = category.parent_id ?? null;
  editForm.mirror_of_id = category.mirror_of_id;
  parentOptions.value = allParents(category.id);
  editForm.translations = cloneTranslations(category.translations);
  editForm.suggested_category_ids = [...(category.suggested_category_ids ?? [])];
  content.reset();
  snapshot.take();
  editDialog.value = true;
}

async function submitEdit() {
  const name = (editForm.display_name ?? '').trim().replace(/\s+/g, ' ');
  if (!editing.value && editForm.mirror_of_id) {
    await submitNewMirror(name, editForm.mirror_of_id);
    return;
  }
  if (!editing.value && !name) {
    content.reset();
    dialogError.value = t('categories.name_required');
    return;
  }
  if (editing.value?.mirror_of_id) {
    await submitMirror(editing.value, name);
    return;
  }
  saving.value = true;
  dialogError.value = null;
  notice.value = null;
  let created: AdminCategory | null = null;
  try {
    if (!editing.value) {
      created = await createAdminCategory({ name, parent_id: editForm.parent_id });
      // From here on the form edits the new category: a later step that
      // fails leaves it open on it, and saving again does not create twice.
      editing.value = created;
    }
    await updateAdminCategory(editing.value.id, {
      // Spaces collapsed as the API does for the name: a stray double space
      // must not read as a storefront title different from the name.
      display_name: (editForm.display_name ?? '').trim().replace(/\s+/g, ' ') || null,
      description: editForm.description.trim() || null,
      translations: editForm.translations,
      suggested_category_ids: editForm.suggested_category_ids,
      image_url: editForm.image_url.trim() || null,
      default_margin_rate_pct: String(editForm.default_margin_rate_pct ?? '').trim() || null,
      parent_id: editForm.parent_id,
    });
    if ((editing.value.default_tax_rate_id ?? null) !== editForm.default_tax_rate_id) {
      await setCategoryTaxRate(editing.value.id, editForm.default_tax_rate_id);
    }
    const customs = String(editForm.default_customs_rate_pct ?? '').trim() || null;
    if (customsOn.value && (editing.value.default_customs_rate_pct ?? null) !== customs) {
      await setCategoryCustomsRate(editing.value.id, customs);
    }
    const mediaId = imageMediaId.value;
    if (mediaId && editForm.image_alt.trim() !== loadedImageAlt.value) {
      await updateMedia(mediaId, { alt: editForm.image_alt.trim() || null });
    }
    editDialog.value = false;
    if (created) notice.value = t('categories.created', { title: created.title });
    await load();
  } catch (err) {
    const reason = extractApiError(err);
    if (created) {
      const partly = t('categories.created_partly', { title: created.title });
      dialogError.value = `${partly} ${reason ?? t('common.save_failed')}`;
      void load();
    } else {
      dialogError.value =
        reason ?? t(editing.value ? 'common.save_failed' : 'categories.create_failed');
    }
  } finally {
    saving.value = false;
  }
}

/** A new mirror: its title (empty = the main category's) and its parent. */
async function submitNewMirror(name: string, targetId: string) {
  if (!editForm.parent_id) {
    dialogError.value = t('categories.mirror_parent_required');
    return;
  }
  const target = rows.value.find((c) => c.id === targetId);
  saving.value = true;
  dialogError.value = null;
  notice.value = null;
  let created: AdminCategory | null = null;
  try {
    created = await createAdminCategory({
      // Ignored by the API: a mirror carries its main category's name.
      name: target?.name ?? name,
      display_name: name || null,
      parent_id: editForm.parent_id,
      mirror_of_id: targetId,
    });
    editing.value = created;
    if (name && Object.keys(editForm.translations).length) {
      await updateAdminCategory(created.id, { translations: editForm.translations });
    }
    editDialog.value = false;
    notice.value = t('categories.created', { title: created.title });
    await load();
  } catch (err) {
    const reason = extractApiError(err);
    if (created) {
      const partly = t('categories.created_partly', { title: created.title });
      dialogError.value = `${partly} ${reason ?? t('common.save_failed')}`;
      void load();
    } else {
      dialogError.value = reason ?? t('categories.create_failed');
    }
  } finally {
    saving.value = false;
  }
}

/** A mirror keeps only its title, its translations and its place. */
async function submitMirror(mirror: AdminCategory, name: string) {
  saving.value = true;
  dialogError.value = null;
  notice.value = null;
  try {
    await updateAdminCategory(mirror.id, {
      display_name: name || null,
      translations: editForm.translations,
      parent_id: editForm.parent_id,
    });
    editDialog.value = false;
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

// Fusion
const mergeDialog = ref(false);
const merging = ref<AdminCategory | null>(null);
const mergeTarget = ref<string | null>(null);
const mergeTargets = ref<{ label: string; value: string }[]>([]);

function allTargets(): { label: string; value: string }[] {
  return rows.value
    .filter(
      (c) => c.is_active && !c.merged_into_id && !c.mirror_of_id && c.id !== merging.value?.id,
    )
    .map((c) => ({ label: `${c.title} (${c.product_count})`, value: c.id }));
}

function filterTargets(needle: string, update: (fn: () => void) => void) {
  update(() => {
    const q = needle.trim().toLowerCase();
    mergeTargets.value = allTargets().filter((o) => !q || o.label.toLowerCase().includes(q));
  });
}

function openMerge(category: AdminCategory) {
  dialogError.value = null;
  merging.value = category;
  mergeTarget.value = null;
  mergeTargets.value = allTargets();
  mergeDialog.value = true;
}

async function submitMerge() {
  if (!merging.value || !mergeTarget.value) return;
  saving.value = true;
  dialogError.value = null;
  try {
    const result = await mergeCategory(merging.value.id, mergeTarget.value);
    mergeDialog.value = false;
    notice.value = t('categories.merged', {
      source: result.source.title,
      target: result.target.title,
      products: result.moved_products,
      discounts: result.moved_discounts,
    });
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('categories.merge_failed');
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void load();
  void loadTaxRates();
  void shopConfig.load();
});
const mediaPickerOpen = ref(false);
</script>

<style lang="scss">
// The category pickers' list (teleported to <body>, hence unscoped). Its
// scrollbar is always drawn: with the overlay scrollbars of macOS, a long
// list cut at the edge of the screen looked like the whole list.
.category-select-menu {
  scrollbar-width: thin;
  scrollbar-color: var(--n-ink-3) transparent;

  &::-webkit-scrollbar {
    width: 8px;
  }

  &::-webkit-scrollbar-thumb {
    background: var(--n-ink-3);
    border-radius: var(--n-radius-sm);
  }
}
</style>

<style scoped lang="scss">
.category-row {
  display: flex;
  align-items: flex-start;
}

.category-sources {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 4px;
  max-width: 320px;
}

.image-field__thumb {
  width: 32px;
  height: 32px;
  object-fit: cover;
  border-radius: var(--n-radius-sm);
}
</style>
