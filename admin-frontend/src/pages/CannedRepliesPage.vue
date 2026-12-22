<template>
  <CrudPage
    :title="$t('canned.title')"
    :hint="$t('canned.hint')"
    :resource="resource"
    testid="canned"
    :new-label="$t('canned.new')"
    :dialog-title="resource.isNew.value ? $t('canned.new') : $t('canned.edit_title')"
    dialog-class="app-dialog--wide"
  >
    <template #list="{ rows }">
      <div v-if="resource.loading.value && !rows.length" class="q-pa-md">
        <q-skeleton v-for="n in 3" :key="n" type="text" class="q-mb-sm" />
      </div>
      <div v-else-if="!rows.length" class="app-empty">
        <q-icon name="ph:chat-text" size="28px" class="text-subtle" />
        <h3>{{ $t('canned.empty') }}</h3>
      </div>
      <q-list v-else bordered separator class="rounded-borders">
        <q-item v-for="reply in rows" :key="reply.id" data-testid="canned-row">
          <q-item-section>
            <q-item-label class="text-weight-medium">
              <RowLink wrap @open="openEdit(reply)">{{ reply.title }}</RowLink>
            </q-item-label>
            <q-item-label caption lines="2">{{ reply.body }}</q-item-label>
            <q-item-label caption>
              {{
                reply.channel ? $t(`messaging.channel.${reply.channel}`) : $t('canned.all_channels')
              }}
              <template v-if="Object.keys(reply.translations ?? {}).length">
                ·
                {{
                  Object.keys(reply.translations ?? {})
                    .join(', ')
                    .toUpperCase()
                }}
              </template>
            </q-item-label>
          </q-item-section>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                flat
                round
                dense
                icon="ph:pencil-simple"
                :aria-label="$t('common.edit')"
                @click="openEdit(reply)"
              />
              <q-btn
                flat
                round
                dense
                icon="ph:trash"
                color="negative"
                :aria-label="$t('common.delete')"
                @click="remove(reply)"
              />
            </div>
          </q-item-section>
        </q-item>
      </q-list>
    </template>

    <template #form>
      <q-select
        v-model="form.channel"
        :options="channelOptions"
        emit-value
        map-options
        clearable
        outlined
        dense
        :label="$t('canned.channel')"
        :hint="$t('canned.channel_hint')"
      />
      <q-input
        v-model="form.title"
        outlined
        dense
        maxlength="120"
        :label="$t('canned.field_title')"
        :rules="[(v: string) => !!v.trim() || $t('canned.required')]"
        data-testid="canned-title"
      />
      <q-input
        v-model="form.body"
        type="textarea"
        autogrow
        outlined
        maxlength="4000"
        :label="$t('canned.body')"
        :hint="$t('canned.variables')"
        :rules="[(v: string) => !!v.trim() || $t('canned.required')]"
        data-testid="canned-body"
      />
      <template v-for="lang in otherLocales" :key="lang">
        <h3 class="admin-subtitle q-mt-md">{{ lang.toUpperCase() }}</h3>
        <q-input
          v-model="form.translations[lang]!.title"
          outlined
          dense
          maxlength="120"
          :label="$t('canned.field_title')"
        />
        <q-input
          v-model="form.translations[lang]!.body"
          type="textarea"
          autogrow
          outlined
          maxlength="4000"
          :label="$t('canned.body')"
        />
      </template>
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import CrudPage from '@/components/CrudPage.vue';
import RowLink from '@/components/table/RowLink.vue';
import {
  CHANNEL_TOPICS,
  deleteCannedReply,
  listCannedReplies,
  saveCannedReply,
  type CannedReply,
} from '@/api/messaging';
import { useResource } from '@/composables/useResource';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const shop = useShopConfigStore();

/** The languages offered besides the shop's own (the source text). */
const otherLocales = computed(() => (shop.config?.available_locales ?? ['fr', 'en']).slice(1));
const channelOptions = computed(() =>
  Object.keys(CHANNEL_TOPICS).map((key) => ({ label: t(`messaging.channel.${key}`), value: key })),
);

interface CannedForm {
  channel: string | null;
  title: string;
  body: string;
  translations: Record<string, { title: string; body: string }>;
}

/** The reply's texts, with an entry for every other language (empty when none). */
function cannedForm(reply: CannedReply | null): CannedForm {
  const translations: CannedForm['translations'] = {};
  for (const lang of otherLocales.value) {
    const texts = (reply?.translations ?? {})[lang] ?? {};
    translations[lang] = { title: texts['title'] ?? '', body: texts['body'] ?? '' };
  }
  return {
    channel: reply?.channel ?? null,
    title: reply?.title ?? '',
    body: reply?.body ?? '',
    translations,
  };
}

const resource = useResource<CannedReply, CannedForm>({
  list: listCannedReplies,
  emptyForm: () => cannedForm(null),
  toForm: cannedForm,
  save: (form, row) =>
    saveCannedReply(
      {
        channel: form.channel,
        title: form.title.trim(),
        body: form.body,
        translations: form.translations,
      },
      row?.id,
    ),
  remove: (reply) => deleteCannedReply(reply.id),
  label: (reply) => reply.title,
});
const { form, openEdit, remove } = resource;
</script>
