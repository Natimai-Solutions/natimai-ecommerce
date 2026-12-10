<template>
  <CrudPage
    :title="$t('carriers.title')"
    :resource="resource"
    :rows="rows"
    :columns="columns"
    link-column="name"
    refresh
    :new-label="$t('carriers.new')"
    :empty-label="$t('carriers.none')"
    :dialog-title="resource.isNew.value ? $t('carriers.new_title') : $t('carriers.edit_title')"
  >
    <template #hint>
      <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
      <span v-html="$t('carriers.intro')"></span>
    </template>
    <template #actions>
      <q-toggle v-model="showRetired" :label="$t('carriers.show_retired')" />
    </template>

    <template #body-cell-code="props">
      <q-td :props="props" class="font-mono">{{ props.row.code }}</q-td>
    </template>
    <template #body-cell-template="props">
      <q-td :props="props">
        <span v-if="props.row.tracking_url_template" class="text-caption font-mono">{{
          props.row.tracking_url_template
        }}</span>
        <span v-else class="text-subtle">{{ $t('carriers.no_link') }}</span>
      </q-td>
    </template>
    <template #body-cell-active="props">
      <q-td :props="props">
        <StatusTag
          v-if="props.row.is_active"
          tone="ok"
          icon="ph:check-circle"
          :label="$t('common.active')"
        />
        <StatusTag v-else tone="neutral" icon="ph:minus-circle" :label="$t('carriers.retired')" />
      </q-td>
    </template>
    <template #row-actions="{ row }">
      <q-btn
        :aria-label="$t('carriers.retire')"
        v-if="row.is_active"
        flat
        round
        dense
        icon="ph:eye-slash"
        @click="retire(row)"
      >
        <q-tooltip>{{ $t('carriers.retire') }}</q-tooltip>
      </q-btn>
      <q-btn
        :aria-label="$t('carriers.reactivate')"
        v-else
        flat
        round
        dense
        icon="ph:eye"
        @click="restore(row)"
      >
        <q-tooltip>{{ $t('carriers.reactivate') }}</q-tooltip>
      </q-btn>
    </template>

    <template #form>
      <q-input
        v-model="form.name"
        :label="$t('carriers.name')"
        outlined
        dense
        autofocus
        :rules="[(v: string) => !!v.trim() || $t('carriers.name_rule')]"
      />
      <q-input
        v-model="form.code"
        :label="$t('carriers.code')"
        :hint="$t('carriers.code_hint')"
        outlined
        dense
        :rules="[(v: string) => !!v.trim() || $t('carriers.code_rule')]"
      />
      <q-input
        v-model="form.tracking_url_template"
        :label="$t('carriers.template')"
        :hint="$t('carriers.template_hint')"
        outlined
        dense
        clearable
      />
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, ref, watch } from 'vue';
import type { QTableColumn } from 'quasar';
import StatusTag from '@app/ui/StatusTag.vue';
import CrudPage from '@/components/CrudPage.vue';
import {
  createCarrier,
  listCarriers,
  retireCarrier,
  updateCarrier,
  type Carrier,
} from '@/api/shipping';
import { useResource } from '@/composables/useResource';

const { t } = useI18n();

interface CarrierForm {
  name: string;
  code: string;
  tracking_url_template: string | null;
}

const resource = useResource<Carrier, CarrierForm>({
  list: () => listCarriers(true),
  emptyForm: () => ({ name: '', code: '', tracking_url_template: '' }),
  toForm: (c) => ({
    name: c.name,
    code: c.code,
    tracking_url_template: c.tracking_url_template ?? '',
  }),
  save: (form, row) => {
    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      // q-input clearable sets null; the API stores blank as "no tracking page".
      tracking_url_template: (form.tracking_url_template ?? '').trim() || null,
    };
    return row ? updateCarrier(row.id, payload) : createCarrier(payload);
  },
  messages: { saved: 'carriers.saved' },
});
const { form, notice } = resource;

const showRetired = ref(false);

const rows = computed(() =>
  showRetired.value ? resource.rows.value : resource.rows.value.filter((c) => c.is_active),
);

const columns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('carriers.col_name'), field: 'name', align: 'left' },
  { name: 'code', label: t('carriers.col_code'), field: 'code', align: 'left' },
  {
    name: 'template',
    label: t('carriers.col_link'),
    field: 'tracking_url_template',
    align: 'left',
  },
  { name: 'active', label: t('carriers.col_state'), field: 'is_active', align: 'center' },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);

function retire(c: Carrier) {
  return resource.run(() => retireCarrier(c.id), {
    notice: t('carriers.removed_from_picker', { name: c.name }),
  });
}

function restore(c: Carrier) {
  return resource.run(() => updateCarrier(c.id, { is_active: true }), {
    notice: t('carriers.reactivated', { name: c.name }),
  });
}

watch(showRetired, () => {
  notice.value = null;
});
</script>
