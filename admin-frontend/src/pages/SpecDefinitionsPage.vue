<template>
  <CrudPage
    :title="$t('specs.title')"
    :hint="$t('specs.hint')"
    :resource="resource"
    :columns="columns"
    link-column="label_fr"
    :new-label="$t('specs.new')"
    :empty-label="$t('specs.none')"
    :remove-label="$t('specs.disable')"
    :can-remove="(row) => row.is_active"
    :dialog-title="editingKey ? $t('specs.edit_title', { key: editingKey }) : $t('specs.new_title')"
    :save-label="editingKey ? $t('specs.save') : $t('specs.create')"
  >
    <template #body-cell-categories="props">
      <q-td :props="props">
        <q-chip
          v-for="id in props.row.category_ids"
          :key="id"
          dense
          icon="ph:folders"
          :label="categoryName(id)"
        />
        <q-chip
          v-for="c in props.row.categories"
          :key="`kw-${c}`"
          dense
          outline
          icon="ph:storefront"
          :label="c"
        >
          <q-tooltip>{{ $t('specs.keyword_tip') }}</q-tooltip>
        </q-chip>
        <span
          v-if="props.row.categories.length === 0 && props.row.category_ids.length === 0"
          class="text-subtle"
          >{{ $t('specs.all_categories') }}</span
        >
      </q-td>
    </template>
    <template #body-cell-aliases="props">
      <q-td :props="props">
        <span class="text-muted">{{ $t('specs.n_aliases', { n: props.row.aliases.length }) }}</span>
      </q-td>
    </template>
    <template #body-cell-is_active="props">
      <q-td :props="props" align="center">
        <StatusTag
          v-if="props.row.is_active"
          :label="$t('specs.active')"
          tone="ok"
          icon="ph:check-circle"
        />
        <StatusTag v-else :label="$t('specs.inactive')" tone="neutral" icon="ph:minus-circle" />
      </q-td>
    </template>

    <template #dialog-tools>
      <AiTextAssist
        entity-type="spec_definition"
        :entity-id="editingId"
        :field-label="() => $t('specs.label_fr')"
        translate-only
        testid="spec-ai"
        @accepted="onSpecAccepted"
      />
    </template>
    <template #form>
      <q-input
        v-model="form.key"
        :label="$t('specs.key')"
        outlined
        dense
        :readonly="!!editingKey"
        :rules="req"
      />
      <ContentLanguageTabs
        v-model="content.lang.value"
        :source="content.source.value"
        :locales="content.locales.value"
        :status-of="content.statusOf"
        :reviewed="content.reviewed.value"
        @review="content.markReviewed"
      />
      <q-input
        v-model="texts.label_fr"
        :label="$t('specs.label_fr')"
        outlined
        dense
        :rules="content.isSource.value ? req : []"
      />
      <q-select
        v-model="form.type"
        :options="typeOptions"
        :label="$t('specs.type')"
        outlined
        dense
        emit-value
        map-options
        :rules="req"
      />
      <q-input v-model="form.unit" :label="$t('specs.unit')" outlined dense bottom-slots />
      <q-select
        v-model="form.category_ids"
        :options="categoryOptions"
        :label="$t('specs.category_ids')"
        :hint="$t('specs.category_ids_hint')"
        outlined
        dense
        multiple
        use-chips
        emit-value
        map-options
        bottom-slots
        data-testid="spec-categories"
      />
      <q-select
        v-model="form.categories"
        :label="$t('specs.categories')"
        :hint="$t('specs.categories_hint')"
        outlined
        dense
        multiple
        use-input
        use-chips
        hide-dropdown-icon
        new-value-mode="add-unique"
        bottom-slots
        :options="[]"
      />
      <q-select
        v-model="form.aliases"
        :label="$t('specs.aliases')"
        outlined
        dense
        multiple
        use-input
        use-chips
        hide-dropdown-icon
        new-value-mode="add-unique"
        bottom-slots
        :options="[]"
      />
      <q-toggle v-if="editingKey" v-model="form.is_active" :label="$t('specs.active')" />
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import type { QTableColumn } from 'quasar';
import StatusTag from '@app/ui/StatusTag.vue';
import CrudPage from '@/components/CrudPage.vue';
import ContentLanguageTabs from '@/components/ContentLanguageTabs.vue';
import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import { provideAiForm } from '@/composables/useAiForm';
import { useConfirm } from '@/composables/useConfirm';
import {
  cloneTranslations,
  useContentTranslations,
  type Translations,
} from '@/composables/useContentTranslations';
import { useResource } from '@/composables/useResource';
import {
  createSpecDefinition,
  deleteSpecDefinition,
  listSpecDefinitions,
  updateSpecDefinition,
  type SpecDefinition,
} from '@/api/specDefinitions';
import { listAdminCategories, type AdminCategory } from '@/api/categories';

const { t } = useI18n();
const { ask } = useConfirm();
const route = useRoute();

/** Shop categories a definition can be attached to (active, not merged). */
const categories = ref<AdminCategory[]>([]);
// « Réseau › WiFi » : the full path tells two same-named sub-categories apart.
const categoryOptions = computed(() =>
  categories.value
    // A mirror only leads to its main category: never a scope.
    .filter((c) => !c.merged_into_id && !c.mirror_of_id)
    .map((c) => ({ label: c.path.join(' › '), value: c.id }))
    .sort((a, b) => a.label.localeCompare(b.label, 'fr')),
);
function categoryName(id: string): string {
  return categories.value.find((c) => c.id === id)?.path.join(' › ') ?? '?';
}

const req = [
  (v: string | number | null | undefined) =>
    (v !== null && v !== undefined && String(v).length > 0) || t('common.required'),
];
const typeOptions = computed(() => [
  { label: t('specs.numeric'), value: 'numeric' },
  { label: t('specs.enum'), value: 'enum' },
]);

const columns = computed<QTableColumn[]>(() => [
  { name: 'key', label: t('specs.col_key'), field: 'key', align: 'left', classes: 'font-mono' },
  { name: 'label_fr', label: t('specs.col_label'), field: 'label_fr', align: 'left' },
  { name: 'type', label: t('specs.col_type'), field: 'type', align: 'left' },
  { name: 'unit', label: t('specs.col_unit'), field: (r) => r.unit ?? '—', align: 'left' },
  { name: 'categories', label: t('specs.col_categories'), field: 'categories', align: 'left' },
  { name: 'aliases', label: t('specs.col_aliases'), field: 'aliases', align: 'left' },
  { name: 'is_active', label: t('specs.col_status'), field: 'is_active', align: 'center' },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);

interface SpecForm {
  key: string;
  label_fr: string;
  type: string;
  unit: string;
  category_ids: string[];
  categories: string[];
  aliases: string[];
  is_active: boolean;
  translations: Translations;
}

const resource = useResource<SpecDefinition, SpecForm>({
  list: async () => {
    const [specs, cats] = await Promise.all([listSpecDefinitions(), listAdminCategories()]);
    return { rows: specs, commit: () => (categories.value = cats) };
  },
  emptyForm: () => ({
    key: '',
    label_fr: '',
    type: 'numeric',
    unit: '',
    category_ids: [],
    categories: [],
    aliases: [],
    is_active: true,
    translations: {},
  }),
  toForm: (spec) => ({
    key: spec.key,
    label_fr: spec.label_fr,
    type: spec.type,
    unit: spec.unit ?? '',
    category_ids: [...(spec.category_ids ?? [])],
    categories: [...spec.categories],
    aliases: [...spec.aliases],
    is_active: spec.is_active,
    translations: cloneTranslations(spec.translations),
  }),
  onOpen: () => content.reset(),
  save: (form, spec) => {
    const fields = {
      label_fr: form.label_fr,
      type: form.type,
      unit: form.unit || null,
      category_ids: form.category_ids,
      categories: form.categories,
      aliases: form.aliases,
      translations: form.translations,
    };
    return spec
      ? updateSpecDefinition(spec.key, { ...fields, is_active: form.is_active })
      : createSpecDefinition({ key: form.key, ...fields });
  },
  // A definition is disabled, not deleted (the server keeps it inactive).
  remove: (spec) => deleteSpecDefinition(spec.key),
  confirmRemove: (spec) =>
    ask({
      title: t('specs.disable_q'),
      message: `${t('specs.key_short')} ${spec.key}`,
      okLabel: t('specs.disable'),
    }),
  messages: { deleteFailed: 'specs.disable_failed' },
  immediate: false,
});
const { form, load, openCreate } = resource;

const editingKey = computed(() => resource.editing.value?.key ?? null);
const content = useContentTranslations({
  form,
  fields: ['label_fr'],
  status: () => resource.rows.value.find((r) => r.key === editingKey.value)?.translation_status,
});
const texts = content.texts;
/** The stored definition (its AI translation, lot 6). */
const editingId = computed(() => resource.editing.value?.id ?? null);

/** The server saved the accepted translation: the form shows it. */
function onSpecAccepted(payload: { lang: string; fields: Record<string, string> }) {
  const value = payload.fields['label_fr'];
  if (value === undefined) return;
  (form.translations[payload.lang] ??= {})['label_fr'] = value;
  void load();
}
// The AI help asks to save first while the form holds unsaved edits.
provideAiForm(resource.snapshot);

onMounted(async () => {
  await load();
  // Opened from the product form (« Définir les caractéristiques de cette
  // catégorie ») : the new definition is pre-attached to that category.
  const wanted = typeof route.query.category === 'string' ? route.query.category : null;
  if (wanted && categories.value.some((c) => c.id === wanted)) {
    openCreate({ category_ids: [wanted] });
  }
});
</script>
