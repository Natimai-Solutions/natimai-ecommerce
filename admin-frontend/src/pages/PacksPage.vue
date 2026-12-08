<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('packs.title')" :hint="$t('packs.hint')">
      <template #actions>
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('packs.new')"
          data-testid="packs-new"
          @click="openEdit(null)"
        />
      </template>
    </PageHeader>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <div v-if="loading && !packs.length" class="q-pa-md">
      <q-skeleton v-for="n in 3" :key="n" type="text" class="q-mb-sm" />
    </div>
    <div v-else-if="!packs.length" class="app-empty">
      <q-icon name="ph:stack" size="28px" class="text-subtle" />
      <h3>{{ $t('packs.empty') }}</h3>
      <p>{{ $t('packs.empty_hint') }}</p>
    </div>
    <q-list v-else bordered separator class="rounded-borders">
      <q-item v-for="pack in packs" :key="pack.id" data-testid="pack-row">
        <q-item-section avatar>
          <img v-if="pack.image" :src="pack.image.src" alt="" class="packs__image" />
          <q-icon v-else name="ph:stack" size="24px" class="text-subtle" />
        </q-item-section>
        <q-item-section>
          <q-item-label>
            <RowLink wrap :title="pack.name" data-testid="pack-open" @open="openEdit(pack)">{{
              pack.name
            }}</RowLink>
            <StatusTag
              :label="pack.is_published ? $t('packs.published') : $t('packs.draft')"
              :tone="pack.is_published ? 'ok' : 'neutral'"
            />
          </q-item-label>
          <q-item-label caption>
            /configuration/{{ pack.slug }}
            <span v-if="pack.brand_name"> — {{ pack.brand_name }}</span>
            — {{ $t('packs.n_items', { n: pack.items.length }) }}
            <span v-if="Number(pack.discount_pct) > 0">
              — {{ $t('packs.discount_short', { pct: Number(pack.discount_pct) }) }}</span
            >
          </q-item-label>
          <q-item-label v-if="pack.hidden_count" caption class="text-warning">
            {{ $t('packs.hidden_items', { n: pack.hidden_count }) }}
          </q-item-label>
          <q-item-label
            v-if="pack.blocked_count > pack.hidden_count"
            caption
            class="text-warning"
            data-testid="pack-blocked"
          >
            {{ $t('packs.blocked_items', { n: pack.blocked_count - pack.hidden_count }) }}
          </q-item-label>
        </q-item-section>
        <q-item-section side>
          <div class="row no-wrap q-gutter-xs">
            <q-btn
              flat
              round
              dense
              icon="ph:pencil-simple"
              :aria-label="$t('common.edit')"
              data-testid="pack-edit"
              @click="openEdit(pack)"
            />
            <q-btn
              flat
              round
              dense
              icon="ph:trash"
              color="negative"
              :aria-label="$t('common.delete')"
              @click="remove(pack)"
            />
          </div>
        </q-item-section>
      </q-item>
    </q-list>

    <q-dialog v-model="dialog">
      <q-card class="app-dialog app-dialog--wide">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ editingId ? $t('packs.edit_title') : $t('packs.new') }}
          </h2>
          <AiTextAssist
            entity-type="pack"
            :entity-id="editingId"
            :field-label="packFieldLabel"
            :advice-kinds="['proofread']"
            :advice-texts="packTexts"
            :advice-fields="PACK_AI_FIELDS"
            :suggest="suggestPack"
            translate
            testid="pack-ai"
            class="q-ml-auto"
            @accepted="onPackAccepted"
            @apply="onPackApply"
          />
        </q-card-section>
        <q-form @submit.prevent="submit">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <AiField
              v-model="form.name"
              :ai="{ entityType: 'pack', entityId: editingId, field: 'name' }"
              :field-label="packFieldLabel"
              outlined
              dense
              maxlength="120"
              :label="$t('packs.name')"
              :rules="[(v: string) => !!v.trim() || $t('packs.required')]"
              data-testid="pack-name"
            />
            <q-input
              v-model="form.slug"
              outlined
              dense
              maxlength="120"
              prefix="/configuration/"
              :label="$t('packs.slug')"
              :hint="$t('packs.slug_hint')"
            />
            <AiField
              v-model="form.summary"
              :ai="{ entityType: 'pack', entityId: editingId, field: 'summary' }"
              :field-label="packFieldLabel"
              type="textarea"
              autogrow
              outlined
              maxlength="300"
              counter
              :label="$t('packs.summary')"
            />
            <RichTextEditor
              v-model="form.description"
              :label="$t('packs.description')"
              :ai="{ entityType: 'pack', entityId: editingId, field: 'description' }"
              :ai-field-label="packFieldLabel"
            />
            <template v-for="lang in otherLocales" :key="lang">
              <q-input
                v-model="form.texts[lang]!.name"
                outlined
                dense
                maxlength="120"
                :label="`${$t('packs.name')} (${lang.toUpperCase()})`"
              />
              <q-input
                v-model="form.texts[lang]!.summary"
                type="textarea"
                autogrow
                outlined
                maxlength="300"
                :label="`${$t('packs.summary')} (${lang.toUpperCase()})`"
              />
              <div class="text-caption text-subtle">
                {{ `${$t('packs.description')} (${lang.toUpperCase()})` }}
              </div>
              <RichTextEditor v-model="form.texts[lang]!.description" />
            </template>

            <ImageDropTarget kind="other" :label="$t('packs.choose_image')" @uploaded="onDropped">
              <div class="row items-center q-gutter-sm">
                <img
                  v-if="formImage"
                  :src="formImage"
                  alt=""
                  class="packs__image packs__image--lg"
                />
                <q-btn
                  outline
                  no-caps
                  icon="ph:image"
                  :label="$t('packs.choose_image')"
                  @click="pickerOpen = true"
                />
                <q-btn
                  v-if="form.media_id"
                  flat
                  no-caps
                  color="negative"
                  :label="$t('packs.remove_image')"
                  @click="clearImage"
                />
              </div>
            </ImageDropTarget>
            <q-select
              v-model="form.brand_id"
              :options="brandOptions"
              emit-value
              map-options
              clearable
              outlined
              dense
              :label="$t('packs.brand')"
              :hint="$t('packs.brand_hint')"
            />

            <h3 class="admin-subtitle q-mt-md">{{ $t('packs.items') }}</h3>
            <p class="text-subtle q-ma-none">{{ $t('packs.items_hint') }}</p>
            <q-card
              v-for="(item, index) in form.items"
              :key="item.product_id"
              flat
              bordered
              data-testid="pack-item"
            >
              <q-card-section class="q-gutter-sm">
                <div class="row items-center no-wrap q-gutter-sm">
                  <div class="col">
                    <div class="text-weight-medium" data-testid="pack-item-name">
                      {{ productLabel(item) }}
                    </div>
                    <div class="text-caption text-subtle">
                      <span v-if="item.supplier_sku" class="font-mono">{{
                        item.supplier_sku
                      }}</span>
                      <span v-if="item.issue" class="text-warning" data-testid="pack-item-issue">
                        — {{ $t(`packs.issue.${item.issue}`) }}</span
                      >
                    </div>
                  </div>
                  <q-input
                    v-model.number="item.quantity"
                    type="number"
                    min="1"
                    max="999"
                    dense
                    outlined
                    style="width: 80px"
                    :label="$t('packs.quantity')"
                  />
                  <q-toggle v-model="item.is_optional" dense :label="$t('packs.optional')" />
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:arrow-up"
                    :disable="index === 0"
                    :aria-label="$t('brands.move_up')"
                    @click="move(index, -1)"
                  />
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:arrow-down"
                    :disable="index === form.items.length - 1"
                    :aria-label="$t('brands.move_down')"
                    @click="move(index, 1)"
                  />
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:x"
                    :aria-label="$t('packs.remove_item')"
                    @click="form.items.splice(index, 1)"
                  />
                </div>
                <AiField
                  v-model="item.note"
                  :ai="{ entityType: 'pack_item', entityId: item.id, field: 'note' }"
                  :field-label="packFieldLabel"
                  outlined
                  dense
                  maxlength="160"
                  :label="$t('packs.note')"
                  :hint="$t('packs.note_hint')"
                  @accepted="void load()"
                />
                <q-input
                  v-for="lang in otherLocales"
                  :key="lang"
                  v-model="item.notes[lang]"
                  outlined
                  dense
                  maxlength="160"
                  :label="`${$t('packs.note')} (${lang.toUpperCase()})`"
                />
              </q-card-section>
            </q-card>
            <q-select
              :model-value="null"
              :options="productChoices"
              :label="$t('packs.add_item')"
              use-input
              input-debounce="300"
              outlined
              dense
              hide-selected
              data-testid="pack-add-item"
              @filter="filterProducts"
              @update:model-value="addItem"
            >
              <template #no-option>
                <q-item>
                  <q-item-section class="text-subtle">{{ $t('brands.pick_none') }}</q-item-section>
                </q-item>
              </template>
            </q-select>

            <div class="row items-center q-gutter-md q-mt-sm">
              <q-toggle v-model="form.is_published" :label="$t('packs.publish')" />
              <q-input
                v-model.number="form.position"
                type="number"
                min="0"
                dense
                outlined
                style="width: 120px"
                :label="$t('packs.position')"
              />
              <q-input
                v-model.number="form.discount_pct"
                type="number"
                min="0"
                max="50"
                step="0.5"
                dense
                outlined
                suffix="%"
                style="width: 160px"
                :label="$t('packs.discount')"
                :hint="$t('packs.discount_hint')"
                data-testid="pack-discount"
              />
            </div>
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" @click="dialog = false" />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('common.save')"
              :loading="saving"
              data-testid="pack-save"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <MediaPicker v-model="pickerOpen" kind="other" @select="onPick" />
  </q-page>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';

import ImageDropTarget from '@/components/ImageDropTarget.vue';
import AiField from '@/components/ai/AiField.vue';
import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import MediaPicker from '@/components/MediaPicker.vue';
import PageHeader from '@/components/PageHeader.vue';
import RowLink from '@/components/table/RowLink.vue';
import RichTextEditor from '@/components/RichTextEditor.vue';
import { useConfirm } from '@/composables/useConfirm';
import { extractApiError } from '@/api/errors';
import { listBrands } from '@/api/brands';
import {
  deletePack,
  listPacks,
  savePack,
  searchPackProducts,
  type AdminPack,
  type PackProductChoice,
} from '@/api/packs';
import type { MediaAsset } from '@/api/media';
import { useShopConfigStore } from '@/stores/shopConfig';
import { packProductLabel, type PackProductNaming } from '@/utils/packs';
import { replaceOnce } from '@/utils/aiAssist';
import { provideAiForm } from '@/composables/useAiForm';
import { useFormSnapshot } from '@/composables/useUnsavedGuard';

const { t } = useI18n();
const shop = useShopConfigStore();
const { confirmDelete } = useConfirm();
/** The languages offered besides the shop's own (the source text). */
const otherLocales = computed<string[]>(() =>
  (shop.config?.available_locales ?? ['fr', 'en']).slice(1),
);

const packs = ref<AdminPack[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);

const dialog = ref(false);
const dialogError = ref<string | null>(null);
const saving = ref(false);
const editingId = ref<string | null>(null);
const pickerOpen = ref(false);
const formImage = ref<string | null>(null);

interface ItemForm {
  /** The stored component (its AI help); `null` until saved. */
  id: string | null;
  product_id: string;
  product_name: string;
  supplier_sku: string | null;
  /** A variant: its parent's name and option values. */
  parent_name: string | null;
  variant_options: Record<string, string> | null;
  visible: boolean;
  /** What keeps it from being bought directly, as the server last saw it. */
  issue: AdminPack['items'][number]['issue'];
  quantity: number;
  is_optional: boolean;
  note: string;
  notes: Record<string, string>;
}
interface PackForm {
  name: string;
  slug: string;
  summary: string;
  description: string;
  media_id: string | null;
  brand_id: string | null;
  is_published: boolean;
  position: number;
  /** D2: off the required items when the cart holds them all. */
  discount_pct: number;
  texts: Record<string, { name: string; summary: string; description: string }>;
  items: ItemForm[];
}
const form = reactive<PackForm>({
  name: '',
  slug: '',
  summary: '',
  description: '',
  media_id: null,
  brand_id: null,
  is_published: false,
  position: 0,
  discount_pct: 0,
  texts: {},
  items: [],
});
// The AI help asks to save first while the form holds unsaved edits.
const snapshot = useFormSnapshot(() => form);
provideAiForm(snapshot);

const brandOptions = ref<{ label: string; value: string }[]>([]);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    packs.value = await listPacks();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

async function loadBrands() {
  try {
    const page = await listBrands({});
    brandOptions.value = page.data
      .filter((b) => b.is_validated)
      .map((b) => ({ label: b.name, value: b.id }));
  } catch {
    brandOptions.value = [];
  }
}

function text(source: Record<string, unknown> | undefined, field: string): string {
  const value = source?.[field];
  return typeof value === 'string' ? value : '';
}

function openEdit(pack: AdminPack | null) {
  editingId.value = pack?.id ?? null;
  dialogError.value = null;
  form.name = pack?.name ?? '';
  form.slug = pack?.slug ?? '';
  form.summary = pack?.summary ?? '';
  form.description = pack?.description ?? '';
  form.media_id = pack?.media_id ?? null;
  form.brand_id = pack?.brand_id ?? null;
  form.is_published = pack?.is_published ?? false;
  form.position = pack?.position ?? 0;
  form.discount_pct = Number(pack?.discount_pct ?? 0);
  formImage.value = pack?.image?.src ?? null;
  form.texts = Object.fromEntries(
    otherLocales.value.map((lang) => {
      const entry = (pack?.translations ?? {})[lang] as Record<string, unknown> | undefined;
      return [
        lang,
        {
          name: text(entry, 'name'),
          summary: text(entry, 'summary'),
          description: text(entry, 'description'),
        },
      ];
    }),
  );
  form.items = (pack?.items ?? []).map((item) => ({
    id: item.id ?? null,
    product_id: item.product_id,
    product_name: item.product_name,
    supplier_sku: item.supplier_sku ?? null,
    parent_name: item.parent_name ?? null,
    variant_options: item.variant_options ?? null,
    visible: item.visible,
    issue: item.issue ?? null,
    quantity: item.quantity,
    is_optional: item.is_optional,
    note: item.note ?? '',
    notes: Object.fromEntries(
      otherLocales.value.map((lang) => [
        lang,
        text((item.translations ?? {})[lang] as Record<string, unknown> | undefined, 'note'),
      ]),
    ),
  }));
  snapshot.take();
  dialog.value = true;
}

function onPick(asset: MediaAsset) {
  form.media_id = asset.id;
  formImage.value = asset.url;
  pickerOpen.value = false;
}

/** An image dropped on the slot, uploaded without opening the library. */
function onDropped(assets: MediaAsset[]) {
  const asset = assets[assets.length - 1];
  if (asset) onPick(asset);
}

function clearImage() {
  form.media_id = null;
  formImage.value = null;
}

function move(index: number, step: number) {
  const target = index + step;
  if (target < 0 || target >= form.items.length) return;
  const [moved] = form.items.splice(index, 1);
  if (moved) form.items.splice(target, 0, moved);
}

/** « Parent — 8 Go / Noir (déclinaison) » for a variant, its name otherwise. */
function productLabel(product: PackProductNaming): string {
  return packProductLabel(product, (values) => t('packs.variant_label', values));
}

type Choice = { value: string; label: string; product: PackProductChoice };
const productChoices = ref<Choice[]>([]);
function filterProducts(term: string, update: (fn: () => void) => void) {
  const query = term.trim();
  if (query.length < 2) {
    update(() => (productChoices.value = []));
    return;
  }
  void searchPackProducts(query)
    .then((found) =>
      update(() => {
        productChoices.value = found
          .filter((p) => !form.items.some((item) => item.product_id === p.id))
          .map((p) => {
            const name = productLabel({
              product_name: p.name,
              parent_name: p.parent_name ?? null,
              variant_options: p.variant_options ?? null,
            });
            return {
              value: p.id,
              label: p.supplier_sku ? `${name} · ${p.supplier_sku}` : name,
              product: p,
            };
          });
      }),
    )
    .catch(() => update(() => (productChoices.value = [])));
}

function addItem(choice: Choice | null) {
  if (!choice) return;
  form.items.push({
    id: null,
    product_id: choice.product.id,
    product_name: choice.product.name,
    supplier_sku: choice.product.supplier_sku ?? null,
    parent_name: choice.product.parent_name ?? null,
    variant_options: choice.product.variant_options ?? null,
    visible: true,
    issue: null,
    quantity: 1,
    is_optional: false,
    note: '',
    notes: Object.fromEntries(otherLocales.value.map((lang) => [lang, ''])),
  });
}

// -- AI help (lot 6): drafts saved by the server, advice into the form ----

const PACK_AI_FIELDS = ['name', 'summary', 'description'] as const;
type PackAiField = (typeof PACK_AI_FIELDS)[number];
const isPackField = (field: string): field is PackAiField =>
  (PACK_AI_FIELDS as readonly string[]).includes(field);

function packFieldLabel(field: string): string {
  return field === 'note' ? t('packs.note') : t(`packs.${field}`);
}

function packTexts(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const field of PACK_AI_FIELDS) {
    const value = field === 'description' && blankHtml(form[field]) ? '' : form[field].trim();
    if (value) out[field] = value;
  }
  return out;
}

function suggestPack(field: string, original: string, replacement: string): boolean {
  if (!isPackField(field)) return false;
  const next = replaceOnce(form[field], original, replacement);
  if (next === null) return false;
  form[field] = next;
  return true;
}

function onPackApply(payload: { fields: Record<string, string> }) {
  for (const [field, value] of Object.entries(payload.fields)) {
    if (isPackField(field)) form[field] = value;
  }
}

/** The server saved the texts: show them, refresh the list. */
function onPackAccepted(payload: {
  mode: 'write' | 'translate';
  lang: string;
  fields: Record<string, string>;
}) {
  for (const [field, value] of Object.entries(payload.fields)) {
    if (!isPackField(field)) continue;
    if (payload.mode === 'write') form[field] = value;
    else if (form.texts[payload.lang]) form.texts[payload.lang]![field] = value;
  }
  void load();
}

function blankHtml(html: string): boolean {
  return !html.replace(/<p>(<br\s*\/?>)?<\/p>/g, '').trim();
}

async function submit() {
  saving.value = true;
  dialogError.value = null;
  try {
    await savePack(
      {
        name: form.name.trim(),
        slug: form.slug.trim() || null,
        summary: form.summary.trim() || null,
        description: blankHtml(form.description) ? null : form.description,
        media_id: form.media_id,
        brand_id: form.brand_id,
        is_published: form.is_published,
        position: Math.max(0, Math.floor(Number(form.position) || 0)),
        discount_pct: String(Math.min(50, Math.max(0, Number(form.discount_pct) || 0))),
        translations: Object.fromEntries(
          Object.entries(form.texts)
            .map(([lang, texts]) => {
              const out: Record<string, string> = {};
              if (texts.name.trim()) out['name'] = texts.name.trim();
              if (texts.summary.trim()) out['summary'] = texts.summary.trim();
              if (!blankHtml(texts.description)) out['description'] = texts.description;
              return [lang, out] as const;
            })
            .filter(([, out]) => Object.keys(out).length),
        ),
        items: form.items.map((item) => ({
          product_id: item.product_id,
          quantity: Math.min(999, Math.max(1, Math.floor(Number(item.quantity) || 1))),
          is_optional: item.is_optional,
          note: item.note.trim() || null,
          translations: Object.fromEntries(
            Object.entries(item.notes)
              .filter(([, note]) => note.trim())
              .map(([lang, note]) => [lang, { note: note.trim() }]),
          ),
        })),
      },
      editingId.value ?? undefined,
    );
    dialog.value = false;
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

async function remove(pack: AdminPack) {
  if (!(await confirmDelete(pack.name))) return;
  error.value = null;
  try {
    await deletePack(pack.id);
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.delete_failed');
  }
}

onMounted(() => {
  void load();
  void loadBrands();
});
</script>

<style scoped lang="scss">
.packs__image {
  width: 40px;
  height: 40px;
  object-fit: contain;
  border-radius: 6px;
}

.packs__image--lg {
  width: 120px;
  height: 80px;
}
</style>
