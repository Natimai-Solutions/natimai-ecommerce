<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('media.title')" :hint="$t('media.page_hint')" />
    <MediaLibrary v-model:selected="selected" format="other" />
  </q-page>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import PageHeader from '@/components/PageHeader.vue';
import MediaLibrary from '@/components/MediaLibrary.vue';
import type { MediaAsset } from '@/api/media';

/** The media library on its own: find, describe and clean up the images. */
const selected = ref<MediaAsset | null>(null);
</script>
