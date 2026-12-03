<template>
  <q-dialog :model-value="modelValue" @update:model-value="emit('update:modelValue', $event)">
    <q-card class="app-dialog app-dialog--xl" v-on="dropHandlers">
      <q-card-section class="app-dialog__head">
        <div class="row items-center no-wrap">
          <h2 class="app-dialog__title col">{{ $t('media.title') }}</h2>
          <q-btn flat round dense icon="ph:x" :aria-label="$t('media.close')" v-close-popup />
        </div>
      </q-card-section>

      <q-card-section>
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
            accept="image/jpeg,image/png,image/webp"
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
        <p class="admin-hint q-mt-xs q-mb-none">
          {{ $t('media.upload_hint') }}
        </p>

        <AppNotice v-if="error" tone="error" dense class="q-mt-sm">{{ error }}</AppNotice>

        <div class="row items-center q-mt-md q-gutter-xs">
          <q-btn
            v-for="option in kindOptions"
            :key="option.value ?? 'all'"
            dense
            no-caps
            unelevated
            :outline="filter !== option.value"
            color="primary"
            :label="option.label"
            @click="setFilter(option.value)"
          />
        </div>
      </q-card-section>

      <q-card-section class="media-picker__grid-wrap">
        <div v-if="loading" class="row justify-center q-pa-lg">
          <q-spinner size="2em" />
        </div>
        <div v-else-if="!assets.length" class="app-empty">
          <q-icon name="ph:images" size="28px" class="text-subtle" />
          <h3>{{ $t('media.none') }}</h3>
          <p>{{ $t('media.none_hint') }}</p>
        </div>
        <div v-else class="media-picker__grid">
          <button
            v-for="asset in assets"
            :key="asset.id"
            type="button"
            class="media-tile"
            :class="{ 'media-tile--selected': selected?.id === asset.id }"
            :aria-pressed="selected?.id === asset.id"
            :data-media-id="asset.id"
            @click="selected = asset"
            @dblclick="confirm(asset)"
          >
            <img :src="thumbnail(asset)" :alt="asset.alt ?? ''" loading="lazy" />
            <span class="media-tile__meta">
              {{ asset.width }} × {{ asset.height }}
              <template v-if="asset.alt"> · {{ asset.alt }}</template>
            </span>
          </button>
        </div>
      </q-card-section>

      <q-card-section
        v-if="selected && isAdmin"
        class="media-picker__edit"
        data-testid="media-edit"
      >
        <q-input
          v-model="editAlt"
          :label="$t('media.alt_edit')"
          :hint="$t('media.alt_edit_hint')"
          outlined
          dense
          bottom-slots
          class="col"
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
          class="col"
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
      </q-card-section>
      <q-card-section v-if="selected && aiOffered" class="q-pt-none">
        <AiImageAssist
          entity-type="media_asset"
          :entity-id="selected.id"
          testid="media-ai"
          @accepted="onAiAccepted"
        />
      </q-card-section>

      <q-card-actions align="right" class="app-dialog__actions">
        <q-btn
          v-if="selected && isAdmin"
          flat
          no-caps
          color="negative"
          icon="ph:trash"
          :label="$t('common.delete')"
          :loading="deleting"
          @click="remove(selected)"
        />
        <q-space />
        <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
        <q-btn
          color="primary"
          unelevated
          no-caps
          :label="$t('media.use')"
          :disable="!selected"
          data-testid="media-confirm"
          @click="selected && confirm(selected)"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, nextTick, ref, watch } from 'vue';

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
import { formatForKind, imageFormatLabelKey, type ImageFormatKey } from '@/utils/imageFormats';
import { useAccessStore } from '@/stores/access';
import AiImageAssist from '@/components/ai/AiImageAssist.vue';
import { provideAiForm } from '@/composables/useAiForm';
import {
  deleteMedia,
  EDITORIAL_MEDIA_KINDS,
  listMedia,
  MEDIA_KIND_LABELS,
  updateMedia,
  uploadMedia,
  type MediaAsset,
  type MediaKind,
} from '@/api/media';

const { t } = useI18n();
const { confirmDelete } = useConfirm();
// The alt written here is the media's own, saved by the library: not the
// form of the page around.
provideAiForm(null);

/**
 * Médiathèque partagée : accueil, produits, catégories, pages. Ouvre la liste
 * des images (filtrée par usage), en téléverse une nouvelle et renvoie celle
 * choisie via `select`.
 */
const props = withDefaults(
  defineProps<{ modelValue: boolean; kind?: MediaKind; format?: ImageFormatKey | null }>(),
  { kind: 'other', format: null },
);
/** The recommended format: the caller's (a hero vs a banner), else the kind's. */
const format = computed<ImageFormatKey>(() => props.format ?? formatForKind(props.kind));
const emit = defineEmits<{
  'update:modelValue': [value: boolean];
  select: [asset: MediaAsset];
  /** The alt text (or kind) of an image was changed in the library. */
  updated: [asset: MediaAsset];
}>();

const assets = ref<MediaAsset[]>([]);
const loading = ref(false);
const uploading = ref(false);
const deleting = ref(false);
const error = ref<string | null>(null);
const file = ref<File | null>(null);
const alt = ref('');
const selected = ref<MediaAsset | null>(null);
// The selected image's alt text, editable after the upload (03/10/2026).
const editAlt = ref('');
const savingAlt = ref(false);
// Its English alt text (lot 6, step 3), stored in `translations.en.alt`.
const editAltEn = ref('');
watch(selected, (asset) => {
  editAlt.value = asset?.alt ?? '';
  editAltEn.value = altEnOf(asset);
});

function altEnOf(asset: MediaAsset | null): string {
  const en = (asset?.translations as Record<string, Record<string, unknown>> | null | undefined)
    ?.en;
  return typeof en?.alt === 'string' ? en.alt : '';
}
const filter = ref<MediaKind | null>(props.kind);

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

async function load() {
  loading.value = true;
  error.value = null;
  try {
    assets.value = await listMedia(filter.value);
  } catch (err) {
    error.value = extractApiError(err) ?? t('media.load_failed');
  } finally {
    loading.value = false;
  }
}

function setFilter(value: MediaKind | null) {
  filter.value = value;
  void load();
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
    const asset = await uploadMedia(file.value, props.kind, alt.value.trim() || null);
    file.value = null;
    alt.value = '';
    filter.value = props.kind;
    await load();
    selected.value = assets.value.find((a) => a.id === asset.id) ?? asset;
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
} = useMediaUpload(() => props.kind);
const multiInput = ref<HTMLInputElement | null>(null);

/** Uploads the dropped / pasted / chosen files, then selects the last one. */
async function uploadMany(files: File[]) {
  error.value = null;
  // The alt text typed above goes with a single image (several share none).
  const typedAlt = alt.value.trim() || null;
  const uploaded = await uploadQueue(files, { alt: typedAlt });
  const last = uploaded[uploaded.length - 1];
  if (!last) return;
  // Cleared only once it went with an image: never when several files were
  // accepted (it was not sent), even if all but one failed.
  if (altSent.value) alt.value = '';
  filter.value = props.kind;
  await load();
  selected.value = assets.value.find((a) => a.id === last.id) ?? last;
  await nextTick();
  if (typeof document !== 'undefined') {
    document
      .querySelector(`[data-media-id="${last.id}"]`)
      ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

const { dragging, handlers: dropHandlers } = useFileDrop(
  (files) => void uploadMany(files),
  () => props.modelValue && !queueBusy.value,
);
const paste = usePasteImages(
  (files) => void uploadMany(files),
  () => props.modelValue && !queueBusy.value,
);

useWindowDropGuard(() => props.modelValue);

function onMultiInput(event: Event) {
  const target = event.target as HTMLInputElement;
  const files = Array.from(target.files ?? []);
  target.value = '';
  if (files.length) void uploadMany(files);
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

async function saveAlt() {
  const asset = selected.value;
  if (!asset || savingAlt.value) return;
  savingAlt.value = true;
  error.value = null;
  try {
    const updated = await updateMedia(asset.id, { alt: editAlt.value.trim() || null });
    assets.value = assets.value.map((a) => (a.id === updated.id ? updated : a));
    selected.value = updated;
    emit('updated', updated);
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
    const updated = await updateMedia(asset.id, {
      translations: {
        ...current,
        en: { ...(current.en ?? {}), alt: editAltEn.value.trim() || null },
      },
    });
    assets.value = assets.value.map((a) => (a.id === updated.id ? updated : a));
    selected.value = updated;
    emit('updated', updated);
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

/** An alternative text accepted: the server saved it, reload the image. */
async function onAiAccepted() {
  const id = selected.value?.id;
  await load();
  const fresh = assets.value.find((a) => a.id === id);
  if (fresh) {
    selected.value = fresh;
    emit('updated', fresh);
  }
}

function confirm(asset: MediaAsset) {
  emit('select', asset);
  emit('update:modelValue', false);
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) {
      paste.stop();
      return;
    }
    paste.start();
    resetQueue();
    selected.value = null;
    filter.value = props.kind;
    void load();
  },
);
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

.media-picker__grid-wrap {
  max-height: 55vh;
  overflow-y: auto;
}

.media-picker__edit {
  padding-top: 0;
}

.media-picker__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 12px;
}

.media-tile {
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  border: 2px solid transparent;
  border-radius: var(--n-radius);
  background: none;
  text-align: left;
  cursor: pointer;

  img {
    width: 100%;
    aspect-ratio: 4 / 3;
    object-fit: cover;
    border-radius: 6px;
    background: var(--n-tile);
  }

  &--selected {
    border-color: var(--n-accent);
  }
}

.media-tile__meta {
  padding: 0 4px 4px;
  font-size: 12px;
  color: var(--n-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
