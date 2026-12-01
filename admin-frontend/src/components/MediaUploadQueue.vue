<template>
  <ul v-if="items.length" class="upload-queue" data-testid="media-upload-queue">
    <li
      v-for="item in items"
      :key="item.id"
      class="upload-queue__item"
      :class="`upload-queue__item--${item.status}`"
    >
      <q-icon :name="ICONS[item.status]" size="16px" class="upload-queue__icon" />
      <span class="upload-queue__name">{{ item.name }}</span>
      <span class="upload-queue__status">{{ statusText(item) }}</span>
      <q-linear-progress
        v-if="item.status === 'uploading' || item.status === 'waiting'"
        class="upload-queue__bar"
        :value="item.progress"
        :indeterminate="item.status === 'uploading' && item.progress >= 1"
        color="primary"
        rounded
        size="4px"
        :aria-label="item.name"
      />
      <span v-if="error(item)" class="upload-queue__error">{{ error(item) }}</span>
    </li>
  </ul>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';

import type { UploadItem, UploadStatus } from '@/utils/mediaUpload';

/** The lines of an upload queue (drop, paste, several files): name, progress, outcome. */
defineProps<{ items: UploadItem[]; error: (item: UploadItem) => string | null }>();

const { t } = useI18n();

const ICONS: Record<UploadStatus, string> = {
  waiting: 'ph:clock',
  uploading: 'ph:cloud-arrow-up',
  done: 'ph:check-circle',
  failed: 'ph:warning-circle',
  refused: 'ph:prohibit',
};

function statusText(item: UploadItem): string {
  if (item.status === 'uploading') {
    // Once sent, the server scans and re-encodes the image: say so.
    return item.progress >= 1
      ? t('media.status_processing')
      : t('media.status_uploading', { pct: Math.round(item.progress * 100) });
  }
  return t(`media.status_${item.status}`);
}
</script>

<style scoped lang="scss">
.upload-queue {
  list-style: none;
  margin: var(--n-space-sm) 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--n-space-xs);
}

.upload-queue__item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  column-gap: var(--n-space-sm);
  font-size: 13px;
  color: var(--n-ink-2);

  &--done .upload-queue__icon {
    color: var(--n-ok);
  }

  &--failed .upload-queue__icon,
  &--refused .upload-queue__icon {
    color: var(--n-danger);
  }
}

.upload-queue__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-queue__status {
  color: var(--n-ink-3);
  font-size: 12px;
}

.upload-queue__bar,
.upload-queue__error {
  grid-column: 2 / -1;
}

.upload-queue__error {
  color: var(--n-danger);
  font-size: 12px;
}
</style>
