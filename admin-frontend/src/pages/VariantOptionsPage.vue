<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('variant_options.title')" :hint="$t('variant_options.hint')">
      <template #actions>
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('variant_options.new')"
          data-testid="vo-new"
          @click="openOption(null)"
        />
      </template>
    </PageHeader>

    <AppNotice v-if="error" tone="error" dense class="q-mb-md">{{ error }}</AppNotice>
    <AppNotice v-if="notice" tone="success" dense class="q-mb-md">{{ notice }}</AppNotice>

    <div v-if="loading && options.length === 0" class="text-subtle q-pa-md">
      {{ $t('common.loading') }}
    </div>
    <div v-else-if="options.length === 0" class="text-subtle q-pa-md">
      {{ $t('variant_options.none') }}
    </div>

    <q-card
      v-for="(option, index) in options"
      :key="option.id"
      flat
      bordered
      class="q-mb-md"
      :data-testid="`vo-option-${option.name}`"
    >
      <q-card-section class="row items-center no-wrap q-gutter-x-sm">
        <div class="col">
          <div class="row items-center q-gutter-x-sm">
            <RowLink :title="option.name" class="text-weight-medium" @open="openOption(option)">{{
              option.name
            }}</RowLink>
            <span v-for="lang in otherLocales" :key="lang" class="text-muted">
              {{ lang.toUpperCase() }} : {{ translated(option.translations, lang, 'name') || '—' }}
            </span>
            <StatusTag
              v-if="option.is_color"
              :label="$t('variant_options.is_color')"
              tone="neutral"
              icon="ph:palette"
            />
          </div>
          <div class="text-caption text-muted">
            {{ $t('variant_options.usage', { n: option.usage }, option.usage) }}
          </div>
        </div>
        <q-btn
          flat
          round
          dense
          icon="ph:arrow-up"
          :disable="index === 0 || busy"
          :aria-label="$t('variant_options.up')"
          @click="moveOption(index, -1)"
        />
        <q-btn
          flat
          round
          dense
          icon="ph:arrow-down"
          :disable="index === options.length - 1 || busy"
          :aria-label="$t('variant_options.down')"
          @click="moveOption(index, 1)"
        />
        <q-btn
          flat
          round
          dense
          icon="ph:pencil-simple"
          :aria-label="$t('common.edit')"
          @click="openOption(option)"
        >
          <q-tooltip>{{ $t('common.edit') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          round
          dense
          icon="ph:arrows-merge"
          :disable="options.length < 2"
          :aria-label="$t('variant_options.merge')"
          :data-testid="`vo-merge-${option.name}`"
          @click="openMerge(option, null)"
        >
          <q-tooltip>{{ $t('variant_options.merge') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          round
          dense
          icon="ph:trash"
          color="negative"
          :disable="option.usage > 0"
          :aria-label="$t('common.delete')"
          @click="removeOption(option)"
        >
          <q-tooltip>{{
            option.usage > 0 ? $t('variant_options.delete_used') : $t('common.delete')
          }}</q-tooltip>
        </q-btn>
      </q-card-section>
      <q-separator />
      <q-list dense separator>
        <q-item v-for="(value, vIndex) in option.values" :key="value.id">
          <q-item-section v-if="option.is_color" avatar>
            <span
              class="vo-swatch"
              :class="{ 'vo-swatch--empty': !value.swatch }"
              :style="value.swatch ? { background: value.swatch } : undefined"
            />
          </q-item-section>
          <q-item-section>
            <q-item-label>{{ value.value }}</q-item-label>
            <q-item-label caption>
              <span v-for="lang in otherLocales" :key="lang" class="q-mr-sm">
                {{ lang.toUpperCase() }} :
                {{ translated(value.translations, lang, 'value') || '—' }}
              </span>
              · {{ $t('variant_options.usage', { n: value.usage }, value.usage) }}
            </q-item-label>
          </q-item-section>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                flat
                round
                dense
                size="sm"
                icon="ph:arrow-up"
                :disable="vIndex === 0 || busy"
                :aria-label="$t('variant_options.up')"
                @click="moveValue(option, vIndex, -1)"
              />
              <q-btn
                flat
                round
                dense
                size="sm"
                icon="ph:arrow-down"
                :disable="vIndex === option.values.length - 1 || busy"
                :aria-label="$t('variant_options.down')"
                @click="moveValue(option, vIndex, 1)"
              />
              <q-btn
                flat
                round
                dense
                size="sm"
                icon="ph:pencil-simple"
                :aria-label="$t('common.edit')"
                @click="openValue(option, value)"
              />
              <q-btn
                flat
                round
                dense
                size="sm"
                icon="ph:arrows-merge"
                :disable="option.values.length < 2"
                :aria-label="$t('variant_options.merge')"
                @click="openMerge(option, value)"
              >
                <q-tooltip>{{ $t('variant_options.merge') }}</q-tooltip>
              </q-btn>
              <q-btn
                flat
                round
                dense
                size="sm"
                icon="ph:trash"
                color="negative"
                :disable="value.usage > 0"
                :aria-label="$t('common.delete')"
                @click="removeValue(option, value)"
              >
                <q-tooltip>{{
                  value.usage > 0 ? $t('variant_options.delete_used') : $t('common.delete')
                }}</q-tooltip>
              </q-btn>
            </div>
          </q-item-section>
        </q-item>
        <q-item>
          <q-item-section>
            <q-form class="row items-center q-gutter-x-sm" @submit.prevent="addValue(option)">
              <q-input
                v-model="newValues[option.id]"
                :placeholder="$t('variant_options.new_value')"
                outlined
                dense
                class="col"
                maxlength="60"
                :data-testid="`vo-new-value-${option.name}`"
              />
              <q-btn
                type="submit"
                flat
                no-caps
                icon="ph:plus"
                :label="$t('variant_options.add_value')"
                :disable="!(newValues[option.id] ?? '').trim()"
              />
            </q-form>
          </q-item-section>
        </q-item>
      </q-list>
    </q-card>

    <!-- Option dialog -->
    <q-dialog v-model="optionDialog">
      <q-card class="app-dialog app-dialog--narrow">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ editingOption ? $t('variant_options.edit_option') : $t('variant_options.new') }}
          </h2>
          <p v-if="editingOption && editingOption.usage > 0" class="app-dialog__text">
            {{ $t('variant_options.rename_hint', { n: editingOption.usage }) }}
          </p>
        </q-card-section>
        <q-form @submit.prevent="saveOption">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-input
              v-model="optionForm.name"
              :label="$t('variant_options.name')"
              outlined
              dense
              maxlength="60"
              autofocus
              :rules="req"
              data-testid="vo-option-name"
            />
            <q-input
              v-for="lang in otherLocales"
              :key="lang"
              v-model="optionForm.texts[lang]"
              :label="`${$t('variant_options.name')} (${lang.toUpperCase()})`"
              outlined
              dense
              maxlength="60"
            />
            <q-toggle v-model="optionForm.is_color" :label="$t('variant_options.is_color_label')" />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('common.save')"
              :loading="saving"
              data-testid="vo-option-save"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Value dialog -->
    <q-dialog v-model="valueDialog">
      <q-card class="app-dialog app-dialog--narrow">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ $t('variant_options.edit_value', { option: valueOption?.name ?? '' }) }}
          </h2>
          <p v-if="editingValue && editingValue.usage > 0" class="app-dialog__text">
            {{ $t('variant_options.rename_hint', { n: editingValue.usage }) }}
          </p>
        </q-card-section>
        <q-form @submit.prevent="saveValue">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-input
              v-model="valueForm.value"
              :label="$t('variant_options.value')"
              outlined
              dense
              maxlength="60"
              autofocus
              :rules="req"
            />
            <q-input
              v-for="lang in otherLocales"
              :key="lang"
              v-model="valueForm.texts[lang]"
              :label="`${$t('variant_options.value')} (${lang.toUpperCase()})`"
              outlined
              dense
              maxlength="60"
            />
            <div v-if="valueOption?.is_color" class="row items-center q-gutter-x-sm">
              <q-input
                v-model="valueForm.swatch"
                :label="$t('variant_options.swatch')"
                :hint="$t('variant_options.swatch_hint')"
                outlined
                dense
                clearable
                class="col"
                :rules="swatchRule"
              />
              <input
                v-model="swatchPicker"
                type="color"
                class="vo-color-input"
                :aria-label="$t('variant_options.swatch')"
              />
            </div>
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('common.save')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Merge dialog -->
    <q-dialog v-model="mergeDialog">
      <q-card class="app-dialog app-dialog--narrow">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{
              $t('variant_options.merge_title', {
                name: mergeValue ? mergeValue.value : (mergeOption?.name ?? ''),
              })
            }}
          </h2>
          <p class="app-dialog__text">
            {{
              mergeValue
                ? $t('variant_options.merge_value_hint')
                : $t('variant_options.merge_option_hint')
            }}
          </p>
        </q-card-section>
        <q-card-section class="q-gutter-sm">
          <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
          <q-select
            v-model="mergeTarget"
            :options="mergeTargets"
            :label="$t('variant_options.merge_into')"
            outlined
            dense
            emit-value
            map-options
            data-testid="vo-merge-target"
          />
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('variant_options.merge')"
            :disable="!mergeTarget"
            :loading="saving"
            data-testid="vo-merge-confirm"
            @click="performMerge"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import PageHeader from '@/components/PageHeader.vue';
import RowLink from '@/components/table/RowLink.vue';
import { useConfirm } from '@/composables/useConfirm';
import { extractApiError } from '@/api/errors';
import {
  createVariantOption,
  createVariantOptionValue,
  deleteVariantOption,
  deleteVariantOptionValue,
  listVariantOptions,
  mergeVariantOption,
  mergeVariantOptionValue,
  moved,
  orderVariantOptionValues,
  orderVariantOptions,
  updateVariantOption,
  updateVariantOptionValue,
  type VariantOption,
  type VariantOptionValue,
} from '@/api/variantOptions';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const shop = useShopConfigStore();
const { confirmDelete } = useConfirm();
/** The languages offered besides the shop's own (the source text). */
const otherLocales = computed<string[]>(() =>
  (shop.config?.available_locales ?? ['fr', 'en']).slice(1),
);

const options = ref<VariantOption[]>([]);
const loading = ref(false);
const busy = ref(false);
const saving = ref(false);
const error = ref<string | null>(null);
/** The outcome of the last merge. */
const notice = ref<string | null>(null);
const dialogError = ref<string | null>(null);
const newValues = reactive<Record<string, string>>({});

const req = [(v: string | null | undefined) => !!(v ?? '').trim() || t('common.required')];
const SWATCH = /^#[0-9A-Fa-f]{6}$/;
const swatchRule = [
  (v: string | null | undefined) => !v || SWATCH.test(v) || t('variant_options.swatch_hint'),
];

function translated(
  translations: Record<string, unknown> | undefined,
  lang: string,
  field: string,
): string {
  const entry = (translations ?? {})[lang] as Record<string, unknown> | undefined;
  const value = entry?.[field];
  return typeof value === 'string' ? value : '';
}

/** ``{ en: { name: 'Colour' } }`` from the per-language inputs (empty ones left out). */
function translationsOf(texts: Record<string, string>, field: string) {
  return Object.fromEntries(
    Object.entries(texts)
      .filter(([, text]) => text.trim())
      .map(([lang, text]) => [lang, { [field]: text.trim() }]),
  );
}

function replace(option: VariantOption) {
  options.value = options.value.map((o) => (o.id === option.id ? option : o));
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    options.value = await listVariantOptions();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    busy.value = false;
  }
}

function moveOption(index: number, step: number) {
  void run(async () => {
    options.value = await orderVariantOptions(moved(options.value, index, step));
  });
}

function moveValue(option: VariantOption, index: number, step: number) {
  void run(async () => {
    replace(await orderVariantOptionValues(option.id, moved(option.values, index, step)));
  });
}

function addValue(option: VariantOption) {
  const value = (newValues[option.id] ?? '').trim();
  if (!value) return;
  void run(async () => {
    replace(await createVariantOptionValue(option.id, { value }));
    newValues[option.id] = '';
  });
}

async function removeOption(option: VariantOption) {
  if (!(await confirmDelete(option.name))) return;
  await run(async () => {
    await deleteVariantOption(option.id);
    options.value = options.value.filter((o) => o.id !== option.id);
  });
}

async function removeValue(option: VariantOption, value: VariantOptionValue) {
  if (!(await confirmDelete(value.value))) return;
  await run(async () => {
    await deleteVariantOptionValue(option.id, value.id);
    replace({ ...option, values: option.values.filter((v) => v.id !== value.id) });
  });
}

// -- option dialog -------------------------------------------------------------

const optionDialog = ref(false);
const editingOption = ref<VariantOption | null>(null);
const optionForm = reactive<{ name: string; is_color: boolean; texts: Record<string, string> }>({
  name: '',
  is_color: false,
  texts: {},
});

function openOption(option: VariantOption | null) {
  dialogError.value = null;
  editingOption.value = option;
  optionForm.name = option?.name ?? '';
  optionForm.is_color = option?.is_color ?? false;
  optionForm.texts = Object.fromEntries(
    otherLocales.value.map((lang) => [lang, translated(option?.translations, lang, 'name')]),
  );
  optionDialog.value = true;
}

async function saveOption() {
  saving.value = true;
  dialogError.value = null;
  const payload = {
    name: optionForm.name.trim(),
    is_color: optionForm.is_color,
    translations: translationsOf(optionForm.texts, 'name'),
  };
  try {
    if (editingOption.value) {
      replace(await updateVariantOption(editingOption.value.id, payload));
    } else {
      options.value = [...options.value, await createVariantOption(payload)];
    }
    optionDialog.value = false;
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

// -- value dialog --------------------------------------------------------------

const valueDialog = ref(false);
const valueOption = ref<VariantOption | null>(null);
const editingValue = ref<VariantOptionValue | null>(null);
const valueForm = reactive<{ value: string; swatch: string | null; texts: Record<string, string> }>(
  { value: '', swatch: null, texts: {} },
);
/** The native colour picker, kept in step with the hex field. */
const swatchPicker = ref('');
watch(swatchPicker, (hex) => {
  if (valueDialog.value && hex.toUpperCase() !== (valueForm.swatch ?? '').toUpperCase()) {
    valueForm.swatch = hex.toUpperCase();
  }
});

function openValue(option: VariantOption, value: VariantOptionValue) {
  dialogError.value = null;
  valueOption.value = option;
  editingValue.value = value;
  valueForm.value = value.value;
  valueForm.swatch = value.swatch ?? null;
  swatchPicker.value = value.swatch ?? '';
  valueForm.texts = Object.fromEntries(
    otherLocales.value.map((lang) => [lang, translated(value.translations, lang, 'value')]),
  );
  valueDialog.value = true;
}

async function saveValue() {
  if (!valueOption.value || !editingValue.value) return;
  saving.value = true;
  dialogError.value = null;
  try {
    replace(
      await updateVariantOptionValue(valueOption.value.id, editingValue.value.id, {
        value: valueForm.value.trim(),
        swatch: valueForm.swatch || null,
        translations: translationsOf(valueForm.texts, 'value'),
      }),
    );
    valueDialog.value = false;
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

// -- merge dialog --------------------------------------------------------------

const mergeDialog = ref(false);
const mergeOption = ref<VariantOption | null>(null);
const mergeValue = ref<VariantOptionValue | null>(null);
const mergeTarget = ref<string | null>(null);
const mergeTargets = computed(() =>
  mergeValue.value
    ? (mergeOption.value?.values ?? [])
        .filter((v) => v.id !== mergeValue.value?.id)
        .map((v) => ({ label: v.value, value: v.id }))
    : options.value
        .filter((o) => o.id !== mergeOption.value?.id)
        .map((o) => ({ label: o.name, value: o.id })),
);

function openMerge(option: VariantOption, value: VariantOptionValue | null) {
  dialogError.value = null;
  notice.value = null;
  mergeOption.value = option;
  mergeValue.value = value;
  mergeTarget.value = null;
  mergeDialog.value = true;
}

async function performMerge() {
  const option = mergeOption.value;
  if (!option || !mergeTarget.value) return;
  saving.value = true;
  dialogError.value = null;
  try {
    if (mergeValue.value) {
      replace(await mergeVariantOptionValue(option.id, mergeValue.value.id, mergeTarget.value));
      notice.value = t('variant_options.merged');
    } else {
      const result = await mergeVariantOption(option.id, mergeTarget.value);
      options.value = options.value.filter((o) => o.id !== option.id);
      replace(result.target);
      notice.value = t('variant_options.merged_n', { n: result.rewritten_variants });
    }
    mergeDialog.value = false;
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.vo-swatch {
  display: inline-block;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 1px solid var(--n-line-2);
}
.vo-swatch--empty {
  background: repeating-linear-gradient(45deg, var(--n-line) 0 3px, var(--n-paper) 3px 6px);
}
.vo-color-input {
  width: 40px;
  height: 36px;
  padding: 0;
  border: none;
  background: none;
  cursor: pointer;
}
</style>
