<template>
  <div class="media-library" v-on="dropHandlers">
    <div
      class="media-drop"
      :class="{ 'media-drop--over': dragging }"
      role="group"
      :aria-label="$t('media.drop_title')"
      :aria-busy="queueBusy"
      data-testid="media-drop"
    >
      <q-icon name="ph:upload-simple" size="28px" class="media-drop__icon" />
      <div class="media-drop__text">
        <strong>{{ dragging ? $t('media.drop_release_many') : $t('media.drop_title') }}</strong>
        <span>{{ $t('media.drop_hint') }}</span>
      </div>
      <q-btn
        outline
        no-caps
        color="primary"
        icon="ph:files"
        :label="$t('media.drop_choose')"
        :loading="queueBusy"
        data-testid="media-drop-browse"
        @click="multiInput?.click()"
      />
      <input
        ref="multiInput"
        type="file"
        class="media-drop__input"
        :accept="MEDIA_ACCEPT"
        multiple
        tabindex="-1"
        aria-hidden="true"
        @change="onMultiInput"
      />
    </div>
    <MediaUploadQueue :items="queueItems" :error="queueError" />
    <span class="media-drop__live" aria-live="polite" role="status">{{ announcement }}</span>

    <div class="row q-col-gutter-sm items-start q-mt-sm">
      <q-file
        v-model="file"
        class="col-12 col-md-5"
        :label="$t('media.new')"
        :accept="MEDIA_ACCEPT"
        outlined
        dense
        clearable
        data-testid="media-file"
      >
        <template #prepend><q-icon name="ph:image" /></template>
      </q-file>
      <q-input v-model="alt" class="col-12 col-md-4" :label="$t('media.alt')" outlined dense />
      <div class="col-12 col-md-3">
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:cloud-arrow-up"
          :label="$t('media.upload')"
          class="full-width"
          :disable="!file"
          :loading="uploading"
          data-testid="media-upload"
          @click="upload"
        />
      </div>
    </div>
    <p class="admin-hint q-mt-xs q-mb-none" data-testid="media-format-hint">
      <strong>{{ $t('media.recommended') }}</strong> {{ $t(imageFormatLabelKey(format)) }}
    </p>
    <p class="admin-hint q-mt-xs q-mb-none">{{ $t('media.upload_hint') }}</p>

    <AppNotice v-if="error" tone="error" dense class="q-mt-sm">{{ error }}</AppNotice>
    <AppNotice v-if="notice" :tone="notice.tone" dense class="q-mt-sm" data-testid="media-notice">{{
      notice.text
    }}</AppNotice>

    <!-- Search, filters and order -->
    <div class="media-toolbar q-mt-md">
      <q-input
        v-model="search"
        :placeholder="$t('media.search')"
        outlined
        dense
        clearable
        debounce="300"
        class="media-toolbar__search"
        data-testid="media-search"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-select
        v-model="sort"
        :options="sortOptions"
        :label="$t('media.sort')"
        outlined
        dense
        emit-value
        map-options
        class="media-toolbar__select"
        data-testid="media-sort"
      />
      <q-select
        v-model="period"
        :options="periodOptions"
        :label="$t('media.period')"
        outlined
        dense
        emit-value
        map-options
        class="media-toolbar__select"
        data-testid="media-period"
      />
      <q-toggle v-model="unused" :label="$t('media.unused')" dense data-testid="media-unused" />
    </div>
    <div class="row items-center q-mt-sm q-gutter-xs">
      <q-btn
        v-for="option in kindOptions"
        :key="option.value ?? 'all'"
        dense
        no-caps
        unelevated
        :outline="filter !== option.value"
        color="primary"
        :label="option.label"
        @click="filter = option.value"
      />
      <q-space />
      <span class="text-caption text-muted q-mr-sm" data-testid="media-count">
        {{ $t('media.count', { n: count, shown: assets.length }, count) }}
      </span>
      <q-btn
        v-if="isAdmin"
        dense
        flat
        no-caps
        :icon="selecting ? 'ph:x' : 'ph:check-square'"
        :label="selecting ? $t('media.select_done') : $t('media.select_many')"
        data-testid="media-select-mode"
        @click="toggleSelecting"
      />
    </div>
    <div v-if="selecting" class="media-bulk row items-center q-gutter-sm q-mt-xs">
      <span>{{ $t('media.selected_n', { n: checked.size }, checked.size) }}</span>
      <q-btn
        dense
        flat
        no-caps
        :label="$t('media.select_page')"
        :disable="!assets.length"
        @click="checkAll"
      />
      <q-btn
        dense
        unelevated
        no-caps
        color="negative"
        icon="ph:trash"
        :label="$t('media.delete_selected')"
        :disable="!checked.size"
        :loading="deleting"
        data-testid="media-delete-selected"
        @click="removeChecked"
      />
    </div>

    <div class="media-body q-mt-sm">
      <div class="media-body__grid" :class="{ 'media-body__grid--bounded': bounded }">
        <div v-if="loading" class="row justify-center q-pa-lg">
          <q-spinner size="2em" />
        </div>
        <div v-else-if="!assets.length" class="app-empty">
          <q-icon name="ph:images" size="28px" class="text-subtle" />
          <h3>{{ filtered ? $t('media.none_found') : $t('media.none') }}</h3>
          <p>{{ filtered ? $t('media.none_found_hint') : $t('media.none_hint') }}</p>
        </div>
        <template v-else>
          <div class="media-grid">
            <button
              v-for="asset in assets"
              :key="asset.id"
              type="button"
              class="media-tile"
              :class="{
                'media-tile--selected': !selecting && selected?.id === asset.id,
                'media-tile--checked': selecting && checked.has(asset.id),
              }"
              :aria-pressed="selecting ? checked.has(asset.id) : selected?.id === asset.id"
              :data-media-id="asset.id"
              @click="onTile(asset)"
              @dblclick="!selecting && emit('pick', asset)"
            >
              <img :src="thumbnail(asset)" :alt="asset.alt ?? ''" loading="lazy" />
              <q-icon
                v-if="selecting"
                :name="checked.has(asset.id) ? 'ph:check-square' : 'ph:square'"
                size="20px"
                class="media-tile__check"
              />
              <span class="media-tile__meta">{{
                asset.alt || asset.original_filename || '—'
              }}</span>
            </button>
          </div>
          <div v-if="assets.length < count" class="row justify-center q-mt-md">
            <q-btn
              outline
              no-caps
              color="primary"
              :label="$t('media.load_more', { n: count - assets.length })"
              :loading="loadingMore"
              data-testid="media-load-more"
              @click="loadMore"
            />
          </div>
        </template>
      </div>

      <!-- Detail of the selected image -->
      <aside
        v-if="selected && !selecting"
        class="media-detail"
        :class="{ 'media-detail--page': !bounded }"
        data-testid="media-detail"
      >
        <img :src="thumbnail(selected)" :alt="selected.alt ?? ''" class="media-detail__img" />
        <dl class="media-detail__facts">
          <dt>{{ $t('media.file') }}</dt>
          <dd class="ellipsis">{{ selected.original_filename || '—' }}</dd>
          <dt>{{ $t('media.dimensions') }}</dt>
          <dd>
            {{ selected.width }} × {{ selected.height }} px · {{ kilobytes(selected.size_bytes) }}
          </dd>
          <dt>{{ $t('media.kind') }}</dt>
          <dd>{{ MEDIA_KIND_LABELS[selected.kind as MediaKind] ?? selected.kind }}</dd>
        </dl>
        <div class="media-detail__uses">
          <div class="text-weight-medium q-mb-xs">{{ $t('media.used_by') }}</div>
          <q-spinner v-if="usesLoading" size="1em" />
          <div v-else-if="usesFailed" class="text-muted" data-testid="media-uses-unknown">
            {{ $t('media.uses_unknown') }}
          </div>
          <div v-else-if="!uses.length" class="text-muted" data-testid="media-unused-note">
            {{ $t('media.used_nowhere') }}
          </div>
          <ul v-else class="q-my-none q-pl-md" data-testid="media-uses">
            <li v-for="(use, i) in uses" :key="i">{{ useLabel(use) }}</li>
          </ul>
        </div>
        <template v-if="isAdmin">
          <q-input
            v-model="editAlt"
            :label="$t('media.alt_edit')"
            :hint="$t('media.alt_edit_hint')"
            outlined
            dense
            bottom-slots
            data-testid="media-edit-alt"
            @keyup.enter="saveAlt"
          >
            <template #append>
              <q-btn
                flat
                dense
                no-caps
                :label="$t('media.alt_save')"
                :disable="editAlt.trim() === (selected.alt ?? '')"
                :loading="savingAlt"
                data-testid="media-edit-save"
                @click="saveAlt"
              />
            </template>
          </q-input>
          <q-input
            v-model="editAltEn"
            :label="$t('media.alt_edit_en')"
            outlined
            dense
            data-testid="media-edit-alt-en"
            @keyup.enter="saveAltEn"
          >
            <template #append>
              <q-btn
                flat
                dense
                no-caps
                :label="$t('media.alt_save')"
                :disable="editAltEn.trim() === altEnOf(selected)"
                :loading="savingAlt"
                data-testid="media-edit-save-en"
                @click="saveAltEn"
              />
            </template>
          </q-input>
        </template>
        <AiImageAssist
          v-if="aiOffered"
          entity-type="media_asset"
          :entity-id="selected.id"
          testid="media-ai"
          class="q-mt-sm"
          @accepted="onAiAccepted"
        />
        <q-btn
          v-if="isAdmin"
          flat
          no-caps
          color="negative"
          icon="ph:trash"
          class="q-mt-sm"
          :label="$t('common.delete')"
          :disable="uses.length > 0 || usesLoading || usesFailed"
          :loading="deleting"
          data-testid="media-delete"
          @click="remove(selected)"
        >
          <q-tooltip v-if="uses.length > 0">{{ $t('media.delete_in_use') }}</q-tooltip>
        </q-btn>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, nextTick, onMounted, ref, watch } from 'vue';

import AppNotice from '@app/ui/AppNotice.vue';
import MediaUploadQueue from '@/components/MediaUploadQueue.vue';
import {
  readImageSize,
  useFileDrop,
  useMediaUpload,
  usePasteImages,
  useWindowDropGuard,
} from '@/composables/useMediaUpload';
import { checkImageFile, MEDIA_ACCEPT } from '@/utils/mediaUpload';
import { extractApiError } from '@/api/errors';
import { useConfirm } from '@/composables/useConfirm';
import { imageFormatLabelKey, type ImageFormatKey } from '@/utils/imageFormats';
import { useAccessStore } from '@/stores/access';
import AiImageAssist from '@/components/ai/AiImageAssist.vue';
import { provideAiForm } from '@/composables/useAiForm';
import {
  deleteManyMedia,
  deleteMedia,
  EDITORIAL_MEDIA_KINDS,
  getMedia,
  getMediaUses,
  listMedia,
  MEDIA_KIND_LABELS,
  updateMedia,
  uploadMedia,
  type MediaAsset,
  type MediaKind,
  type MediaSort,
  type MediaUse,
} from '@/api/media';

/**
 * The media library: upload, search, filter, page through, describe and
 * delete images. The picker shows it in a dialog (`pick` on a double click),
 * the « Médiathèque » screen on its own.
 */
const props = withDefaults(
  defineProps<{
    /** The kind new uploads get, and the first filter. */
    kind?: MediaKind | null;
    format: ImageFormatKey;
    /** Drop, paste and loading follow it (the picker's dialog is open). */
    active?: boolean;
    /** The grid scrolls in its own box (inside a dialog). */
    bounded?: boolean;
  }>(),
  { kind: null, active: true, bounded: false },
);
const emit = defineEmits<{
  pick: [asset: MediaAsset];
  /** The alt text of an image was changed in the library. */
  updated: [asset: MediaAsset];
}>();
const selected = defineModel<MediaAsset | null>('selected', { default: null });

const { t } = useI18n();
const { confirmDelete, ask } = useConfirm();
// The alt written here is the media's own, saved by the library: not the
// form of the page around.
provideAiForm(null);

const PAGE = 60;
const assets = ref<MediaAsset[]>([]);
const count = ref(0);
const loading = ref(false);
const loadingMore = ref(false);
const uploading = ref(false);
const deleting = ref(false);
const error = ref<string | null>(null);
/** The outcome of a bulk delete. */
const notice = ref<{ tone: 'success' | 'warning'; text: string } | null>(null);
const file = ref<File | null>(null);
const alt = ref('');

// -- filters -------------------------------------------------------------------
const filter = ref<MediaKind | null>(props.kind);
const search = ref<string | null>('');
const sort = ref<MediaSort>('newest');
/** Uploaded in the last days (0: any time). */
const period = ref(0);
const unused = ref(false);
const filtered = computed(() => !!(search.value ?? '').trim() || period.value > 0 || unused.value);

const sortOptions = computed(() => [
  { label: t('media.sort_newest'), value: 'newest' },
  { label: t('media.sort_oldest'), value: 'oldest' },
  { label: t('media.sort_largest'), value: 'largest' },
  { label: t('media.sort_name'), value: 'name' },
]);
const periodOptions = computed(() => [
  { label: t('media.period_all'), value: 0 },
  { label: t('media.period_days', { n: 7 }), value: 7 },
  { label: t('media.period_days', { n: 30 }), value: 30 },
  { label: t('media.period_days', { n: 365 }), value: 365 },
]);

// A team member of the blog (« Rédacteur », « Responsable éditorial ») reads
// and uploads the blog and page images only; relabelling and deleting stay
// with the administrator (the API refuses them anyway).
const access = useAccessStore();
const isAdmin = computed(() => !access.me || !!access.me.is_superuser);

const kindOptions = computed<{ label: string; value: MediaKind | null }[]>(() => [
  ...(Object.entries(MEDIA_KIND_LABELS) as [MediaKind, string][])
    .filter(([value]) => isAdmin.value || EDITORIAL_MEDIA_KINDS.includes(value))
    .map(([value, label]) => ({ value, label })),
  { label: t('media.all'), value: null },
]);

function thumbnail(asset: MediaAsset): string {
  return asset.variants?.[0]?.url ?? asset.url;
}

function kilobytes(bytes: number): string {
  return bytes >= 1024 * 1024
    ? t('media.size_mb', { n: (bytes / 1024 / 1024).toFixed(1) })
    : t('media.size_kb', { n: Math.max(1, Math.round(bytes / 1024)) });
}

function query(offset: number) {
  return {
    kind: filter.value,
    q: search.value ?? '',
    sort: sort.value,
    unused: unused.value,
    since:
      period.value === 0
        ? null
        : new Date(Date.now() - period.value * 24 * 3600 * 1000).toISOString(),
    limit: PAGE,
    offset,
  };
}

/** Requests answer in any order: only the latest one counts. */
let generation = 0;

async function load() {
  const mine = ++generation;
  loading.value = true;
  error.value = null;
  try {
    const page = await listMedia(query(0));
    if (mine !== generation) return;
    assets.value = page.data;
    count.value = page.count;
  } catch (err) {
    if (mine === generation) error.value = extractApiError(err) ?? t('media.load_failed');
  } finally {
    if (mine === generation) loading.value = false;
  }
}

async function loadMore() {
  const mine = generation;
  loadingMore.value = true;
  try {
    const page = await listMedia(query(assets.value.length));
    if (mine !== generation) return;
    const known = new Set(assets.value.map((a) => a.id));
    assets.value = [...assets.value, ...page.data.filter((a) => !known.has(a.id))];
    count.value = page.count;
  } catch (err) {
    error.value = extractApiError(err) ?? t('media.load_failed');
  } finally {
    loadingMore.value = false;
  }
}

watch([filter, search, sort, period, unused], () => {
  notice.value = null;
  if (props.active) void load();
});

// -- detail --------------------------------------------------------------------
const editAlt = ref('');
const editAltEn = ref('');
const savingAlt = ref(false);
const uses = ref<MediaUse[]>([]);
const usesLoading = ref(false);
/** The uses could not be read: neither « nowhere » nor a free delete. */
const usesFailed = ref(false);

function altEnOf(asset: MediaAsset | null): string {
  const en = (asset?.translations as Record<string, Record<string, unknown>> | null | undefined)
    ?.en;
  return typeof en?.alt === 'string' ? en.alt : '';
}

// The alt fields follow the selected image, also when the same image comes
// back changed (saved here, or by the image help).
watch(
  () => [selected.value?.id, selected.value?.alt, altEnOf(selected.value)],
  () => {
    editAlt.value = selected.value?.alt ?? '';
    editAltEn.value = altEnOf(selected.value);
  },
);

watch(
  () => selected.value?.id,
  async (id) => {
    uses.value = [];
    usesFailed.value = false;
    if (!id) {
      usesLoading.value = false;
      return;
    }
    usesLoading.value = true;
    try {
      const found = await getMediaUses(id);
      if (selected.value?.id === id) uses.value = found;
    } catch {
      if (selected.value?.id === id) usesFailed.value = true;
    } finally {
      // A later selection owns the spinner until its own answer.
      if (selected.value?.id === id) usesLoading.value = false;
    }
  },
);

function useLabel(use: MediaUse): string {
  if (use.kind === 'product') return t('media.use_products', { n: use.count }, use.count);
  if (!use.name) return t(`media.use_kind.${use.kind}`);
  return t('media.use_named', { kind: t(`media.use_kind.${use.kind}`), name: use.name ?? '' });
}

function onTile(asset: MediaAsset) {
  if (selecting.value) {
    const next = new Set(checked.value);
    if (next.has(asset.id)) next.delete(asset.id);
    else next.add(asset.id);
    checked.value = next;
    return;
  }
  selected.value = asset;
}

function replaceAsset(updated: MediaAsset) {
  assets.value = assets.value.map((a) => (a.id === updated.id ? updated : a));
  selected.value = updated;
  emit('updated', updated);
}

async function saveAlt() {
  const asset = selected.value;
  if (!asset || savingAlt.value) return;
  savingAlt.value = true;
  error.value = null;
  try {
    replaceAsset(await updateMedia(asset.id, { alt: editAlt.value.trim() || null }));
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    savingAlt.value = false;
  }
}

async function saveAltEn() {
  const asset = selected.value;
  if (!asset || savingAlt.value) return;
  savingAlt.value = true;
  error.value = null;
  try {
    const current = (asset.translations ?? {}) as Record<string, Record<string, string | null>>;
    replaceAsset(
      await updateMedia(asset.id, {
        translations: {
          ...current,
          en: { ...(current.en ?? {}), alt: editAltEn.value.trim() || null },
        },
      }),
    );
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    savingAlt.value = false;
  }
}

/** The image help: the administrator on any image, the editorial team on
 * the blog's and the pages' (the server checks it again). */
const aiOffered = computed(
  () =>
    !!selected.value &&
    (isAdmin.value || (EDITORIAL_MEDIA_KINDS as readonly string[]).includes(selected.value.kind)),
);

/** An alternative text accepted: the server saved it, reload that image
 * alone (the grid keeps its pages and its filters). */
async function onAiAccepted() {
  const id = selected.value?.id;
  if (!id) return;
  try {
    const fresh = await getMedia(id);
    if (selected.value?.id === id) replaceAsset(fresh);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  }
}

async function remove(asset: MediaAsset) {
  if (!(await confirmDelete(asset.alt || asset.original_filename || t('media.this_image')))) return;
  deleting.value = true;
  error.value = null;
  try {
    await deleteMedia(asset.id);
    selected.value = null;
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.delete_failed');
  } finally {
    deleting.value = false;
  }
}

// -- several at once -----------------------------------------------------------
const selecting = ref(false);
const checked = ref<Set<string>>(new Set());

function toggleSelecting() {
  selecting.value = !selecting.value;
  checked.value = new Set();
}

function checkAll() {
  checked.value = new Set(assets.value.map((a) => a.id));
}

async function removeChecked() {
  const ids = [...checked.value];
  if (!ids.length) return;
  const ok = await ask({
    title: t('media.delete_selected_q', { n: ids.length }, ids.length),
    message: t('media.delete_selected_warning'),
    okLabel: t('common.delete'),
  });
  if (!ok) return;
  deleting.value = true;
  error.value = null;
  notice.value = null;
  try {
    const result = await deleteManyMedia(ids);
    checked.value = new Set(result.in_use.map((r) => r.id));
    if (selected.value && result.deleted.includes(selected.value.id)) selected.value = null;
    notice.value = result.in_use.length
      ? {
          tone: 'warning',
          text: t(
            'media.bulk_kept',
            { deleted: result.deleted.length, kept: result.in_use.length },
            result.in_use.length,
          ),
        }
      : {
          tone: 'success',
          text: t('media.bulk_deleted', { n: result.deleted.length }, result.deleted.length),
        };
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.delete_failed');
  } finally {
    deleting.value = false;
  }
}

// -- upload --------------------------------------------------------------------
const uploadKind = computed<MediaKind>(() => props.kind ?? 'other');

/** Back to the newest images of the upload's kind, the new one selected. */
async function showUploaded(asset: MediaAsset) {
  search.value = '';
  period.value = 0;
  unused.value = false;
  sort.value = 'newest';
  filter.value = props.kind;
  await nextTick();
  await load();
  selected.value = assets.value.find((a) => a.id === asset.id) ?? asset;
}

async function upload() {
  if (!file.value) return;
  uploading.value = true;
  error.value = null;
  try {
    // Same checks as a drop (type, weight, pixel count); the server stays the judge.
    const problem = checkImageFile(file.value, undefined, await readImageSize(file.value));
    if (problem) {
      error.value = t(problem.key, problem.params);
      return;
    }
    const asset = await uploadMedia(file.value, uploadKind.value, alt.value.trim() || null);
    file.value = null;
    alt.value = '';
    await showUploaded(asset);
  } catch (err) {
    error.value = extractApiError(err) ?? t('media.upload_failed');
  } finally {
    uploading.value = false;
  }
}

// --- Drag and drop, several files, Ctrl+V (01/12/2026) ---
const {
  items: queueItems,
  busy: queueBusy,
  announcement,
  altSent,
  upload: uploadQueue,
  reset: resetQueue,
  itemError: queueError,
} = useMediaUpload(() => uploadKind.value);
const multiInput = ref<HTMLInputElement | null>(null);

/** Uploads the dropped / pasted / chosen files, then selects the last one. */
async function uploadMany(files: File[]) {
  error.value = null;
  // The alt text typed above goes with a single image (several share none).
  const typedAlt = alt.value.trim() || null;
  const uploaded = await uploadQueue(files, { alt: typedAlt });
  const last = uploaded[uploaded.length - 1];
  if (!last) return;
  if (altSent.value) alt.value = '';
  await showUploaded(last);
  await nextTick();
  if (typeof document !== 'undefined') {
    document
      .querySelector(`[data-media-id="${last.id}"]`)
      ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

const { dragging, handlers: dropHandlers } = useFileDrop(
  (files) => void uploadMany(files),
  () => props.active && !queueBusy.value,
);
const paste = usePasteImages(
  (files) => void uploadMany(files),
  () => props.active && !queueBusy.value,
);
useWindowDropGuard(() => props.active);

function onMultiInput(event: Event) {
  const target = event.target as HTMLInputElement;
  const files = Array.from(target.files ?? []);
  target.value = '';
  if (files.length) void uploadMany(files);
}

/** Opened (again): fresh queue, first filter, first page. */
function open() {
  paste.start();
  resetQueue();
  selected.value = null;
  selecting.value = false;
  checked.value = new Set();
  filter.value = props.kind;
  void load();
}

watch(
  () => props.active,
  (active) => (active ? open() : paste.stop()),
);
onMounted(() => {
  if (props.active) open();
});
</script>

<style scoped lang="scss">
.media-drop {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--n-space-sm) var(--n-space-md);
  padding: var(--n-space-md);
  border: 2px dashed var(--n-line-2);
  border-radius: var(--n-radius);
  background: var(--n-tile);
  transition:
    border-color 0.15s,
    background-color 0.15s;

  &--over {
    border-color: var(--n-accent);
    background: var(--n-accent-soft);
  }
}

.media-drop__icon {
  color: var(--n-ink-3);

  .media-drop--over & {
    color: var(--n-accent);
  }
}

.media-drop__text {
  flex: 1 1 220px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
  color: var(--n-ink-2);

  strong {
    color: var(--n-ink);
  }
}

.media-drop__input,
.media-drop__live {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

.media-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--n-space-sm);
}

.media-toolbar__search {
  flex: 1 1 240px;
}

.media-toolbar__select {
  flex: 0 0 170px;
}

.media-body {
  display: flex;
  gap: var(--n-space-md);
  align-items: flex-start;
}

.media-body__grid {
  flex: 1 1 auto;
  min-width: 0;

  &--bounded {
    max-height: 55vh;
    overflow-y: auto;
  }
}

.media-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(112px, 1fr));
  gap: 8px;
}

.media-tile {
  position: relative;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  border: 2px solid transparent;
  border-radius: var(--n-radius);
  background: none;
  text-align: left;
  cursor: pointer;

  img {
    width: 100%;
    aspect-ratio: 1;
    object-fit: cover;
    border-radius: 6px;
    background: var(--n-tile);
  }

  &--selected,
  &--checked {
    border-color: var(--n-accent);
  }
}

.media-tile__check {
  position: absolute;
  top: 4px;
  left: 4px;
  color: var(--n-accent);
  background: var(--n-paper);
  border-radius: 4px;
}

.media-tile__meta {
  padding: 0 4px 2px;
  font-size: 11px;
  color: var(--n-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.media-detail {
  flex: 0 0 280px;
  display: flex;
  flex-direction: column;
  gap: var(--n-space-sm);
  padding: var(--n-space-sm);
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  position: sticky;
  top: 0;

  // On its own screen: below the admin's top bar.
  &--page {
    top: 72px;
  }
}

.media-detail__img {
  width: 100%;
  max-height: 200px;
  object-fit: contain;
  background: var(--n-tile);
  border-radius: 6px;
}

.media-detail__facts {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 2px var(--n-space-sm);
  margin: 0;
  font-size: 12px;

  dt {
    color: var(--n-ink-3);
  }

  dd {
    margin: 0;
    min-width: 0;
  }
}

.media-detail__uses {
  font-size: 13px;
}

@media (max-width: 1023px) {
  .media-body {
    flex-direction: column;
  }

  .media-detail {
    flex-basis: auto;
    width: 100%;
    position: static;
  }
}
</style>
