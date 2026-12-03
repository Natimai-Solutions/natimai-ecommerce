<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('blog.title')" :hint="$t('blog.hint')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="loading"
          @click="load"
        />
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('blog.new')"
          data-testid="blog-new"
          @click="openCreate"
        />
      </template>
    </PageHeader>

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <div class="blog__filters" data-testid="blog-filters">
      <q-input
        v-model="filters.search"
        outlined
        dense
        clearable
        debounce="300"
        class="blog__search"
        :placeholder="$t('blog.search')"
        @update:model-value="reload"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-select
        v-model="filters.state"
        :options="stateOptions"
        :label="$t('blog.f_state')"
        outlined
        dense
        emit-value
        map-options
        clearable
        class="blog__filter"
        @update:model-value="reload"
      />
      <q-select
        v-model="filters.kind"
        :options="kindOptions"
        :label="$t('blog.f_kind')"
        outlined
        dense
        emit-value
        map-options
        clearable
        class="blog__filter"
        @update:model-value="reload"
      />
      <q-select
        v-model="filters.author_id"
        :options="authorOptions"
        :label="$t('blog.f_author')"
        outlined
        dense
        emit-value
        map-options
        clearable
        class="blog__filter"
        @update:model-value="reload"
      />
      <q-select
        v-model="filters.lang_status"
        :options="langOptions"
        :label="$t('blog.f_translation')"
        outlined
        dense
        emit-value
        map-options
        clearable
        class="blog__filter"
        @update:model-value="reload"
      />
      <q-toggle
        v-model="filters.needs_review"
        :label="$t('blog.f_needs_review')"
        @update:model-value="reload"
      />
      <q-toggle
        v-model="filters.issues"
        :label="$t('blog.f_issues')"
        data-testid="blog-filter-issues"
        @update:model-value="reload"
      />
      <q-space />
      <ColumnChooser
        :options="columnView.options.value"
        :hidden="columnView.hidden.value"
        @toggle="columnView.setHidden"
        @reset="columnView.reset"
      />
    </div>

    <q-table
      v-model:pagination="pagination"
      :rows="posts"
      :columns="columns"
      :visible-columns="columnView.visibleColumns.value"
      row-key="id"
      :loading="loading"
      flat
      bordered
      :rows-per-page-options="[25, 50, 100]"
      data-testid="blog-table"
      @request="onRequest"
      @row-click="onRowClick"
    >
      <template #body-cell-title="props">
        <q-td :props="props" class="blog__title-cell">
          <div class="row items-center no-wrap q-gutter-sm">
            <img v-if="props.row.cover" :src="props.row.cover.src" alt="" class="blog__thumb" />
            <div v-else class="blog__thumb blog__thumb--empty">
              <q-icon name="ph:image" size="18px" />
            </div>
            <div class="col">
              <button type="button" class="blog__title-link" @click="openEdit(props.row.id)">
                {{ props.row.title }}
              </button>
              <div class="text-caption text-subtle font-mono">/conseils/{{ props.row.slug }}</div>
              <div v-if="rowFlags(props.row).length" class="blog__flags">
                <StatusTag
                  v-for="flag in rowFlags(props.row)"
                  :key="flag.label + (flag.params?.lang ?? '')"
                  :tone="flag.tone"
                  :icon="flag.icon"
                  :label="flagLabel(flag)"
                />
              </div>
            </div>
          </div>
        </q-td>
      </template>
      <template #body-cell-state="props">
        <q-td :props="props">
          <StatusTag
            :tone="blogStateTag(props.row.state).tone"
            :icon="blogStateTag(props.row.state).icon"
            :label="$t(blogStateTag(props.row.state).label)"
          />
        </q-td>
      </template>
      <template #body-cell-quotes="props">
        <q-td :props="props" data-testid="blog-quotes">
          <router-link
            v-if="props.row.quote_requests && quotesLink"
            :to="quotesLink"
            class="text-link"
            :aria-label="$t('blog.quotes_open', { n: props.row.quote_requests })"
            >{{ props.row.quote_requests }}</router-link
          >
          <template v-else>{{ props.row.quote_requests || '—' }}</template>
        </q-td>
      </template>
      <template #body-cell-views="props">
        <q-td :props="props" class="tabular-nums" data-testid="blog-views">
          {{ props.row.views_30d ?? 0 }}
          <q-tooltip>{{
            $t('blog.views_tooltip', {
              recent: props.row.views_30d ?? 0,
              total: props.row.views_total ?? 0,
            })
          }}</q-tooltip>
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" align="right">
          <q-btn
            :aria-label="props.row.can_edit ? $t('common.edit') : $t('common.open')"
            flat
            round
            dense
            :icon="props.row.can_edit ? 'ph:pencil-simple' : 'ph:eye'"
            @click="openEdit(props.row.id)"
          >
            <q-tooltip>{{ props.row.can_edit ? $t('common.edit') : $t('common.open') }}</q-tooltip>
          </q-btn>
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">{{ $t('blog.none') }}</div>
      </template>
    </q-table>

    <q-dialog
      :model-value="dialog"
      :persistent="guard.persistent.value"
      maximized
      @update:model-value="guard.onToggle"
    >
      <q-card class="blog-form">
        <q-card-section class="app-dialog__head row items-center no-wrap q-gutter-x-sm">
          <h2 class="app-dialog__title col">
            {{ current ? $t('blog.edit_title', { title: current.title }) : $t('blog.new') }}
          </h2>
          <StatusTag
            v-if="current"
            :tone="blogStateTag(current.state).tone"
            :icon="blogStateTag(current.state).icon"
            :label="$t(blogStateTag(current.state).label)"
            data-testid="blog-form-state"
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
        <q-inner-loading :showing="opening" />
        <q-form ref="formRef" class="blog-form__body" @submit.prevent="run('save')">
          <q-card-section class="blog-form__scroll">
            <div class="admin-notices">
              <AppNotice v-if="dialogError" tone="error" dense data-testid="blog-form-error">{{
                dialogError
              }}</AppNotice>
              <AppNotice v-if="dialogNotice" tone="success" dense>{{ dialogNotice }}</AppNotice>
              <StorefrontAddress v-if="linkedStorefront" :url="linkedStorefront" warn-only />
              <AppNotice v-if="readonlyReason" tone="info" dense data-testid="blog-readonly">
                {{ readonlyReason }}
              </AppNotice>
              <AppNotice
                v-if="aiMarked.length"
                tone="warning"
                dense
                data-testid="blog-ai-generated"
              >
                <strong>{{ $t('blog_ai.generated') }} :</strong>
                {{ aiMarked.map(aiFieldLabel).join(', ') }}. {{ $t('blog_ai.generated_hint') }}
              </AppNotice>
              <AppNotice
                v-if="current?.review_comment && current.state === 'draft'"
                tone="warning"
                dense
                data-testid="blog-review-comment"
              >
                <strong>{{ $t('blog.returned_comment') }}</strong> {{ current.review_comment }}
              </AppNotice>
            </div>

            <div class="row q-col-gutter-lg">
              <div class="col-12 col-md-8 q-gutter-y-sm">
                <ContentLanguageTabs
                  v-model="content.lang.value"
                  :source="content.source.value"
                  :locales="content.locales.value"
                  :status-of="content.statusOf"
                  :reviewed="content.reviewed.value"
                  :readonly="readonly"
                  @review="content.markReviewed"
                />
                <p v-if="!content.isSource.value" class="admin-hint q-my-none">
                  {{ $t('blog.optional_language') }}
                </p>
                <StatusTag
                  v-if="aiTag('title')"
                  tone="warn"
                  icon="ph:sparkle"
                  :label="$t('blog_ai.generated')"
                  class="blog-form__ai-tag"
                />
                <q-input
                  v-model="texts.title"
                  :label="$t('blog.title_field')"
                  outlined
                  dense
                  counter
                  :maxlength="BLOG_LIMITS.title"
                  :readonly="readonly"
                  :rules="
                    content.isSource.value
                      ? [(v: string) => !!v.trim() || $t('blog.title_rule')]
                      : []
                  "
                  data-testid="blog-title"
                />
                <q-input
                  v-if="content.isSource.value"
                  v-model="form.slug"
                  :label="$t('blog.slug')"
                  :hint="
                    current?.state === 'published'
                      ? $t('blog.slug_published_hint')
                      : $t('blog.slug_hint')
                  "
                  prefix="/conseils/"
                  outlined
                  dense
                  :maxlength="BLOG_LIMITS.slug"
                  :readonly="readonly"
                  :rules="[(v: string) => !v || SLUG_PATTERN.test(v) || $t('blog.slug_rule')]"
                />
                <StatusTag
                  v-if="aiTag('excerpt')"
                  tone="warn"
                  icon="ph:sparkle"
                  :label="$t('blog_ai.generated')"
                  class="blog-form__ai-tag"
                />
                <q-input
                  v-model="texts.excerpt"
                  :label="$t('blog.excerpt_field')"
                  :hint="$t('blog.excerpt_hint')"
                  type="textarea"
                  autogrow
                  outlined
                  counter
                  :maxlength="BLOG_LIMITS.excerpt"
                  :readonly="readonly"
                />
                <StatusTag
                  v-if="aiTag('body_html')"
                  tone="warn"
                  icon="ph:sparkle"
                  :label="$t('blog_ai.generated')"
                  class="blog-form__ai-tag"
                />
                <RichTextEditor
                  v-model="texts.body_html"
                  :label="$t('blog.body')"
                  media-kind="blog"
                  min-height="40vh"
                  :readonly="readonly"
                />
                <p class="admin-hint q-my-none">{{ $t('blog.body_hint') }}</p>

                <section class="blog-form__section" data-testid="blog-products">
                  <h3 class="blog-form__heading">
                    {{ $t('blog.products') }}
                    <span class="text-subtle text-weight-regular">
                      {{ form.products.length }} / {{ BLOG_MAX_PRODUCTS }}
                    </span>
                  </h3>
                  <p class="admin-hint q-my-none">{{ $t('blog.products_hint') }}</p>
                  <div v-if="!form.products.length" class="text-subtle">
                    {{ $t('blog.products_none') }}
                  </div>
                  <q-list v-else bordered separator class="rounded-borders">
                    <q-item v-for="(pick, index) in form.products" :key="pick.product_id">
                      <q-item-section>
                        <q-item-label class="text-weight-medium">
                          {{ pick.product_name }}
                          <StatusTag
                            v-if="!pick.visible"
                            tone="danger"
                            icon="ph:eye-slash"
                            :label="$t('blog.product_hidden')"
                            class="q-ml-sm"
                          />
                        </q-item-label>
                        <q-item-label v-if="pick.supplier_sku" caption class="font-mono">
                          {{ pick.supplier_sku }}
                        </q-item-label>
                        <q-input
                          :model-value="pickLabel(pick)"
                          :label="`${$t('blog.product_label')} (${content.lang.value.toUpperCase()})`"
                          :hint="$t('blog.product_label_hint')"
                          outlined
                          dense
                          :maxlength="BLOG_LIMITS.label"
                          :readonly="readonly"
                          class="q-mt-xs"
                          @update:model-value="(v) => setPickLabel(pick, String(v ?? ''))"
                        />
                      </q-item-section>
                      <q-item-section v-if="!readonly" side>
                        <div class="row no-wrap">
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:arrow-up"
                            :disable="index === 0"
                            :aria-label="$t('blog.move_up')"
                            @click="form.products = moveItem(form.products, index, -1)"
                          />
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:arrow-down"
                            :disable="index === form.products.length - 1"
                            :aria-label="$t('blog.move_down')"
                            @click="form.products = moveItem(form.products, index, 1)"
                          />
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:x"
                            :aria-label="$t('blog.remove')"
                            @click="form.products.splice(index, 1)"
                          />
                        </div>
                      </q-item-section>
                    </q-item>
                  </q-list>
                  <q-select
                    v-if="!readonly"
                    :model-value="null"
                    :options="productChoices"
                    :label="
                      form.products.length >= BLOG_MAX_PRODUCTS
                        ? $t('blog.products_full', { n: BLOG_MAX_PRODUCTS })
                        : $t('blog.product_add')
                    "
                    :disable="form.products.length >= BLOG_MAX_PRODUCTS"
                    use-input
                    input-debounce="300"
                    outlined
                    dense
                    hide-selected
                    data-testid="blog-product-add"
                    @filter="filterProducts"
                    @update:model-value="addProduct"
                  >
                    <template #prepend><q-icon name="ph:magnifying-glass" /></template>
                    <template #no-option>
                      <q-item>
                        <q-item-section class="text-subtle">{{
                          $t('blog.product_none')
                        }}</q-item-section>
                      </q-item>
                    </template>
                  </q-select>
                </section>

                <section class="blog-form__section" data-testid="blog-packs">
                  <h3 class="blog-form__heading">{{ $t('blog.packs') }}</h3>
                  <p class="admin-hint q-my-none">{{ $t('blog.packs_hint') }}</p>
                  <div v-if="!form.packs.length" class="text-subtle">
                    {{ $t('blog.packs_none') }}
                  </div>
                  <q-list v-else bordered separator class="rounded-borders">
                    <q-item v-for="(pack, index) in form.packs" :key="pack.pack_id">
                      <q-item-section avatar>
                        <q-icon name="ph:stack" />
                      </q-item-section>
                      <q-item-section>
                        <q-item-label>
                          {{ pack.name }}
                          <StatusTag
                            v-if="!pack.is_published"
                            tone="danger"
                            icon="ph:eye-slash"
                            :label="$t('blog.pack_unpublished')"
                            class="q-ml-sm"
                          />
                        </q-item-label>
                      </q-item-section>
                      <q-item-section v-if="!readonly" side>
                        <div class="row no-wrap">
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:arrow-up"
                            :disable="index === 0"
                            :aria-label="$t('blog.move_up')"
                            @click="form.packs = moveItem(form.packs, index, -1)"
                          />
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:arrow-down"
                            :disable="index === form.packs.length - 1"
                            :aria-label="$t('blog.move_down')"
                            @click="form.packs = moveItem(form.packs, index, 1)"
                          />
                          <q-btn
                            flat
                            round
                            dense
                            icon="ph:x"
                            :aria-label="$t('blog.remove')"
                            @click="form.packs.splice(index, 1)"
                          />
                        </div>
                      </q-item-section>
                    </q-item>
                  </q-list>
                  <q-select
                    v-if="!readonly"
                    :model-value="null"
                    :options="packChoices"
                    :label="$t('blog.pack_add')"
                    use-input
                    input-debounce="0"
                    outlined
                    dense
                    hide-selected
                    data-testid="blog-pack-add"
                    @filter="filterPacks"
                    @update:model-value="addPack"
                  >
                    <template #no-option>
                      <q-item>
                        <q-item-section class="text-subtle">{{
                          $t('blog.pack_none')
                        }}</q-item-section>
                      </q-item>
                    </template>
                  </q-select>
                </section>
              </div>

              <aside class="col-12 col-md-4 q-gutter-y-md">
                <AiImageAssist
                  v-if="aiOn && !readonly"
                  entity-type="blog_post"
                  :entity-id="current?.id ?? null"
                  :only="['image_plan', 'image_check']"
                  testid="blog-image-ai"
                />
                <AiAssistPanel
                  v-if="aiOn && !readonly"
                  :assist="blogAi"
                  :entity-id="current?.id ?? null"
                  mode="advise"
                  testid="blog-ai"
                  :title="$t('blog_ai.title')"
                  :hint="$t('blog_ai.hint')"
                  :save-first="$t('blog_ai.save_first')"
                  :generate-label="$t('blog_ai.generate')"
                  :kinds="BLOG_AI_MODES"
                  kind-label-key="blog_ai.mode"
                  kind-hint-key="blog_ai.mode_hint"
                  :can-ask="aiCanAsk"
                  :advise-options="aiAdviseOptions"
                  too-long-key="blog_ai.too_long"
                  :fields="BLOG_AI_FIELDS"
                  :field-label="aiAnyFieldLabel"
                  :disabled="busy !== null"
                  :suggest="aiSuggest"
                  @apply="applyAi"
                >
                  <template #facts-extra="{ kind: aiKind, busy: asking }">
                    <template v-if="aiKind === 'outline'">
                      <q-input
                        v-model="aiBrief"
                        type="textarea"
                        autogrow
                        outlined
                        dense
                        counter
                        :maxlength="BLOG_BRIEF_MAX"
                        :label="$t('blog_ai.brief')"
                        :hint="$t('blog_ai.brief_hint')"
                        :disable="asking || busy !== null"
                        data-testid="blog-ai-brief"
                      />
                      <q-input
                        v-model="aiAudience"
                        outlined
                        dense
                        maxlength="200"
                        :label="$t('blog_ai.audience')"
                        :disable="asking || busy !== null"
                      />
                    </template>
                  </template>
                </AiAssistPanel>
                <q-card flat bordered>
                  <q-card-section class="q-gutter-y-sm">
                    <h3 class="blog-form__heading">{{ $t('blog.publication') }}</h3>
                    <ImageDropTarget
                      kind="blog"
                      :label="$t('blog.cover_choose')"
                      :disabled="readonly"
                      @uploaded="onCoverDropped"
                    >
                      <div class="blog-form__cover">
                        <img v-if="coverUrl" :src="coverUrl" alt="" />
                        <div v-else class="blog-form__cover-empty">
                          <q-icon name="ph:image" size="28px" />
                          <span>{{ $t('blog.cover_none') }}</span>
                        </div>
                      </div>
                    </ImageDropTarget>
                    <div v-if="!readonly" class="row q-gutter-sm">
                      <q-btn
                        outline
                        no-caps
                        icon="ph:image"
                        :label="$t('blog.cover_choose')"
                        data-testid="blog-cover"
                        @click="pickerOpen = true"
                      />
                      <q-btn
                        v-if="form.cover_media_id"
                        flat
                        no-caps
                        color="negative"
                        :label="$t('blog.cover_remove')"
                        @click="clearCover"
                      />
                    </div>
                    <q-select
                      v-model="form.kind"
                      :options="kindOptions"
                      :label="$t('blog.kind')"
                      outlined
                      dense
                      emit-value
                      map-options
                      :readonly="readonly"
                    />
                    <q-select
                      v-model="form.brand_id"
                      :options="brandChoices"
                      :label="$t('blog.brand')"
                      :hint="$t('blog.brand_hint')"
                      outlined
                      dense
                      emit-value
                      map-options
                      clearable
                      use-input
                      input-debounce="0"
                      :readonly="readonly"
                      @filter="filterBrands"
                    />
                    <q-select
                      v-model="form.category_id"
                      :options="categoryChoices"
                      :label="$t('blog.category')"
                      :hint="$t('blog.category_hint')"
                      outlined
                      dense
                      emit-value
                      map-options
                      clearable
                      use-input
                      input-debounce="0"
                      :readonly="readonly"
                      @filter="filterCategories"
                    />
                    <q-input
                      v-model="form.published_at"
                      type="datetime-local"
                      :label="$t('blog.date')"
                      :hint="dateHint"
                      outlined
                      dense
                      stack-label
                      clearable
                      :readonly="readonly || !isEditor"
                      data-testid="blog-date"
                    />
                    <q-toggle
                      v-model="form.quote_cta"
                      :label="$t('blog.quote_cta')"
                      :disable="readonly"
                    />
                    <p class="admin-hint q-my-none">{{ $t('blog.quote_cta_hint') }}</p>
                    <q-input
                      v-model="form.review_after"
                      type="date"
                      :label="$t('blog.review_after')"
                      :hint="$t('blog.review_after_hint')"
                      outlined
                      dense
                      stack-label
                      clearable
                      :readonly="readonly"
                    />
                    <div v-if="current" class="text-caption text-subtle blog-form__meta">
                      <div v-if="current.author_name">
                        {{ $t('blog.written_by', { name: current.author_name }) }}
                      </div>
                      <div v-if="current.reviewed_by_name">
                        {{ $t('blog.published_by', { name: current.reviewed_by_name }) }}
                      </div>
                      <div>{{ $t('blog.shown_author', { shop: shopName }) }}</div>
                    </div>
                  </q-card-section>
                </q-card>

                <q-card flat bordered>
                  <q-card-section class="q-gutter-y-sm">
                    <h3 class="blog-form__heading">
                      {{ $t('blog.seo') }}
                      <span class="text-subtle text-weight-regular">
                        ({{ content.lang.value.toUpperCase() }})
                      </span>
                    </h3>
                    <p class="admin-hint q-my-none">{{ $t('blog.seo_hint') }}</p>
                    <StatusTag
                      v-if="aiTag('seo_title')"
                      tone="warn"
                      icon="ph:sparkle"
                      :label="$t('blog_ai.generated')"
                      class="blog-form__ai-tag"
                    />
                    <q-input
                      v-model="texts.seo_title"
                      :label="$t('blog.seo_title')"
                      outlined
                      dense
                      counter
                      :maxlength="BLOG_LIMITS.seo_title"
                      :placeholder="texts.title"
                      :readonly="readonly"
                    />
                    <StatusTag
                      v-if="aiTag('seo_description')"
                      tone="warn"
                      icon="ph:sparkle"
                      :label="$t('blog_ai.generated')"
                      class="blog-form__ai-tag"
                    />
                    <q-input
                      v-model="texts.seo_description"
                      :label="$t('blog.seo_description')"
                      type="textarea"
                      autogrow
                      outlined
                      counter
                      :maxlength="BLOG_LIMITS.seo_description"
                      :placeholder="texts.excerpt"
                      :readonly="readonly"
                    />
                  </q-card-section>
                </q-card>
              </aside>
            </div>
          </q-card-section>

          <q-card-actions class="app-dialog__actions blog-form__actions" data-testid="blog-actions">
            <q-btn
              v-if="has('delete')"
              flat
              no-caps
              color="negative"
              icon="ph:trash"
              :label="$t('common.delete')"
              :disable="busy !== null"
              @click="remove"
            />
            <q-btn
              v-if="has('unpublish')"
              flat
              no-caps
              icon="ph:x-circle"
              :label="$t('blog.a_unpublish')"
              :loading="busy === 'unpublish'"
              :disable="busy !== null"
              data-testid="blog-unpublish"
              @click="run('unpublish')"
            />
            <q-space />
            <q-btn
              v-if="has('view')"
              flat
              no-caps
              icon="ph:globe-simple"
              :label="$t('blog.a_view')"
              :disable="busy !== null"
              data-testid="blog-view"
              @click="run('view')"
            />
            <q-btn
              v-if="has('preview')"
              flat
              no-caps
              icon="ph:arrow-square-out"
              :label="$t('blog.a_preview')"
              :loading="busy === 'preview'"
              :disable="busy !== null"
              data-testid="blog-preview"
              @click="run('preview')"
            />
            <q-btn
              v-if="has('return')"
              outline
              no-caps
              icon="ph:arrow-u-up-left"
              :label="$t('blog.a_return')"
              :disable="busy !== null"
              data-testid="blog-return"
              @click="openReturn"
            />
            <q-btn
              v-if="has('save')"
              :outline="hasPrimaryTransition"
              :unelevated="!hasPrimaryTransition"
              color="primary"
              no-caps
              icon="ph:floppy-disk"
              :label="$t('common.save')"
              :loading="busy === 'save'"
              :disable="busy !== null"
              data-testid="blog-save"
              @click="run('save')"
            />
            <q-btn
              v-if="has('submit')"
              :outline="has('publish') || has('schedule')"
              :unelevated="!(has('publish') || has('schedule'))"
              color="primary"
              no-caps
              icon="ph:paper-plane-tilt"
              :label="$t('blog.a_submit')"
              :loading="busy === 'submit'"
              :disable="busy !== null"
              data-testid="blog-submit"
              @click="run('submit')"
            />
            <q-btn
              v-if="has('publish') || has('schedule')"
              color="primary"
              unelevated
              no-caps
              :icon="has('schedule') ? 'ph:calendar-check' : 'ph:check-circle'"
              :label="has('schedule') ? $t('blog.a_schedule') : $t('blog.a_publish')"
              :loading="busy === 'publish'"
              :disable="busy !== null"
              data-testid="blog-publish"
              @click="run('publish')"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <q-dialog v-model="returnDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('blog.return_title') }}</h2>
        </q-card-section>
        <q-card-section class="q-gutter-sm">
          <p class="text-subtle q-ma-none">{{ $t('blog.return_hint') }}</p>
          <q-input
            v-model="returnComment"
            type="textarea"
            autogrow
            outlined
            autofocus
            counter
            maxlength="1000"
            :label="$t('blog.return_comment')"
            data-testid="blog-return-comment"
          />
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.cancel')" @click="returnDialog = false" />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('blog.a_return')"
            :disable="!returnComment.trim()"
            :loading="busy === 'return'"
            data-testid="blog-return-confirm"
            @click="confirmReturn"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <MediaPicker v-model="pickerOpen" kind="blog" @select="onCover" />
  </q-page>
</template>

<script setup lang="ts">
/**
 * « Conseils » (chantier blog, lot 1): the articles of the blog and their
 * review. A « Rédacteur » writes and submits their drafts; a « Responsable
 * éditorial » (or an administrator) also publishes, schedules, returns to
 * draft with a comment and unpublishes. The buttons follow the role and the
 * state (`utils/blog.ts`); the API enforces the same rules.
 */
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import type { QForm, QTableColumn, QTableProps } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { formatDate, formatDateTime, fromShopDateTimeInput, toShopDateTimeInput } from '@app/utils';

import PageHeader from '@/components/PageHeader.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import { useColumnChooser, useRowOpen } from '@/composables/useTableView';
import RichTextEditor from '@/components/RichTextEditor.vue';
import AiImageAssist from '@/components/ai/AiImageAssist.vue';
import ContentLanguageTabs from '@/components/ContentLanguageTabs.vue';
import ImageDropTarget from '@/components/ImageDropTarget.vue';
import MediaPicker from '@/components/MediaPicker.vue';
import StorefrontAddress from '@/components/StorefrontAddress.vue';
import AiAssistPanel from '@/components/ai/AiAssistPanel.vue';
import { useAiAssist } from '@/composables/useAiAssist';
import {
  cloneTranslations,
  useContentTranslations,
  type Translations,
} from '@/composables/useContentTranslations';
import { useDialogGuard, useFormSnapshot } from '@/composables/useUnsavedGuard';
import { useConfirm } from '@/composables/useConfirm';
import { extractApiError } from '@/api/errors';
import {
  createBlogPreviewLink,
  deleteBlogPost,
  getBlogPost,
  listBlogAuthors,
  listBlogPosts,
  listBrandOptions,
  publishBlogPost,
  returnBlogPost,
  saveBlogPost,
  submitBlogPost,
  unpublishBlogPost,
  type AdminBlogAuthor,
  type AdminBlogPost,
  type AdminBlogPostRow,
  type BlogPostState,
  type BlogPostWrite,
  type BrandOption,
} from '@/api/blog';
import { listPacks, searchPackProducts, type AdminPack, type PackProductChoice } from '@/api/packs';
import { categoryPathOptions, listCategories } from '@/api/categories';
import type { MediaAsset } from '@/api/media';
import { useAccessStore } from '@/stores/access';
import { useShopConfigStore } from '@/stores/shopConfig';
import { canOpen } from '@/utils/staffAccess';
import {
  BLOG_KINDS,
  BLOG_LIMITS,
  BLOG_MAX_PRODUCTS,
  blogActions,
  blogPreviewUrl,
  blogPublicUrl,
  blogRowFlags,
  blogStateTag,
  isBlogEditor,
  isFuture,
  missingForPublication,
  moveItem,
  type BlogAction,
  type BlogKind,
  type BlogTag,
} from '@/utils/blog';
import {
  BLOG_AI_FIELDS,
  BLOG_AI_MODES,
  BLOG_BRIEF_MAX,
  applySuggestion,
  canAsk,
  isBlogAiField,
  markKey,
  markedFields,
  type BlogAiField,
  type BlogAiMode,
} from '@/utils/blogAi';

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { ask, confirmDelete } = useConfirm();
const access = useAccessStore();
const shop = useShopConfigStore();

const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const isEditor = computed(() => isBlogEditor(access.me));
const shopName = computed(() => shop.config?.shop_name || '');

// ------------------------------------------------------------------- list
const posts = ref<AdminBlogPostRow[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const authors = ref<AdminBlogAuthor[]>([]);
const filters = reactive<{
  search: string | null;
  kind: BlogKind | null;
  state: BlogPostState | null;
  author_id: string | null;
  lang_status: 'missing' | 'stale' | null;
  needs_review: boolean;
  issues: boolean;
}>({
  search: '',
  kind: null,
  state: null,
  author_id: null,
  lang_status: null,
  needs_review: false,
  // The weekly upkeep alert links to `/blog?issues=1`.
  issues: route.query['issues'] === '1',
});
const pagination = ref({ page: 1, rowsPerPage: 25, rowsNumber: 0 });

const kindOptions = computed(() =>
  BLOG_KINDS.map((kind) => ({ label: t(`blog.kind_${kind}`), value: kind })),
);
const stateOptions = computed(() =>
  (['draft', 'in_review', 'scheduled', 'published'] as const).map((state) => ({
    label: t(blogStateTag(state).label),
    value: state,
  })),
);
const authorOptions = computed(() => authors.value.map((a) => ({ label: a.name, value: a.id })));
const langOptions = computed(() => [
  { label: t('blog.f_lang_missing'), value: 'missing' },
  { label: t('blog.f_lang_stale'), value: 'stale' },
]);

/** Quote requests sent from each article (lot 2), with the quotes module. */
const quotesOn = computed(() => shop.moduleOn('quotes'));
/** The « Devis » screen, filtered on the articles, for who may open it. */
const quotesLink = computed(() =>
  canOpen(access.me, '/quote-requests')
    ? { path: '/quote-requests', query: { source: 'article' } }
    : null,
);

const quotesColumn = computed<QTableColumn<AdminBlogPostRow>[]>(() =>
  quotesOn.value
    ? [{ name: 'quotes', label: t('blog.col_quotes'), field: 'quote_requests', align: 'right' }]
    : [],
);

const columns = computed<QTableColumn<AdminBlogPostRow>[]>(() => [
  { name: 'title', label: t('blog.col_title'), field: 'title', align: 'left', required: true },
  {
    name: 'kind',
    label: t('blog.col_kind'),
    field: 'kind',
    align: 'left',
    format: (v: string) => t(`blog.kind_${v}`),
  },
  { name: 'state', label: t('blog.col_state'), field: 'state', align: 'left' },
  {
    name: 'author',
    label: t('blog.col_author'),
    field: 'author_name',
    align: 'left',
    format: (v: string | null) => v ?? '—',
  },
  {
    name: 'date',
    label: t('blog.col_date'),
    field: 'published_at',
    align: 'left',
    format: (v: string | null) => (v ? formatDateTime(v) : '—'),
  },
  ...quotesColumn.value,
  { name: 'views', label: t('blog.col_views'), field: 'views_30d', align: 'right' },
  {
    name: 'modified',
    label: t('blog.col_modified'),
    field: 'modify_at',
    align: 'left',
    format: (v: string | null) => formatDateTime(v),
  },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
const columnView = useColumnChooser('blog', columns);
/** The whole row opens the article (the title button is the keyboard path). */
const onRowClick = useRowOpen<AdminBlogPostRow>((row) => void openEdit(row.id));

function rowFlags(row: AdminBlogPostRow): BlogTag[] {
  return blogRowFlags(row, shop.config?.default_locale ?? 'fr');
}

function flagLabel(flag: BlogTag): string {
  const params = { ...(flag.params ?? {}) };
  if (typeof params['date'] === 'string' && params['date']) {
    params['date'] = formatDate(params['date']);
  }
  return t(flag.label, params);
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const page = await listBlogPosts({
      search: filters.search?.trim() || null,
      kind: filters.kind,
      state: filters.state,
      author_id: filters.author_id,
      lang_status: filters.lang_status,
      needs_review: filters.needs_review ? true : null,
      issues: filters.issues ? true : null,
      page: pagination.value.page,
      size: pagination.value.rowsPerPage,
    });
    posts.value = page.items;
    pagination.value = { ...pagination.value, rowsNumber: page.total };
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

function reload() {
  pagination.value = { ...pagination.value, page: 1 };
  void load();
}

const onRequest: QTableProps['onRequest'] = (props) => {
  pagination.value = {
    ...pagination.value,
    page: props.pagination.page ?? 1,
    rowsPerPage: props.pagination.rowsPerPage || 25,
  };
  void load();
};

async function loadAuthors() {
  try {
    authors.value = await listBlogAuthors();
  } catch {
    authors.value = [];
  }
}

// ------------------------------------------------------------------- form
interface ProductPick {
  product_id: string;
  product_name: string;
  supplier_sku: string | null;
  visible: boolean;
  label: string;
  translations: Translations;
}
interface PackPick {
  pack_id: string;
  name: string;
  is_published: boolean;
}
interface BlogForm {
  slug: string;
  kind: BlogKind;
  title: string;
  excerpt: string;
  body_html: string;
  seo_title: string;
  seo_description: string;
  cover_media_id: string | null;
  brand_id: string | null;
  category_id: string | null;
  quote_cta: boolean;
  review_after: string | null;
  /** `datetime-local` value, on the shop's clock (empty: now). */
  published_at: string | null;
  translations: Translations;
  products: ProductPick[];
  packs: PackPick[];
}

function emptyForm(): BlogForm {
  return {
    slug: '',
    kind: 'guide',
    title: '',
    excerpt: '',
    body_html: '',
    seo_title: '',
    seo_description: '',
    cover_media_id: null,
    brand_id: null,
    category_id: null,
    quote_cta: true,
    review_after: null,
    published_at: null,
    translations: {},
    products: [],
    packs: [],
  };
}

const dialog = ref(false);
const opening = ref(false);
const current = ref<AdminBlogPost | null>(null);
const form = reactive<BlogForm>(emptyForm());
const coverUrl = ref<string | null>(null);
const pickerOpen = ref(false);
const dialogError = ref<string | null>(null);
const dialogNotice = ref<string | null>(null);
/** The storefront the last preview / view link went to (FRONTEND_HOST):
 *  warned about when it cannot be right from here. */
const linkedStorefront = ref<string | null>(null);
const busy = ref<BlogAction | null>(null);
const formRef = ref<QForm | null>(null);

const content = useContentTranslations({
  form,
  fields: ['title', 'excerpt', 'body_html', 'seo_title', 'seo_description'],
  status: () => current.value?.translation_status,
});
const texts = content.texts;

// --- AI assist (lots 5-6): the answer fills the form, never the article ---
/** Shown when the AI writing module is on (an editorial role on an
 *  article they may edit; the server checks the same). */
const aiOn = computed(() => shop.moduleOn('ai_writing'));
/** `lang:field` of the texts filled by the assist since the last save. */
const aiMarks = ref(new Set<string>());
const aiMarked = computed(() => markedFields(aiMarks.value, content.lang.value));
const aiTexts = computed<Record<BlogAiField, string>>(() => ({
  title: form.title,
  excerpt: form.excerpt,
  body_html: form.body_html,
  seo_title: form.seo_title,
  seo_description: form.seo_description,
}));

function aiTag(field: BlogAiField): boolean {
  return aiMarks.value.has(markKey(content.lang.value, field));
}

function aiFieldLabel(field: BlogAiField): string {
  const keys: Record<BlogAiField, string> = {
    title: 'blog.title_field',
    excerpt: 'blog.excerpt_field',
    body_html: 'blog.body',
    seo_title: 'blog.seo_title',
    seo_description: 'blog.seo_description',
  };
  return t(keys[field]);
}

function markAi(lang: string, field: BlogAiField) {
  aiMarks.value = new Set([...aiMarks.value, markKey(lang, field)]);
}

/** Proposed texts into the form, in their language (the tab follows). */
function applyAi(payload: { lang: string; fields: Record<string, string> }) {
  const source = content.source.value;
  for (const [field, value] of Object.entries(payload.fields)) {
    if (!isBlogAiField(field) || typeof value !== 'string') continue;
    if (payload.lang === source) {
      form[field] = value;
    } else {
      form.translations[payload.lang] = {
        ...(form.translations[payload.lang] ?? {}),
        [field]: value,
      };
    }
    markAi(payload.lang, field);
  }
  if (content.lang.value !== payload.lang) content.lang.value = payload.lang;
}

/** The assist of the article (lot 6: the shared AI help, in `advise`). */
const blogAi = useAiAssist('blog_post');
/** The brief and the audience of an outline. */
const aiBrief = ref('');
const aiAudience = ref('');

function aiCanAsk(kind: string): boolean {
  return canAsk(kind as BlogAiMode, aiTexts.value, aiBrief.value);
}

/** What the form sends with an advice: its texts as they stand, the brief
 * and the audience of an outline, the article's kind. */
function aiAdviseOptions(kind: string) {
  const outline = kind === 'outline';
  return {
    instructions: outline ? aiBrief.value : null,
    context: { audience: outline ? aiAudience.value : null, kind: form.kind },
    texts: { ...aiTexts.value },
  };
}

function aiAnyFieldLabel(field: string): string {
  return isBlogAiField(field) ? aiFieldLabel(field) : field;
}

function aiSuggest(field: string, original: string, replacement: string): boolean {
  return isBlogAiField(field) && applyAiSuggestion(field, original, replacement);
}

// Another article: the assist starts afresh.
watch(
  () => current.value?.id,
  () => {
    blogAi.reset();
    aiBrief.value = '';
    aiAudience.value = '';
  },
);

/** One proofreading correction into the shop's-language text. */
function applyAiSuggestion(field: BlogAiField, original: string, replacement: string): boolean {
  const next = applySuggestion(form[field], original, replacement);
  if (next === null) return false;
  form[field] = next;
  const source = content.source.value;
  markAi(source, field);
  if (content.lang.value !== source) content.lang.value = source;
  return true;
}
const snapshot = useFormSnapshot(() => form);
const guard = useDialogGuard({
  isOpen: () => dialog.value,
  close: () => (dialog.value = false),
  isDirty: snapshot.isDirty,
});

/** A writer reads an article in review, published, or someone else's. */
const readonly = computed(() => !!current.value && !current.value.can_edit);
const readonlyReason = computed(() => {
  if (!readonly.value || !current.value) return null;
  if (current.value.state === 'in_review') return t('blog.readonly_in_review');
  if (current.value.state === 'draft') return t('blog.readonly_other');
  return t('blog.readonly_published');
});

const actions = computed(() =>
  blogActions({
    isNew: !current.value,
    state: current.value?.state ?? 'draft',
    canEdit: current.value?.can_edit ?? true,
    canSubmit: current.value?.can_submit ?? true,
    isEditor: isEditor.value,
    publishAt: fromShopDateTimeInput(form.published_at),
  }),
);
function has(action: BlogAction): boolean {
  return actions.value.includes(action);
}
/** « Enregistrer » is secondary when a transition button follows it. */
const hasPrimaryTransition = computed(() => has('submit') || has('publish') || has('schedule'));

const dateHint = computed(() => {
  if (!isEditor.value) return t('blog.date_hint_writer');
  const at = fromShopDateTimeInput(form.published_at);
  const state = current.value?.state;
  // On a draft, a typed date waits for « Programmer » / « Publier ».
  if (at && (!state || state === 'draft' || state === 'in_review')) {
    return t('blog.date_hint_pending');
  }
  if (state === 'scheduled' || isFuture(at)) return t('blog.date_hint_scheduled');
  return t('blog.date_hint');
});

function fill(post: AdminBlogPost | null) {
  current.value = post;
  // Saved (or another article opened): the « généré, à relire » marks go.
  aiMarks.value = new Set();
  Object.assign(form, emptyForm());
  if (post) {
    Object.assign(form, {
      slug: post.slug,
      kind: post.kind,
      title: post.title,
      excerpt: post.excerpt,
      body_html: post.body_html,
      seo_title: post.seo_title ?? '',
      seo_description: post.seo_description ?? '',
      cover_media_id: post.cover_media_id ?? null,
      brand_id: post.brand_id ?? null,
      category_id: post.category_id ?? null,
      quote_cta: post.quote_cta,
      review_after: post.review_after ?? null,
      published_at: toShopDateTimeInput(post.published_at),
      translations: cloneTranslations(post.translations),
      products: post.products.map((p) => ({
        product_id: p.product_id,
        product_name: p.product_name,
        supplier_sku: p.supplier_sku ?? null,
        visible: p.visible,
        label: p.label ?? '',
        translations: cloneTranslations(p.translations),
      })),
      packs: post.packs.map((p) => ({
        pack_id: p.pack_id,
        name: p.name,
        is_published: p.is_published,
      })),
    });
    coverUrl.value = post.cover?.src ?? null;
    // Brand and category known by name even before their lists load.
    if (post.brand_id && post.brand_name && !brands.value.some((b) => b.id === post.brand_id)) {
      brands.value = [...brands.value, { id: post.brand_id, name: post.brand_name }];
    }
  } else {
    coverUrl.value = null;
  }
  snapshot.take();
}

function openCreate() {
  fill(null);
  content.reset();
  dialogError.value = null;
  dialogNotice.value = null;
  linkedStorefront.value = null;
  dialog.value = true;
  void loadReferences();
}

async function openEdit(id: string) {
  dialogError.value = null;
  dialogNotice.value = null;
  linkedStorefront.value = null;
  opening.value = true;
  fill(null);
  content.reset();
  dialog.value = true;
  void loadReferences();
  try {
    fill(await getBlogPost(id));
  } catch (err) {
    dialog.value = false;
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    opening.value = false;
  }
}

function onCover(asset: MediaAsset) {
  form.cover_media_id = asset.id;
  coverUrl.value = asset.variants?.[0]?.url ?? asset.url;
}

/** A cover dropped on its slot, uploaded without opening the library. */
function onCoverDropped(assets: MediaAsset[]) {
  const asset = assets[assets.length - 1];
  if (asset) onCover(asset);
}

function clearCover() {
  form.cover_media_id = null;
  coverUrl.value = null;
}

// --- Products (label per language, following the tabs) ---
function pickLabel(pick: ProductPick): string {
  if (content.isSource.value) return pick.label;
  const value = pick.translations[content.lang.value]?.['label'];
  return typeof value === 'string' ? value : '';
}

function setPickLabel(pick: ProductPick, value: string) {
  if (content.isSource.value) {
    pick.label = value;
    return;
  }
  const lang = content.lang.value;
  pick.translations[lang] = { ...(pick.translations[lang] ?? {}), label: value };
}

type ProductChoice = { label: string; value: string; product: PackProductChoice };
const productChoices = ref<ProductChoice[]>([]);

function productName(p: PackProductChoice): string {
  const options = p.variant_options ? Object.values(p.variant_options).join(', ') : '';
  const name = p.parent_name ? `${p.parent_name} — ${options || p.name}` : p.name;
  return p.supplier_sku ? `${name} · ${p.supplier_sku}` : name;
}

function filterProducts(term: string, update: (fn: () => void) => void) {
  const query = term.trim();
  if (query.length < 2) {
    update(() => (productChoices.value = []));
    return;
  }
  void searchPackProducts(query)
    .then((found) =>
      update(() => {
        productChoices.value = found
          .filter((p) => !form.products.some((pick) => pick.product_id === p.id))
          .map((p) => ({
            value: p.id,
            label: p.is_active ? productName(p) : `${productName(p)} — ${t('blog.product_hidden')}`,
            product: p,
          }));
      }),
    )
    .catch(() => update(() => (productChoices.value = [])));
}

function addProduct(choice: ProductChoice | null) {
  if (!choice || form.products.length >= BLOG_MAX_PRODUCTS) return;
  if (form.products.some((p) => p.product_id === choice.value)) return;
  form.products.push({
    product_id: choice.product.id,
    product_name: productName(choice.product),
    supplier_sku: null,
    visible: choice.product.is_active,
    label: '',
    translations: {},
  });
}

// --- Configurations ---
const packs = ref<AdminPack[]>([]);
const packFilter = ref('');
const packChoices = computed(() =>
  packs.value
    .filter((p) => !form.packs.some((pick) => pick.pack_id === p.id))
    .filter((p) => !packFilter.value || p.name.toLowerCase().includes(packFilter.value))
    .map((p) => ({
      value: p.id,
      label: p.is_published ? p.name : `${p.name} — ${t('blog.pack_unpublished')}`,
      pack: p,
    })),
);

function filterPacks(term: string, update: (fn: () => void) => void) {
  update(() => (packFilter.value = term.trim().toLowerCase()));
}

function addPack(choice: { value: string; pack: AdminPack } | null) {
  if (!choice) return;
  form.packs.push({
    pack_id: choice.pack.id,
    name: choice.pack.name,
    is_published: choice.pack.is_published,
  });
}

// --- Brand and category ---
const brands = ref<BrandOption[]>([]);
const brandFilter = ref('');
const brandChoices = computed(() =>
  brands.value
    .filter((b) => !brandFilter.value || b.name.toLowerCase().includes(brandFilter.value))
    .map((b) => ({ label: b.name, value: b.id })),
);
function filterBrands(term: string, update: (fn: () => void) => void) {
  update(() => (brandFilter.value = term.trim().toLowerCase()));
}

const categories = ref<{ label: string; value: string }[]>([]);
const categoryFilter = ref('');
const categoryChoices = computed(() => {
  const options = categories.value.filter(
    (c) => !categoryFilter.value || c.label.toLowerCase().includes(categoryFilter.value),
  );
  // The current category stays shown by name while the list loads.
  const id = current.value?.category_id;
  if (id && current.value?.category_name && !categories.value.some((c) => c.value === id)) {
    options.push({ label: current.value.category_name, value: id });
  }
  return options;
});
function filterCategories(term: string, update: (fn: () => void) => void) {
  update(() => (categoryFilter.value = term.trim().toLowerCase()));
}

let referencesLoaded = false;
async function loadReferences() {
  if (referencesLoaded) return;
  referencesLoaded = true;
  const [packList, brandList, categoryList] = await Promise.allSettled([
    listPacks(),
    listBrandOptions(),
    listCategories(),
  ]);
  if (packList.status === 'fulfilled') packs.value = packList.value;
  if (brandList.status === 'fulfilled') {
    const known = new Set(brandList.value.map((b) => b.id));
    brands.value = [...brandList.value, ...brands.value.filter((b) => !known.has(b.id))];
  }
  if (categoryList.status === 'fulfilled') {
    categories.value = categoryPathOptions(categoryList.value);
  }
  if ([packList, brandList, categoryList].some((r) => r.status === 'rejected')) {
    referencesLoaded = false;
  }
}

// ---------------------------------------------------------------- actions
function body(): BlogPostWrite {
  return {
    slug: form.slug.trim() || null,
    kind: form.kind,
    title: form.title.trim(),
    excerpt: form.excerpt.trim(),
    body_html: form.body_html,
    seo_title: form.seo_title.trim() || null,
    seo_description: form.seo_description.trim() || null,
    cover_media_id: form.cover_media_id,
    brand_id: form.brand_id,
    category_id: form.category_id,
    quote_cta: form.quote_cta,
    review_after: form.review_after || null,
    translations: form.translations,
    products: form.products.map((p) => ({
      product_id: p.product_id,
      label: p.label.trim() || null,
      translations: p.translations,
    })),
    pack_ids: form.packs.map((p) => p.pack_id),
  };
}

/** Saves the form when it may be changed and has changes (or is new). */
async function persist(): Promise<AdminBlogPost | null> {
  if (!has('save')) return current.value;
  if (current.value && !snapshot.isDirty()) return current.value;
  const saved = await saveBlogPost(body(), current.value?.id);
  const at = form.published_at;
  fill(saved);
  // The date typed for a publication is kept until the publication — not
  // saved (only « Programmer » / « Publier » set it), so the form stays
  // unsaved: closing it warns that the date would be lost.
  if (saved.state === 'draft' || saved.state === 'in_review') form.published_at = at;
  return saved;
}

/** Opened before any await: a popup blocker lets through only a window opened by the click. */
function openTab(): Window | null {
  return window.open('', '_blank');
}

function sendTab(tab: Window | null, url: string) {
  if (tab) {
    tab.opener = null;
    tab.location.href = url;
  } else {
    window.open(url, '_blank', 'noopener');
  }
}

async function run(action: BlogAction) {
  if (busy.value) return;
  // Enter in a field submits the form: only an action the role has runs.
  const offered = action === 'publish' ? has('publish') || has('schedule') : has(action);
  if (!offered) return;
  dialogError.value = null;
  dialogNotice.value = null;
  linkedStorefront.value = null;
  if (action === 'save' || action === 'submit' || action === 'publish') {
    if (formRef.value && !(await formRef.value.validate())) {
      // The source language holds the required title.
      if (!content.isSource.value) content.lang.value = content.source.value;
      return;
    }
  }
  const live = current.value?.state === 'published' || current.value?.state === 'scheduled';
  // A published (or scheduled) article keeps what publication requires.
  if (action === 'publish' || (live && (action === 'save' || action === 'preview'))) {
    const missing = missingForPublication(form);
    if (missing.length) {
      dialogError.value = t('blog.publish_missing', {
        fields: missing.map((key) => t(key)).join(', '),
      });
      return;
    }
  }
  if (action === 'publish') {
    const at = fromShopDateTimeInput(form.published_at);
    const confirmed = await ask({
      title: isFuture(at) ? t('blog.schedule_q') : t('blog.publish_q'),
      message: isFuture(at)
        ? t('blog.schedule_message', { date: formatDateTime(at) })
        : t('blog.publish_message'),
      okLabel: isFuture(at) ? t('blog.a_schedule') : t('blog.a_publish'),
      destructive: false,
    });
    if (!confirmed) return;
  }
  if (action === 'unpublish') {
    const confirmed = await ask({
      title: t('blog.unpublish_q'),
      message: snapshot.isDirty()
        ? `${t('blog.unpublish_message')} ${t('blog.unpublish_saves')}`
        : t('blog.unpublish_message'),
      okLabel: t('blog.a_unpublish'),
    });
    if (!confirmed) return;
  }
  if (action === 'preview' && live && has('save') && snapshot.isDirty()) {
    // Saving a published article puts the change on the site at once: the
    // preview never does it without asking.
    const confirmed = await ask({
      title: t('blog.preview_live_q'),
      message: t('blog.preview_live_message'),
      okLabel: t('blog.a_save_and_preview'),
      destructive: false,
    });
    if (!confirmed) return;
  }
  const tab = action === 'preview' || action === 'view' ? openTab() : null;
  busy.value = action;
  try {
    if (action === 'save') {
      const before = current.value;
      const typed = form.published_at;
      const saved = await persist();
      // A published article's date moves through a new publication.
      if (
        saved &&
        isEditor.value &&
        before &&
        typed &&
        (saved.state === 'published' || saved.state === 'scheduled') &&
        typed !== toShopDateTimeInput(saved.published_at)
      ) {
        fill(await publishBlogPost(saved.id, fromShopDateTimeInput(typed)));
      }
      dialogNotice.value = t('blog.saved');
    } else if (action === 'submit') {
      const saved = await persist();
      if (saved) {
        fill(await submitBlogPost(saved.id));
        dialogNotice.value = t('blog.submitted');
      }
    } else if (action === 'publish') {
      const at = fromShopDateTimeInput(form.published_at);
      const saved = await persist();
      if (saved) {
        const published = await publishBlogPost(saved.id, at);
        fill(published);
        dialogNotice.value =
          published.state === 'scheduled'
            ? t('blog.scheduled', { date: formatDateTime(published.published_at) })
            : t('blog.published');
      }
    } else if (action === 'unpublish' && current.value) {
      // The article goes offline first, then the edits are saved on the
      // draft: saved while it is still published, edits lacking what
      // publication requires (a cleared cover, say) would be refused and
      // keep the article online.
      const edits = has('save') && snapshot.isDirty() ? body() : null;
      const offline = await unpublishBlogPost(current.value.id);
      if (edits) {
        // A failed save leaves the article offline and the edits in the form.
        current.value = offline;
        fill(await saveBlogPost(edits, offline.id));
      } else {
        fill(offline);
      }
      dialogNotice.value = t('blog.unpublished');
    } else if (action === 'preview' || action === 'view') {
      const saved = action === 'preview' ? await persist() : current.value;
      if (saved) {
        const link = await createBlogPreviewLink(saved.id);
        linkedStorefront.value = link.storefront_url;
        sendTab(tab, action === 'preview' ? blogPreviewUrl(link) : blogPublicUrl(link));
      } else {
        tab?.close();
      }
    }
    void load();
    void loadAuthors();
  } catch (err) {
    tab?.close();
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    busy.value = null;
  }
}

// --- Return to draft, with a comment to the author ---
const returnDialog = ref(false);
const returnComment = ref('');

function openReturn() {
  returnComment.value = '';
  returnDialog.value = true;
}

async function confirmReturn() {
  const comment = returnComment.value.trim();
  if (!comment || busy.value) return;
  busy.value = 'return';
  dialogError.value = null;
  dialogNotice.value = null;
  linkedStorefront.value = null;
  try {
    const saved = await persist();
    if (saved) {
      fill(await returnBlogPost(saved.id, comment));
      dialogNotice.value = t('blog.returned');
    }
    returnDialog.value = false;
    void load();
  } catch (err) {
    returnDialog.value = false;
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    busy.value = null;
  }
}

async function remove() {
  const post = current.value;
  if (!post) return;
  if (!(await confirmDelete(post.title, t('blog.delete_warning')))) return;
  busy.value = 'delete';
  dialogError.value = null;
  try {
    await deleteBlogPost(post.id);
    snapshot.take();
    dialog.value = false;
    notice.value = t('blog.deleted', { title: post.title });
    await load();
    void loadAuthors();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.delete_failed');
  } finally {
    busy.value = null;
  }
}

// Closed: the address no longer names the article (a reload stays on the list).
watch(dialog, (open) => {
  if (!open && route.params['id']) void router.replace('/blog');
});

// The notifications link to `/blog/<id>`: the article opens on arrival.
watch(
  () => route.params['id'],
  (id) => {
    if (typeof id === 'string' && id) void openEdit(id);
  },
);

onMounted(() => {
  void access.load();
  void load();
  void loadAuthors();
  const id = route.params['id'];
  if (typeof id === 'string' && id) void openEdit(id);
});
</script>

<style scoped lang="scss">
.blog__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin-bottom: 16px;
}

.blog__search {
  min-width: 240px;
  flex: 1 1 240px;
}

.blog__filter {
  min-width: 170px;
}

.blog__thumb {
  width: 64px;
  height: 40px;
  flex: none;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid var(--n-line);
}

.blog__thumb--empty {
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--n-tile);
  color: var(--n-ink-3);
}

.blog__title-cell {
  white-space: normal;
  min-width: 280px;
}

.blog__title-link {
  padding: 0;
  border: 0;
  background: none;
  color: var(--n-ink);
  font: inherit;
  font-weight: 500;
  text-align: left;
  cursor: pointer;

  &:hover,
  &:focus-visible {
    text-decoration: underline;
  }
}

.blog__flags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;

  .status-tag + .status-tag {
    margin-left: 0;
  }
}

.blog-form {
  display: flex;
  flex-direction: column;
}

.blog-form__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.blog-form__scroll {
  flex: 1;
  overflow-y: auto;
}

.blog-form__actions {
  flex-wrap: wrap;
  gap: 8px;
}

.blog-form__section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 16px;
}

.blog-form__heading {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.blog-form__ai-tag {
  align-self: flex-start;
}

.blog-form__cover {
  img,
  .blog-form__cover-empty {
    width: 100%;
    aspect-ratio: 16 / 9;
    border-radius: var(--n-radius);
    border: 1px solid var(--n-line);
  }

  img {
    object-fit: cover;
  }
}

.blog-form__cover-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  background: var(--n-tile);
  color: var(--n-ink-3);
  font-size: 13px;
}

.blog-form__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
</style>
