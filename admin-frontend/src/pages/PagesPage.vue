<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('pages.title')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="loading"
          @click="load"
        />
        <q-btn-dropdown
          outline
          no-caps
          color="primary"
          icon="ph:file-text"
          :label="$t('pages.from_template')"
          :loading="templateLoading"
          data-testid="pages-from-template"
        >
          <q-list>
            <q-item
              v-for="tpl in templates"
              :key="tpl.slug"
              clickable
              v-close-popup
              @click="openFromTemplate(tpl)"
            >
              <q-item-section>
                <q-item-label>{{ tpl.title }}</q-item-label>
                <q-item-label caption>
                  <span class="font-mono">{{ tpl.slug }}</span>
                  <template v-if="tpl.page_exists"> · {{ $t('pages.template_exists') }}</template>
                </q-item-label>
              </q-item-section>
            </q-item>
            <q-item v-if="templates.length === 0">
              <q-item-section class="text-subtle">{{ $t('pages.no_template') }}</q-item-section>
            </q-item>
          </q-list>
        </q-btn-dropdown>
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('pages.new')"
          @click="openCreate"
        />
      </template>
    </PageHeader>

    <p class="admin-hint">
      {{ $t('pages.intro') }}
    </p>

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <q-table
      :rows="pages"
      :columns="columns"
      row-key="slug"
      :loading="loading"
      flat
      bordered
      :rows-per-page-options="[0]"
      hide-pagination
    >
      <template #body-cell-slug="props">
        <q-td :props="props" class="font-mono">{{ props.row.slug }}</q-td>
      </template>
      <template #body-cell-title="props">
        <q-td :props="props">
          <RowLink :title="props.row.title" @open="openEdit(props.row)">{{
            props.row.title
          }}</RowLink>
        </q-td>
      </template>
      <template #body-cell-published="props">
        <q-td :props="props">
          <StatusTag
            :tone="props.row.is_published ? 'ok' : 'neutral'"
            :icon="props.row.is_published ? 'ph:check-circle' : 'ph:pencil-simple-line'"
            :label="props.row.is_published ? $t('pages.st_published') : $t('pages.st_draft')"
          />
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" align="right">
          <q-btn
            :aria-label="$t('common.edit')"
            flat
            round
            dense
            icon="ph:pencil-simple"
            @click="openEdit(props.row)"
          >
            <q-tooltip>{{ $t('common.edit') }}</q-tooltip>
          </q-btn>
          <q-btn
            :aria-label="$t('pages.delete')"
            flat
            round
            dense
            icon="ph:trash"
            color="negative"
            @click="remove(props.row)"
          >
            <q-tooltip>{{ $t('pages.delete') }}</q-tooltip>
          </q-btn>
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">{{ $t('pages.none') }}</div>
      </template>
    </q-table>

    <q-dialog
      :model-value="dialog"
      :persistent="guard.persistent.value"
      maximized
      @update:model-value="guard.onToggle"
    >
      <q-card>
        <q-card-section class="app-dialog__head row items-center no-wrap q-gutter-x-sm">
          <h2 class="app-dialog__title col">
            {{ editing ? $t('pages.edit_title', { slug: form.slug }) : $t('pages.new_title') }}
          </h2>
          <AiTextAssist
            entity-type="content_page"
            :entity-id="pageId"
            :field-label="pageFieldLabel"
            :no-fill="isLegal"
            fill-refused-key="ai.assist.legal_fill_refused"
            :advice-kinds="['proofread', 'missing_info']"
            :advice-texts="pageTexts"
            :advice-fields="PAGE_AI_FIELDS"
            :suggest="suggestPage"
            :translate="!isLegal"
            testid="page-ai"
            @accepted="onPageAccepted"
            @apply="onPageApply"
          />
          <AiImageAssist
            entity-type="content_page"
            :entity-id="pageId"
            :only="['image_plan', 'image_check']"
            testid="page-image-ai"
          />
          <q-btn
            :aria-label="$t('common.close')"
            flat
            round
            dense
            icon="ph:x"
            @click="guard.requestClose()"
          >
            <q-tooltip>{{ $t('common.close') }}</q-tooltip>
          </q-btn>
        </q-card-section>
        <q-form @submit.prevent="submit">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <AppNotice v-if="fromTemplate" tone="info" dense data-testid="pages-template-notice">
              {{
                editing
                  ? $t('pages.template_replaces', { slug: form.slug })
                  : $t('pages.template_hint')
              }}
            </AppNotice>
            <ContentLanguageTabs
              v-model="content.lang.value"
              :source="content.source.value"
              :locales="content.locales.value"
              :status-of="content.statusOf"
              :reviewed="content.reviewed.value"
              @review="content.markReviewed"
            />
            <div class="row q-col-gutter-sm">
              <q-input
                v-model="form.slug"
                class="col-12 col-sm-4"
                :label="$t('pages.slug')"
                :hint="$t('pages.slug_hint')"
                outlined
                dense
                :readonly="editing || fromTemplate"
                :rules="[
                  (v: string) => /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(v) || $t('pages.slug_rule'),
                ]"
              />
              <AiField
                v-model="texts.title"
                :ai="
                  isLegal
                    ? null
                    : {
                        entityType: 'content_page',
                        entityId: pageId,
                        field: 'title',
                        lang: content.lang.value,
                      }
                "
                :field-label="pageFieldLabel"
                class="col-12 col-sm-6"
                :label="$t('pages.page_title')"
                outlined
                dense
                :rules="
                  content.isSource.value
                    ? [(v: string) => !!v.trim() || $t('pages.title_rule')]
                    : []
                "
              />
              <q-toggle
                v-model="form.is_published"
                class="col-12 col-sm-2"
                :label="$t('pages.published')"
              />
            </div>
            <RichTextEditor
              v-model="texts.body_html"
              min-height="50vh"
              :ai="
                isLegal
                  ? null
                  : {
                      entityType: 'content_page',
                      entityId: pageId,
                      field: 'body_html',
                      lang: content.lang.value,
                    }
              "
              :ai-field-label="pageFieldLabel"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" @click="guard.requestClose()" />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('common.save')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, onMounted, reactive, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { formatDateTime } from '@app/utils';
import PageHeader from '@/components/PageHeader.vue';
import RowLink from '@/components/table/RowLink.vue';
import RichTextEditor from '@/components/RichTextEditor.vue';
import AiImageAssist from '@/components/ai/AiImageAssist.vue';
import AiField from '@/components/ai/AiField.vue';
import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import { replaceOnce } from '@/utils/aiAssist';
import ContentLanguageTabs from '@/components/ContentLanguageTabs.vue';
import {
  cloneTranslations,
  useContentTranslations,
  type Translations,
} from '@/composables/useContentTranslations';
import {
  deletePage,
  getPageTemplate,
  listPages,
  listPageTemplates,
  savePage,
  type ContentPage,
  type ContentPageTemplateSummary,
} from '@/api/pages';
import { extractApiError } from '@/api/errors';
import { provideAiForm } from '@/composables/useAiForm';
import { useDialogGuard, useFormSnapshot } from '@/composables/useUnsavedGuard';
import { useConfirm } from '@/composables/useConfirm';

const { t } = useI18n();
const { confirmDelete } = useConfirm();

const pages = ref<ContentPage[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);

const columns = computed<QTableColumn[]>(() => [
  { name: 'slug', label: t('pages.col_slug'), field: 'slug', align: 'left' },
  { name: 'title', label: t('pages.col_title'), field: 'title', align: 'left' },
  { name: 'published', label: t('pages.col_state'), field: 'is_published', align: 'left' },
  {
    name: 'modified',
    label: t('pages.col_modified'),
    field: 'modify_at',
    align: 'left',
    format: (v: string | null) => formatDateTime(v),
  },
  { name: 'actions', label: '', field: 'slug', align: 'right' },
]);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    [pages.value, templates.value] = await Promise.all([listPages(), listPageTemplates()]);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

// --- Built-in legal templates (R9 / T1) ---
const templates = ref<ContentPageTemplateSummary[]>([]);
const templateLoading = ref(false);
/** The dialog was opened from a template (slug fixed, text pre-filled). */
const fromTemplate = ref(false);

async function openFromTemplate(tpl: ContentPageTemplateSummary) {
  templateLoading.value = true;
  error.value = null;
  try {
    const rendered = await getPageTemplate(tpl.slug);
    const existing = pages.value.find((p) => p.slug === tpl.slug);
    snapshot.take(); // before the fill: the template text is unsaved work
    editing.value = existing !== undefined;
    Object.assign(form, {
      slug: tpl.slug,
      title: existing?.title ?? rendered.title,
      body_html: rendered.body_html,
      is_published: existing?.is_published ?? false,
      translations: cloneTranslations(existing?.translations),
    });
    content.reset();
    fromTemplate.value = true;
    dialogError.value = null;
    dialog.value = true;
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    templateLoading.value = false;
  }
}

// --- Create / edit ---
const dialog = ref(false);
const editing = ref(false);
const saving = ref(false);
const dialogError = ref<string | null>(null);
const form = reactive<{
  slug: string;
  title: string;
  body_html: string;
  is_published: boolean;
  translations: Translations;
}>({ slug: '', title: '', body_html: '', is_published: false, translations: {} });
const content = useContentTranslations({
  form,
  fields: ['title', 'body_html'],
  status: () => pages.value.find((p) => p.slug === form.slug)?.translation_status,
});
const texts = content.texts;

// --- AI help (lot 6): drafts saved by the server, advice into the form ---
const PAGE_AI_FIELDS = ['title', 'body_html'] as const;
type PageAiField = (typeof PAGE_AI_FIELDS)[number];
const isPageField = (field: string): field is PageAiField =>
  (PAGE_AI_FIELDS as readonly string[]).includes(field);
/** The stored page the help reads (none while creating or from a template). */
const pageId = computed(() =>
  editing.value && !fromTemplate.value
    ? (pages.value.find((p) => p.slug === form.slug)?.id ?? null)
    : null,
);
/** A legal page (CGV, legal notice, privacy): advice only, never a draft. */
const isLegal = computed(() => templates.value.some((tpl) => tpl.slug === form.slug));

function pageFieldLabel(field: string): string {
  return field === 'title' ? t('pages.page_title') : t('pages.body');
}

function pageTexts(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const field of PAGE_AI_FIELDS) {
    if (form[field].trim()) out[field] = form[field];
  }
  return out;
}

function suggestPage(field: string, original: string, replacement: string): boolean {
  if (!isPageField(field)) return false;
  const next = replaceOnce(form[field], original, replacement);
  if (next === null) return false;
  form[field] = next;
  return true;
}

function onPageApply(payload: { fields: Record<string, string> }) {
  for (const [field, value] of Object.entries(payload.fields)) {
    if (isPageField(field)) form[field] = value;
  }
}

function onPageAccepted(payload: {
  mode: 'write' | 'translate';
  lang: string;
  fields: Record<string, string>;
}) {
  for (const [field, value] of Object.entries(payload.fields)) {
    if (!isPageField(field)) continue;
    if (payload.mode === 'write') form[field] = value;
    else (form.translations[payload.lang] ??= {})[field] = value;
  }
  void load();
}
// Unsaved edits are not lost on Escape, backdrop or navigation (R9 / T5).
const snapshot = useFormSnapshot(() => form);
// The AI help asks to save first while the form holds unsaved edits.
provideAiForm(snapshot);
const guard = useDialogGuard({
  isOpen: () => dialog.value,
  close: () => (dialog.value = false),
  isDirty: snapshot.isDirty,
});

function openCreate() {
  editing.value = false;
  fromTemplate.value = false;
  Object.assign(form, {
    slug: '',
    title: '',
    body_html: '',
    is_published: false,
    translations: {},
  });
  content.reset();
  snapshot.take();
  dialogError.value = null;
  dialog.value = true;
}

function openEdit(p: ContentPage) {
  editing.value = true;
  fromTemplate.value = false;
  Object.assign(form, {
    slug: p.slug,
    title: p.title,
    body_html: p.body_html,
    is_published: p.is_published,
    translations: cloneTranslations(p.translations),
  });
  content.reset();
  snapshot.take();
  dialogError.value = null;
  dialog.value = true;
}

async function submit() {
  saving.value = true;
  dialogError.value = null;
  try {
    await savePage(form.slug.trim(), {
      title: form.title.trim(),
      body_html: form.body_html,
      is_published: form.is_published,
      translations: form.translations,
    });
    dialog.value = false;
    notice.value = t('pages.saved');
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

async function remove(p: ContentPage) {
  if (!(await confirmDelete(p.title, t('pages.delete_warning')))) return;
  error.value = null;
  try {
    await deletePage(p.slug);
    notice.value = t('pages.deleted', { slug: p.slug });
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.delete_failed');
  }
}

onMounted(load);
</script>
