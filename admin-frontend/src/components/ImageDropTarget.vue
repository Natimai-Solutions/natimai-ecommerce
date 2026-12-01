<template>
  <div
    class="image-drop"
    :class="{ 'image-drop--over': dragging, 'image-drop--busy': busy }"
    role="group"
    :aria-label="label || undefined"
    :aria-busy="busy"
    data-testid="image-drop"
    v-on="handlers"
  >
    <slot />
    <div v-if="dragging" class="image-drop__overlay" aria-hidden="true">
      <q-icon name="ph:upload-simple" size="24px" />
      <span>{{ multiple ? $t('media.drop_release_many') : $t('media.drop_release') }}</span>
    </div>
    <div v-if="!disabled" class="image-drop__hint">
      <span>{{ multiple ? $t('media.drop_target_many') : $t('media.drop_target') }}</span>
      <q-btn
        flat
        dense
        no-caps
        size="sm"
        color="primary"
        icon="ph:upload-simple"
        :label="$t('media.drop_from_computer')"
        :loading="busy"
        :disable="room <= 0"
        data-testid="image-drop-browse"
        @click="input?.click()"
      />
      <input
        ref="input"
        type="file"
        class="image-drop__input"
        :accept="MEDIA_ACCEPT"
        :multiple="multiple"
        tabindex="-1"
        aria-hidden="true"
        @change="onInput"
      />
    </div>
    <MediaUploadQueue :items="items" :error="itemError" />
    <span class="image-drop__live" aria-live="polite" role="status">{{ announcement }}</span>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';

import MediaUploadQueue from '@/components/MediaUploadQueue.vue';
import { useFileDrop, useMediaUpload, useWindowDropGuard } from '@/composables/useMediaUpload';
import type { MediaAsset, MediaKind } from '@/api/media';
import { MEDIA_ACCEPT } from '@/utils/mediaUpload';

/**
 * An image slot of a form that also takes a file dropped on it (01/12/2026):
 * the file is checked, uploaded to the media library and handed back through
 * `uploaded`, without opening the library. The slot's own buttons stay; the
 * « from the computer » button does the same from the keyboard, and the
 * progress is announced to screen readers.
 */
const props = withDefaults(
  defineProps<{
    kind: MediaKind;
    /** A gallery: several files at once. */
    multiple?: boolean;
    /** How many images can still be added (a gallery's free slots). */
    max?: number | null;
    disabled?: boolean;
    /** Accessible name of the slot (« Logo », « Cover »…). */
    label?: string;
  }>(),
  { multiple: false, max: null, disabled: false, label: '' },
);
const emit = defineEmits<{ uploaded: [assets: MediaAsset[]] }>();

const input = ref<HTMLInputElement | null>(null);
const room = computed(() => (props.multiple ? (props.max ?? Number.POSITIVE_INFINITY) : 1));
const { items, busy, announcement, upload, itemError } = useMediaUpload(() => props.kind);

async function send(files: File[]) {
  const assets = await upload(files, { room: room.value });
  if (assets.length) emit('uploaded', assets);
}

const { dragging, handlers } = useFileDrop(
  (files) => void send(files),
  () => !props.disabled && !busy.value,
);

useWindowDropGuard();

function onInput(event: Event) {
  const target = event.target as HTMLInputElement;
  const files = Array.from(target.files ?? []);
  target.value = '';
  if (files.length) void send(files);
}
</script>

<style scoped lang="scss">
.image-drop {
  position: relative;
  border-radius: var(--n-radius);
  outline: 2px dashed transparent;
  outline-offset: 4px;
  transition: outline-color 0.15s;

  &--over {
    outline-color: var(--n-accent);
  }
}

.image-drop__overlay {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--n-space-xs);
  border-radius: var(--n-radius);
  background: var(--n-accent-soft);
  color: var(--n-accent);
  font-weight: 600;
  text-align: center;
  pointer-events: none;
}

.image-drop__hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--n-space-xs);
  margin-top: var(--n-space-xs);
  font-size: 12px;
  color: var(--n-ink-3);
}

.image-drop__input,
.image-drop__live {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
