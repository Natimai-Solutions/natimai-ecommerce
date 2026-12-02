<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('brands.title')" :hint="$t('brands.hint')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:link"
          :label="$t('brands.link_now')"
          :loading="linking"
          data-testid="brands-link"
          @click="linkNow"
        />
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('brands.new')"
          data-testid="brands-new"
          @click="openEdit(null)"
        />
      </template>
    </PageHeader>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>
    <AppNotice v-if="info" tone="success" class="q-mb-md">{{ info }}</AppNotice>
    <AppNotice
      v-if="toValidate > 0 && !onlyToValidate"
      tone="warning"
      class="q-mb-md"
      data-testid="brands-to-validate"
    >
      {{ $t('brands.to_validate_notice', { n: toValidate }, toValidate) }}
      <template #action>
        <q-btn
          flat
          dense
          no-caps
          :label="$t('brands.show_to_validate')"
          @click="((onlyToValidate = true), load())"
        />
      </template>
    </AppNotice>

    <div class="row items-center q-gutter-sm q-mb-md">
      <q-input
        v-model="search"
        outlined
        dense
        clearable
        debounce="300"
        class="brands__search"
        :placeholder="$t('brands.search')"
        @update:model-value="load"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-toggle
        v-model="onlyToValidate"
        :label="$t('brands.only_to_validate', { n: toValidate })"
        @update:model-value="load"
      />
    </div>

    <div v-if="loading && !brands.length" class="q-pa-md">
      <q-skeleton v-for="n in 4" :key="n" type="text" class="q-mb-sm" />
    </div>
    <div v-else-if="!brands.length" class="app-empty">
      <q-icon name="ph:tag" size="28px" class="text-subtle" />
      <h3>{{ $t('brands.empty') }}</h3>
    </div>
    <q-list v-else bordered separator class="rounded-borders">
      <q-item v-for="brand in brands" :key="brand.id" data-testid="brand-row">
        <q-item-section avatar>
          <img v-if="brand.logo" :src="brand.logo.src" alt="" class="brands__logo" />
          <q-icon v-else name="ph:tag" size="24px" class="text-subtle" />
        </q-item-section>
        <q-item-section>
          <q-item-label class="text-weight-medium">
            {{ brand.name }}
            <q-badge
              v-if="!brand.is_validated"
              color="warning"
              text-color="dark"
              class="q-ml-sm"
              :label="$t('brands.to_validate')"
            />
            <q-badge
              v-else-if="!brand.is_active"
              outline
              color="primary"
              class="q-ml-sm"
              :label="$t('brands.hidden')"
            />
            <StatusTag
              v-if="aiOn && hasPending(brand.ai_pending)"
              tone="warn"
              icon="ph:sparkle"
              class="q-ml-sm"
              :label="$t('ai.pending_badge')"
              data-testid="brand-ai-pending"
            />
          </q-item-label>
          <q-item-label caption>
            /marque/{{ brand.slug }} ·
            {{ $t('brands.products', { n: brand.product_count }, brand.product_count) }}
            <template v-if="brand.aliases?.length">
              · {{ $t('brands.aliases_short') }} {{ brand.aliases.join(', ') }}
            </template>
          </q-item-label>
        </q-item-section>
        <q-item-section side>
          <div class="row no-wrap">
            <q-btn
              v-if="!brand.is_validated"
              flat
              dense
              no-caps
              color="positive"
              icon="ph:check"
              :label="$t('brands.validate')"
              data-testid="brand-validate"
              @click="validate(brand)"
            />
            <q-btn
              flat
              round
              dense
              icon="ph:arrows-merge"
              :aria-label="$t('brands.merge')"
              @click="openMerge(brand)"
            >
              <q-tooltip>{{ $t('brands.merge') }}</q-tooltip>
            </q-btn>
            <q-btn
              flat
              round
              dense
              icon="ph:pencil-simple"
              :aria-label="$t('common.edit')"
              data-testid="brand-edit"
              @click="openEdit(brand)"
            />
            <q-btn
              flat
              round
              dense
              icon="ph:trash"
              color="negative"
              :aria-label="$t('common.delete')"
              @click="remove(brand)"
            />
          </div>
        </q-item-section>
      </q-item>
    </q-list>

    <q-dialog v-model="dialog">
      <q-card class="app-dialog app-dialog--wide">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ editingId ? $t('brands.edit_title') : $t('brands.new') }}
          </h2>
        </q-card-section>
        <q-tabs v-model="tab" dense align="left" no-caps class="q-px-md" data-testid="brand-tabs">
          <q-tab name="sheet" :label="$t('brands.tab_sheet')" />
          <q-tab name="page" :label="$t('brands.tab_page')" data-testid="brand-tab-page" />
          <q-tab
            name="picks"
            :label="$t('brands.tab_picks')"
            :disable="!editingId"
            data-testid="brand-tab-picks"
          >
            <q-tooltip v-if="!editingId">{{ $t('brands.picks_after_create') }}</q-tooltip>
          </q-tab>
        </q-tabs>
        <q-separator />
        <q-form @submit.prevent="submit">
          <AppNotice v-if="dialogError" tone="error" dense class="q-ma-md">{{
            dialogError
          }}</AppNotice>
          <q-card-section
            v-if="aiOn && editingId && tab !== 'picks'"
            class="brands__ai q-gutter-sm"
            data-testid="brand-ai"
          >
            <div class="row items-center q-gutter-sm">
              <q-btn
                outline
                no-caps
                color="primary"
                icon="ph:sparkle"
                :label="$t('brands.ai_propose')"
                :disable="brandAi.busy.value"
                data-testid="brand-ai-open"
                @click="aiPanel = !aiPanel"
              />
              <template v-if="brandAi.draft.value">
                <StatusTag tone="warn" icon="ph:sparkle" :label="$t('ai.pending_badge')" />
                <q-btn
                  flat
                  dense
                  no-caps
                  :label="$t('ai.review')"
                  data-testid="brand-ai-review"
                  @click="openReview('brand')"
                />
              </template>
            </div>
            <div v-if="aiPanel" class="q-gutter-sm">
              <p class="admin-hint q-mb-none">{{ $t('brands.ai_hint') }}</p>
              <q-input
                v-model="aiInstructions"
                :label="$t('ai.instructions')"
                outlined
                dense
                maxlength="1000"
              />
              <q-input
                v-model="aiFacts"
                type="textarea"
                autogrow
                outlined
                dense
                counter
                maxlength="2000"
                :label="$t('brands.ai_facts')"
                :hint="$t('brands.ai_facts_hint')"
                data-testid="brand-ai-facts"
              />
              <q-checkbox
                v-if="brandAi.insufficient.value"
                v-model="aiForce"
                :label="$t('brands.ai_force')"
              />
              <p v-if="brandAi.estimateText.value" class="admin-hint q-mb-none">
                {{ brandAi.estimateText.value }}
              </p>
              <div class="row items-center q-gutter-sm">
                <q-btn
                  unelevated
                  no-caps
                  color="primary"
                  :label="$t('ai.generate')"
                  :loading="brandAi.busy.value"
                  data-testid="brand-ai-generate"
                  @click="generateBrand()"
                />
                <span v-if="brandAi.busy.value" class="admin-hint">{{ $t('ai.generating') }}</span>
              </div>
            </div>
            <AppNotice v-if="brandAi.error.value && !reviewOpen" tone="error" dense>
              {{ brandAi.error.value }}
            </AppNotice>
          </q-card-section>
          <q-card-section v-show="tab === 'page'" class="q-gutter-sm">
            <p class="text-subtle q-ma-none">{{ $t('brands.page_hint') }}</p>
            <ImageDropTarget
              kind="other"
              :label="$t('brands.choose_hero')"
              @uploaded="(assets) => onDropped('hero', assets)"
            >
              <div class="row items-center q-gutter-sm">
                <img v-if="formHero" :src="formHero" alt="" class="brands__hero" />
                <q-btn
                  outline
                  no-caps
                  icon="ph:image"
                  :label="$t('brands.choose_hero')"
                  @click="openPicker('hero')"
                />
                <q-btn
                  v-if="form.hero_media_id"
                  flat
                  no-caps
                  color="negative"
                  :label="$t('brands.remove_hero')"
                  @click="clearHero"
                />
              </div>
            </ImageDropTarget>
            <div class="text-caption text-subtle">{{ $t('brands.long_description') }}</div>
            <RichTextEditor v-model="form.long_description" data-testid="brand-long" />
            <template v-for="lang in otherLocales" :key="`long-${lang}`">
              <div class="text-caption text-subtle">
                {{ `${$t('brands.long_description')} (${lang.toUpperCase()})` }}
              </div>
              <RichTextEditor v-model="form.long_translations[lang]!" />
            </template>
            <q-separator class="q-my-md" />
            <div class="text-subtitle2">{{ $t('brands.quote_block') }}</div>
            <p class="text-subtle q-ma-none">{{ $t('brands.quote_hint') }}</p>
            <q-input
              v-model="form.quote_title"
              outlined
              dense
              maxlength="120"
              :label="$t('brands.quote_title')"
              stack-label
              :placeholder="$t('brands.quote_default_title')"
              data-testid="brand-quote-title"
            />
            <q-input
              v-model="form.quote_text"
              type="textarea"
              autogrow
              outlined
              maxlength="300"
              counter
              :label="$t('brands.quote_text')"
              stack-label
              :placeholder="$t('brands.quote_default_text')"
              data-testid="brand-quote-text"
            />
            <template v-for="lang in otherLocales" :key="`quote-${lang}`">
              <q-input
                v-model="form.quote_translations[lang]!.quote_title"
                outlined
                dense
                maxlength="120"
                :label="`${$t('brands.quote_title')} (${lang.toUpperCase()})`"
              />
              <q-input
                v-model="form.quote_translations[lang]!.quote_text"
                type="textarea"
                autogrow
                outlined
                maxlength="300"
                :label="`${$t('brands.quote_text')} (${lang.toUpperCase()})`"
              />
            </template>
          </q-card-section>
          <q-card-section v-show="tab === 'picks'" class="q-gutter-sm" data-testid="brand-picks">
            <p class="text-subtle q-ma-none">{{ $t('brands.picks_hint') }}</p>
            <AppNotice v-if="hookAi.error.value && !reviewOpen" tone="error" dense>
              {{ hookAi.error.value }}
            </AppNotice>
            <q-inner-loading :showing="picksLoading" />
            <div v-if="!picks.length && !picksLoading" class="text-subtle">
              {{ $t('brands.picks_empty') }}
            </div>
            <q-card v-for="(pick, index) in picks" :key="pick.product_id" flat bordered>
              <q-card-section class="q-gutter-sm">
                <div class="row items-center no-wrap q-gutter-sm">
                  <div class="col">
                    <div class="text-weight-medium">{{ pick.product_name }}</div>
                    <div class="text-caption text-subtle">
                      <span v-if="pick.supplier_sku" class="font-mono">{{
                        pick.supplier_sku
                      }}</span>
                      <span v-if="pick.other_brand" data-testid="brand-pick-other">
                        —
                        {{ $t('brands.pick_other_brand', { name: pick.brand_name ?? '?' }) }}</span
                      >
                      <span v-if="!pick.visible" class="text-warning">
                        — {{ $t('brands.pick_hidden') }}</span
                      >
                    </div>
                  </div>
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:arrow-up"
                    :disable="index === 0"
                    :aria-label="$t('brands.move_up')"
                    @click="movePick(index, -1)"
                  />
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:arrow-down"
                    :disable="index === picks.length - 1"
                    :aria-label="$t('brands.move_down')"
                    @click="movePick(index, 1)"
                  />
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:x"
                    :aria-label="$t('brands.pick_remove')"
                    @click="picks.splice(index, 1)"
                  />
                </div>
                <div class="row q-col-gutter-sm">
                  <q-input
                    v-model="pick.label"
                    class="col-12 col-sm-4"
                    outlined
                    dense
                    maxlength="60"
                    :label="$t('brands.pick_label')"
                    :hint="$t('brands.pick_label_hint')"
                  />
                  <q-input
                    v-model="pick.pitch"
                    class="col-12 col-sm-8"
                    outlined
                    dense
                    autogrow
                    maxlength="240"
                    :label="$t('brands.pick_pitch')"
                  />
                </div>
                <div v-if="aiOn" class="row items-center q-gutter-sm">
                  <q-btn
                    flat
                    dense
                    no-caps
                    color="primary"
                    icon="ph:sparkle"
                    :label="$t('brands.ai_hook')"
                    :disable="!pick.id || hookAi.busy.value"
                    :loading="hookAi.busy.value && hookAi.target.value === pick.id"
                    data-testid="brand-pick-ai"
                    @click="generateHook(pick)"
                  >
                    <q-tooltip v-if="!pick.id">{{ $t('brands.ai_hook_save_first') }}</q-tooltip>
                  </q-btn>
                  <template v-if="pick.ai_pending">
                    <StatusTag tone="warn" icon="ph:sparkle" :label="$t('ai.pending_badge')" />
                    <q-btn
                      flat
                      dense
                      no-caps
                      :label="$t('ai.review')"
                      :disable="hookAi.busy.value"
                      @click="reviewHook(pick)"
                    />
                  </template>
                  <span
                    v-if="hookAi.busy.value && hookAi.target.value === pick.id"
                    class="admin-hint"
                    >{{ $t('ai.generating') }}</span
                  >
                </div>
                <div v-for="lang in otherLocales" :key="lang" class="row q-col-gutter-sm">
                  <q-input
                    v-model="pick.texts[lang]!.label"
                    class="col-12 col-sm-4"
                    outlined
                    dense
                    maxlength="60"
                    :label="`${$t('brands.pick_label')} (${lang.toUpperCase()})`"
                  />
                  <q-input
                    v-model="pick.texts[lang]!.pitch"
                    class="col-12 col-sm-8"
                    outlined
                    dense
                    autogrow
                    maxlength="240"
                    :label="`${$t('brands.pick_pitch')} (${lang.toUpperCase()})`"
                  />
                </div>
              </q-card-section>
            </q-card>
            <q-select
              :model-value="null"
              :options="pickChoices"
              :label="$t('brands.pick_add')"
              use-input
              input-debounce="300"
              outlined
              dense
              hide-selected
              data-testid="brand-pick-add"
              @filter="filterPicks"
              @update:model-value="addPick"
            >
              <template #no-option>
                <q-item>
                  <q-item-section class="text-subtle">{{ $t('brands.pick_none') }}</q-item-section>
                </q-item>
              </template>
            </q-select>
          </q-card-section>
          <q-card-section v-show="tab === 'sheet'" class="q-gutter-sm">
            <q-input
              v-model="form.name"
              outlined
              dense
              maxlength="100"
              :label="$t('brands.name')"
              :rules="[(v: string) => !!v.trim() || $t('brands.required')]"
              data-testid="brand-name"
            />
            <q-input
              v-model="form.slug"
              outlined
              dense
              maxlength="120"
              prefix="/marque/"
              :label="$t('brands.slug')"
              :hint="$t('brands.slug_hint')"
            />
            <q-input
              v-model="form.description"
              type="textarea"
              autogrow
              outlined
              maxlength="500"
              counter
              :label="$t('brands.description')"
            />
            <q-input
              v-for="lang in otherLocales"
              :key="lang"
              v-model="form.translations[lang]!"
              type="textarea"
              autogrow
              outlined
              maxlength="500"
              :label="`${$t('brands.description')} (${lang.toUpperCase()})`"
              :data-testid="`brand-description-${lang}`"
            />
            <ImageDropTarget
              kind="other"
              :label="$t('brands.choose_logo')"
              @uploaded="(assets) => onDropped('logo', assets)"
            >
              <div class="row items-center q-gutter-sm">
                <img v-if="formLogo" :src="formLogo" alt="" class="brands__logo brands__logo--lg" />
                <q-btn
                  outline
                  no-caps
                  icon="ph:image"
                  :label="$t('brands.choose_logo')"
                  @click="openPicker('logo')"
                />
                <q-btn
                  v-if="form.media_id"
                  flat
                  no-caps
                  color="negative"
                  :label="$t('brands.remove_logo')"
                  @click="clearLogo"
                />
              </div>
            </ImageDropTarget>
            <q-select
              v-model="form.aliases"
              outlined
              dense
              multiple
              use-chips
              use-input
              hide-dropdown-icon
              new-value-mode="add-unique"
              input-debounce="0"
              :label="$t('brands.aliases')"
              :hint="$t('brands.aliases_hint')"
            />
            <q-toggle v-model="form.is_validated" :label="$t('brands.validated')" />
            <q-toggle v-model="form.is_active" :label="$t('brands.active')" />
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
              data-testid="brand-save"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <q-dialog v-model="reviewOpen">
      <q-card class="app-dialog app-dialog--wide" data-testid="brand-ai-dialog">
        <q-card-section class="app-dialog__head row items-center">
          <h2 class="app-dialog__title col">
            {{ reviewKind === 'brand' ? $t('ai.compare_title') : $t('brands.ai_hook_title') }}
          </h2>
          <q-btn v-close-popup flat round dense icon="ph:x" :aria-label="$t('ai.close')" />
        </q-card-section>
        <q-card-section>
          <AppNotice v-if="reviewAi.error.value" tone="error" dense class="q-mb-sm">
            {{ reviewAi.error.value }}
          </AppNotice>
          <AiDraftCompare
            v-if="reviewAi.draft.value"
            :draft="reviewAi.draft.value"
            :busy="reviewAi.busy.value || reviewAi.accepting.value"
            :can-force="reviewAi.canForce.value"
            :field-label="aiFieldLabel"
            @accept="onAiAccept"
            @reject="onAiReject"
            @regenerate="onAiRegenerate"
          />
        </q-card-section>
      </q-card>
    </q-dialog>

    <q-dialog v-model="mergeDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('brands.merge_title', { name: merging?.name }) }}</h2>
        </q-card-section>
        <q-card-section class="q-gutter-sm">
          <p class="text-subtle q-ma-none">{{ $t('brands.merge_hint') }}</p>
          <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
          <q-select
            v-model="mergeTarget"
            outlined
            dense
            emit-value
            map-options
            :options="mergeOptions"
            :label="$t('brands.merge_into')"
            data-testid="brand-merge-target"
          />
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.cancel')" @click="mergeDialog = false" />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :disable="!mergeTarget"
            :loading="saving"
            :label="$t('brands.merge')"
            data-testid="brand-merge-save"
            @click="submitMerge"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <MediaPicker v-model="pickerOpen" kind="other" @select="onPick" />
  </q-page>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';

import AiDraftCompare from '@/components/AiDraftCompare.vue';
import { useAiDraft, type AiFields } from '@/composables/useAiDraft';

import ImageDropTarget from '@/components/ImageDropTarget.vue';
import MediaPicker from '@/components/MediaPicker.vue';
import PageHeader from '@/components/PageHeader.vue';
import RichTextEditor from '@/components/RichTextEditor.vue';
import { useConfirm } from '@/composables/useConfirm';
import { extractApiError } from '@/api/errors';
import {
  deleteBrand,
  getBrandHighlights,
  linkBrands,
  listBrands,
  mergeBrand,
  saveBrand,
  saveBrandHighlights,
  searchHighlightCandidates,
  type AdminBrand,
  type BrandHighlightCandidate,
} from '@/api/brands';
import type { MediaAsset } from '@/api/media';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const shop = useShopConfigStore();
/** The languages offered besides the shop's own (the source text). */
const otherLocales = computed<string[]>(() =>
  (shop.config?.available_locales ?? ['fr', 'en']).slice(1),
);
const { confirmDelete } = useConfirm();

const brands = ref<AdminBrand[]>([]);
const toValidate = ref(0);
const loading = ref(false);
const linking = ref(false);
const error = ref<string | null>(null);
const info = ref<string | null>(null);
const search = ref<string | null>('');
const onlyToValidate = ref(false);

const dialog = ref(false);
const dialogError = ref<string | null>(null);
const saving = ref(false);
const editingId = ref<string | null>(null);
const pickerOpen = ref(false);
/** What the media library picks for: the logo or the page banner. */
const pickerFor = ref<'logo' | 'hero'>('logo');
const formLogo = ref<string | null>(null);
const formHero = ref<string | null>(null);
const tab = ref<'sheet' | 'page' | 'picks'>('sheet');

interface BrandForm {
  /** The description in the other offered languages. */
  translations: Record<string, string>;
  /** The long text in the other offered languages. */
  long_translations: Record<string, string>;
  /** The quote block's title and text in the other offered languages. */
  quote_translations: Record<string, { quote_title: string; quote_text: string }>;
  quote_title: string;
  quote_text: string;
  name: string;
  slug: string;
  description: string;
  long_description: string;
  media_id: string | null;
  hero_media_id: string | null;
  aliases: string[];
  is_validated: boolean;
  is_active: boolean;
}

const form = reactive<BrandForm>({
  translations: {},
  long_translations: {},
  quote_translations: {},
  quote_title: '',
  quote_text: '',
  name: '',
  slug: '',
  description: '',
  long_description: '',
  media_id: null,
  hero_media_id: null,
  aliases: [],
  is_validated: true,
  is_active: true,
});

const mergeDialog = ref(false);
const merging = ref<AdminBrand | null>(null);
const mergeTarget = ref<string | null>(null);
const mergeOptions = computed(() =>
  brands.value
    .filter((b) => b.id !== merging.value?.id)
    .map((b) => ({ label: b.name, value: b.id })),
);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const page = await listBrands({
      q: search.value?.trim() || null,
      to_validate: onlyToValidate.value,
    });
    brands.value = page.data;
    toValidate.value = page.to_validate;
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

function bodyOf(brand: AdminBrand) {
  return {
    name: brand.name,
    slug: brand.slug,
    description: brand.description ?? null,
    // Sent back as they are: the save replaces every field of the sheet.
    long_description: brand.long_description ?? null,
    hero_media_id: brand.hero_media_id ?? null,
    quote_title: brand.quote_title ?? null,
    quote_text: brand.quote_text ?? null,
    media_id: brand.media_id ?? null,
    aliases: brand.aliases ?? [],
    is_validated: brand.is_validated,
    is_active: brand.is_active,
    // Sent back as they are: an empty mapping would erase them.
    translations: brand.translations ?? {},
  };
}

function translatedText(brand: AdminBrand | null, lang: string, field: string): string {
  const texts = (brand?.translations ?? {})[lang] as Record<string, unknown> | undefined;
  const value = texts?.[field];
  return typeof value === 'string' ? value : '';
}

function openEdit(brand: AdminBrand | null) {
  editingId.value = brand?.id ?? null;
  dialogError.value = null;
  tab.value = 'sheet';
  form.name = brand?.name ?? '';
  form.slug = brand?.slug ?? '';
  form.description = brand?.description ?? '';
  form.long_description = brand?.long_description ?? '';
  form.media_id = brand?.media_id ?? null;
  form.hero_media_id = brand?.hero_media_id ?? null;
  form.long_translations = Object.fromEntries(
    otherLocales.value.map((lang) => [lang, translatedText(brand, lang, 'long_description')]),
  );
  form.quote_title = brand?.quote_title ?? '';
  form.quote_text = brand?.quote_text ?? '';
  form.quote_translations = Object.fromEntries(
    otherLocales.value.map((lang) => [
      lang,
      {
        quote_title: translatedText(brand, lang, 'quote_title'),
        quote_text: translatedText(brand, lang, 'quote_text'),
      },
    ]),
  );
  formHero.value = brand?.hero?.src ?? null;
  void loadPicks(brand);
  form.aliases = [...(brand?.aliases ?? [])];
  form.is_validated = brand?.is_validated ?? true;
  form.is_active = brand?.is_active ?? true;
  form.translations = Object.fromEntries(
    otherLocales.value.map((lang) => [lang, translatedText(brand, lang, 'description')]),
  );
  formLogo.value = brand?.logo?.src ?? null;
  resetAi();
  if (brand && aiOn.value) void brandAi.loadOpen(brand.id);
  dialog.value = true;
}

function openPicker(target: 'logo' | 'hero') {
  pickerFor.value = target;
  pickerOpen.value = true;
}

function onPick(asset: MediaAsset) {
  if (pickerFor.value === 'hero') {
    form.hero_media_id = asset.id;
    formHero.value = asset.url;
  } else {
    form.media_id = asset.id;
    formLogo.value = asset.url;
  }
  pickerOpen.value = false;
}

/** An image dropped on the logo or hero slot, uploaded without the library. */
function onDropped(target: 'logo' | 'hero', assets: MediaAsset[]) {
  const asset = assets[assets.length - 1];
  if (!asset) return;
  pickerFor.value = target;
  onPick(asset);
}

function clearHero() {
  form.hero_media_id = null;
  formHero.value = null;
}

// --- « Notre sélection » (lot A): recommended models, saved with the sheet ---
interface PickForm {
  /** The saved line (null until the selection is saved): an AI hook is
   *  asked for a saved line only. */
  id: string | null;
  /** An AI hook waits for review. */
  ai_pending: boolean;
  product_id: string;
  product_name: string;
  supplier_sku: string | null;
  visible: boolean;
  /** Another brand's product: tagged with its brand. */
  other_brand: boolean;
  brand_name: string | null;
  label: string;
  pitch: string;
  /** label / pitch in the other offered languages. */
  texts: Record<string, { label: string; pitch: string }>;
}
const picks = ref<PickForm[]>([]);
const picksLoading = ref(false);
/** Loaded for this sheet: only then is the selection sent back. */
const picksLoadedFor = ref<string | null>(null);
/** Only the latest load fills the tab (a late answer for the sheet opened
 *  before must not land in this one). */
let picksCall = 0;

function pickTexts(translations: Record<string, unknown> | undefined) {
  return Object.fromEntries(
    otherLocales.value.map((lang) => {
      const entry = (translations ?? {})[lang] as Record<string, unknown> | undefined;
      return [
        lang,
        {
          label: typeof entry?.['label'] === 'string' ? entry['label'] : '',
          pitch: typeof entry?.['pitch'] === 'string' ? entry['pitch'] : '',
        },
      ];
    }),
  );
}

async function loadPicks(brand: AdminBrand | null) {
  const call = ++picksCall;
  picks.value = [];
  picksLoadedFor.value = null;
  if (!brand) {
    picksLoading.value = false;
    return;
  }
  picksLoading.value = true;
  try {
    const rows = await getBrandHighlights(brand.id);
    if (call !== picksCall) return;
    picks.value = rows.map((row) => ({
      id: row.id,
      ai_pending: hasPending(row.ai_pending),
      product_id: row.product_id,
      product_name: row.product_name,
      supplier_sku: row.supplier_sku ?? null,
      visible: row.visible,
      other_brand: row.other_brand ?? false,
      brand_name: row.brand_name ?? null,
      label: row.label ?? '',
      pitch: row.pitch ?? '',
      texts: pickTexts(row.translations as Record<string, unknown> | undefined),
    }));
    picksLoadedFor.value = brand.id;
  } catch (err) {
    if (call !== picksCall) return;
    dialogError.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    if (call === picksCall) picksLoading.value = false;
  }
}

function movePick(index: number, step: number) {
  const target = index + step;
  if (target < 0 || target >= picks.value.length) return;
  const list = [...picks.value];
  const [moved] = list.splice(index, 1);
  if (moved) list.splice(target, 0, moved);
  picks.value = list;
}

type PickChoice = { value: string; label: string; product: BrandHighlightCandidate };
const pickChoices = ref<PickChoice[]>([]);
/** Products on sale only, the brand's own first, another brand tagged
 *  (owner's decision on « Notre sélection »). */
function filterPicks(term: string, update: (fn: () => void) => void) {
  const query = term.trim();
  const brandId = editingId.value;
  if (query.length < 2 || !brandId) {
    update(() => (pickChoices.value = []));
    return;
  }
  void searchHighlightCandidates(brandId, query)
    .then((found) =>
      update(() => {
        pickChoices.value = found
          .filter((p) => !picks.value.some((pick) => pick.product_id === p.product_id))
          .map((p) => {
            const name = p.supplier_sku ? `${p.product_name} · ${p.supplier_sku}` : p.product_name;
            return {
              value: p.product_id,
              label: p.other_brand
                ? `${name} — ${t('brands.pick_other_brand', { name: p.brand_name ?? '?' })}`
                : name,
              product: p,
            };
          });
      }),
    )
    .catch(() => update(() => (pickChoices.value = [])));
}

function addPick(choice: PickChoice | null) {
  if (!choice) return;
  picks.value.push({
    id: null,
    ai_pending: false,
    product_id: choice.product.product_id,
    product_name: choice.product.product_name,
    supplier_sku: choice.product.supplier_sku ?? null,
    visible: true,
    other_brand: choice.product.other_brand ?? false,
    brand_name: choice.product.brand_name ?? null,
    label: '',
    pitch: '',
    texts: pickTexts(undefined),
  });
}

function pickBody(pick: PickForm) {
  return {
    product_id: pick.product_id,
    label: pick.label.trim() || null,
    pitch: pick.pitch.trim() || null,
    translations: Object.fromEntries(
      Object.entries(pick.texts)
        .map(([lang, texts]) => [
          lang,
          Object.fromEntries(
            Object.entries(texts)
              .map(([field, text]) => [field, text.trim()])
              .filter(([, text]) => text),
          ),
        ])
        .filter(([, texts]) => Object.keys(texts as object).length),
    ),
  };
}

function clearLogo() {
  form.media_id = null;
  formLogo.value = null;
}

async function submit() {
  saving.value = true;
  dialogError.value = null;
  try {
    const longHtml = form.long_description.replace(/<p>(<br\s*\/?>)?<\/p>/g, '').trim();
    const saved = await saveBrand(
      {
        name: form.name.trim(),
        slug: form.slug.trim() || null,
        description: form.description.trim() || null,
        long_description: longHtml ? form.long_description : null,
        media_id: form.media_id,
        hero_media_id: form.hero_media_id,
        quote_title: form.quote_title.trim() || null,
        quote_text: form.quote_text.trim() || null,
        aliases: form.aliases,
        is_validated: form.is_validated,
        is_active: form.is_active,
        translations: Object.fromEntries(
          otherLocales.value
            .map((lang) => {
              const texts: Record<string, string> = {};
              const description = (form.translations[lang] ?? '').trim();
              const long = (form.long_translations[lang] ?? '').trim();
              if (description) texts['description'] = description;
              if (long.replace(/<p>(<br\s*\/?>)?<\/p>/g, '').trim()) {
                texts['long_description'] = long;
              }
              const quote = form.quote_translations[lang];
              const quoteTitle = (quote?.quote_title ?? '').trim();
              const quoteText = (quote?.quote_text ?? '').trim();
              if (quoteTitle) texts['quote_title'] = quoteTitle;
              if (quoteText) texts['quote_text'] = quoteText;
              return [lang, texts] as const;
            })
            .filter(([, texts]) => Object.keys(texts).length),
        ),
      },
      editingId.value ?? undefined,
    );
    if (picksLoadedFor.value === saved.id) {
      await saveBrandHighlights(saved.id, picks.value.map(pickBody));
    }
    dialog.value = false;
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

async function validate(brand: AdminBrand) {
  error.value = null;
  try {
    await saveBrand({ ...bodyOf(brand), is_validated: true }, brand.id);
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  }
}

function openMerge(brand: AdminBrand) {
  merging.value = brand;
  mergeTarget.value = null;
  dialogError.value = null;
  mergeDialog.value = true;
}

async function submitMerge() {
  if (!merging.value || !mergeTarget.value) return;
  saving.value = true;
  dialogError.value = null;
  try {
    await mergeBrand(merging.value.id, mergeTarget.value);
    mergeDialog.value = false;
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

async function remove(brand: AdminBrand) {
  if (!(await confirmDelete(brand.name, t('brands.delete_warning')))) return;
  try {
    await deleteBrand(brand.id);
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.delete_failed');
  }
}

async function linkNow() {
  linking.value = true;
  error.value = null;
  info.value = null;
  try {
    const linked = await linkBrands();
    info.value = t('brands.linked', { n: linked }, linked);
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    linking.value = false;
  }
}

// --- AI writing (module « ai_writing », lot 2): drafts a human reviews ---
const $q = useQuasar();
const aiOn = computed(() => shop.moduleOn('ai_writing'));
const brandAi = useAiDraft('brand_sheet');
const hookAi = useAiDraft('brand_highlight');
const aiPanel = ref(false);
const aiInstructions = ref('');
/** Facts only a person knows (warranty, local after-sales…): the only
 *  source the AI may use for them. */
const aiFacts = ref('');
const aiForce = ref(false);
const reviewOpen = ref(false);
const reviewKind = ref<'brand' | 'hook'>('brand');
const reviewAi = computed(() => (reviewKind.value === 'brand' ? brandAi : hookAi));

function hasPending(flags: Record<string, boolean> | null | undefined): boolean {
  return Object.values(flags ?? {}).some(Boolean);
}

const AI_FIELD_LABELS: Record<string, string> = {
  description: 'brands.description',
  long_description: 'brands.long_description',
  quote_title: 'brands.quote_title',
  quote_text: 'brands.quote_text',
  label: 'brands.pick_label',
  pitch: 'brands.pick_pitch',
};

function aiFieldLabel(field: string): string {
  const key = AI_FIELD_LABELS[field];
  return key ? t(key) : field;
}

function resetAi() {
  brandAi.reset();
  hookAi.reset();
  aiPanel.value = false;
  aiInstructions.value = '';
  aiFacts.value = '';
  aiForce.value = false;
  reviewOpen.value = false;
}

watch(aiPanel, (open) => {
  if (open) void brandAi.loadEstimate();
});
watch(dialog, (open) => {
  if (!open) resetAi();
});

function openReview(kind: 'brand' | 'hook') {
  reviewKind.value = kind;
  reviewOpen.value = true;
}

async function generateBrand(instructions?: string) {
  const brandId = editingId.value;
  if (!brandId) return;
  const draft = await brandAi.generate(brandId, {
    instructions: instructions ?? aiInstructions.value,
    humanFacts: aiFacts.value,
    force: aiForce.value,
  });
  if (draft && editingId.value === brandId) {
    aiPanel.value = false;
    openReview('brand');
  } else if (brandAi.insufficient.value) {
    aiPanel.value = true;
    reviewOpen.value = false;
  }
}

/** The pick a hook draft is about. */
function hookPick(): PickForm | undefined {
  return picks.value.find((p) => p.id && p.id === hookAi.target.value);
}

async function generateHook(pick: PickForm, instructions?: string) {
  if (!pick.id) return;
  const draft = await hookAi.generate(pick.id, {
    instructions: instructions ?? '',
    humanFacts: aiFacts.value,
  });
  if (draft) {
    pick.ai_pending = true;
    openReview('hook');
  }
}

async function reviewHook(pick: PickForm) {
  if (!pick.id) return;
  const draft = await hookAi.loadOpen(pick.id);
  if (draft) openReview('hook');
  else pick.ai_pending = false;
}

async function onAiAccept(fields: AiFields, force: boolean) {
  if (reviewKind.value === 'brand') {
    const kept = await brandAi.accept(fields, force);
    if (!kept) return;
    // Written already: the form shows the accepted texts (a later « Enregistrer »
    // sends them back unchanged).
    for (const [field, value] of Object.entries(kept)) {
      if (typeof value !== 'string') continue;
      if (field === 'description') form.description = value;
      else if (field === 'long_description') form.long_description = value;
      else if (field === 'quote_title') form.quote_title = value;
      else if (field === 'quote_text') form.quote_text = value;
    }
  } else {
    const pick = hookPick();
    const kept = await hookAi.accept(fields, force);
    if (!kept) return;
    if (pick) {
      if (typeof kept['label'] === 'string') pick.label = kept['label'];
      if (typeof kept['pitch'] === 'string') pick.pitch = kept['pitch'];
      pick.ai_pending = false;
    }
  }
  reviewOpen.value = false;
  $q.notify({ type: 'positive', message: t('brands.ai_accepted') });
  void load();
}

async function onAiReject() {
  const pick = reviewKind.value === 'hook' ? hookPick() : undefined;
  if (!(await reviewAi.value.reject())) return;
  if (pick) pick.ai_pending = false;
  reviewOpen.value = false;
  $q.notify({ type: 'info', message: t('ai.rejected') });
  void load();
}

async function onAiRegenerate(instructions: string) {
  if (reviewKind.value === 'brand') {
    await generateBrand(instructions);
    return;
  }
  const pick = hookPick();
  if (pick) await generateHook(pick, instructions);
}

onMounted(load);
</script>

<style scoped lang="scss">
.brands__hero {
  width: 240px;
  height: 80px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid var(--n-line);
}

.brands__ai {
  border-bottom: 1px solid var(--n-line);
}

.brands__search {
  min-width: 260px;
}

.brands__logo {
  width: 40px;
  height: 40px;
  object-fit: contain;
  border-radius: 6px;
  background: var(--n-surface);
  border: 1px solid var(--n-line);
  padding: 2px;
}

.brands__logo--lg {
  width: 64px;
  height: 64px;
}
</style>
