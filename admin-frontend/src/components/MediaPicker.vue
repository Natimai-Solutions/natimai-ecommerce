<template>
  <q-dialog :model-value="modelValue" @update:model-value="emit('update:modelValue', $event)">
    <q-card class="app-dialog app-dialog--xl">
      <q-card-section class="app-dialog__head">
        <div class="row items-center no-wrap">
          <h2 class="app-dialog__title col">{{ $t('media.title') }}</h2>
          <q-btn flat round dense icon="ph:x" :aria-label="$t('media.close')" v-close-popup />
        </div>
      </q-card-section>

      <q-card-section>
        <MediaLibrary
          v-model:selected="selected"
          :kind="kind"
          :format="format"
          :active="modelValue"
          bounded
          @pick="confirm"
          @updated="emit('updated', $event)"
        />
      </q-card-section>

      <q-card-actions align="right" class="app-dialog__actions">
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
import { computed, ref } from 'vue';

import MediaLibrary from '@/components/MediaLibrary.vue';
import { formatForKind, type ImageFormatKey } from '@/utils/imageFormats';
import type { MediaAsset, MediaKind } from '@/api/media';

/**
 * Médiathèque partagée : accueil, produits, catégories, pages. Ouvre la
 * bibliothèque (filtrée par usage), en téléverse une nouvelle et renvoie celle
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

const selected = ref<MediaAsset | null>(null);

function confirm(asset: MediaAsset) {
  emit('select', asset);
  emit('update:modelValue', false);
}
</script>
