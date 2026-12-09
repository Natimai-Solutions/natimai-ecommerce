<template>
  <q-dialog :model-value="modelValue" @update:model-value="emit('update:modelValue', $event)">
    <q-card class="app-dialog return-dialog" data-testid="return-dialog">
      <q-card-section class="app-dialog__head">
        <h2 class="app-dialog__title">
          {{ created ? $t('returns.done_title') : $t('returns.dialog_title') }}
        </h2>
        <p v-if="!created" class="app-dialog__text">
          {{ $t('returns.dialog_intro', { ref: orderReference }) }}
        </p>
      </q-card-section>

      <!-- Confirmation -->
      <template v-if="created">
        <q-card-section class="q-pt-none" data-testid="return-done">
          <p class="return-dialog__done">
            <q-icon name="ph:check-circle" size="22px" class="return-dialog__done-icon" />
            <span>
              {{ $t('returns.done_text', { number: created.number }) }}
            </span>
          </p>
          <p class="font-mono return-dialog__number" data-testid="return-number">
            {{ created.number }}
          </p>
          <AppNotice v-if="photoError" dense tone="warning" data-testid="return-photo-error">
            {{ photoError }}
          </AppNotice>
          <AppNotice v-else-if="photosRetried" dense tone="success" data-testid="return-photo-sent">
            {{ $t('returns.photos_sent') }}
          </AppNotice>
          <!-- A photo was refused: the request exists, its photos can still come. -->
          <div
            v-if="canRetryPhotos"
            class="return-form__group q-mt-md"
            data-testid="return-photo-retry"
          >
            <p class="return-form__note">{{ $t('returns.photos_retry_hint') }}</p>
            <q-file
              v-model="photos"
              outlined
              dense
              multiple
              :counter="(photos?.length ?? 0) > 0"
              :accept="PHOTO_ACCEPT"
              :max-files="photosLeft"
              :max-file-size="MAX_PHOTO_BYTES"
              :label="$t('returns.photos')"
              data-testid="return-photos-retry"
              @rejected="onPhotosRejected"
            >
              <template #prepend><q-icon name="ph:camera" /></template>
            </q-file>
            <q-btn
              unelevated
              no-caps
              color="primary"
              class="self-start"
              :label="$t('returns.photos_retry')"
              :loading="sending"
              :disable="sending || !photos?.length"
              data-testid="return-photo-retry-submit"
              @click="retryPhotos"
            />
          </div>
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn
            flat
            no-caps
            :label="$t('returns.see_returns')"
            :to="{ name: 'account', query: { tab: 'returns' } }"
          />
          <q-btn v-close-popup unelevated no-caps color="primary" :label="$t('common.close')" />
        </q-card-actions>
      </template>

      <q-card-section v-else-if="loading" aria-busy="true" class="q-pt-none">
        <q-skeleton type="text" width="60%" />
        <q-skeleton type="text" width="80%" />
        <q-skeleton type="rect" height="80px" class="q-mt-sm" />
      </q-card-section>

      <q-card-section v-else-if="!eligibility" class="q-pt-none">
        <AppNotice tone="error">{{ loadError ?? $t('returns.eligibility_failed') }}</AppNotice>
      </q-card-section>

      <q-form v-else novalidate @submit.prevent="submit">
        <q-card-section class="q-pt-none return-form">
          <!-- Reason -->
          <fieldset class="return-form__group">
            <legend class="return-form__legend">{{ $t('returns.reason_label') }}</legend>
            <div class="return-reasons" role="radiogroup">
              <label
                v-for="option in reasonOptions"
                :key="option.code"
                class="return-reason"
                :class="{
                  'return-reason--active': reason === option.code,
                  'return-reason--disabled': !option.open,
                }"
                :data-testid="`return-reason-${option.code}`"
              >
                <input
                  v-model="reason"
                  type="radio"
                  name="return-reason"
                  :value="option.code"
                  :disabled="!option.open"
                  class="return-reason__input"
                />
                <span class="return-reason__body">
                  <span class="return-reason__title">{{
                    $t(`returns.reason.${option.code}`)
                  }}</span>
                  <span class="return-reason__hint">
                    {{ $t(`returns.reason_hint.${option.code}`) }}
                  </span>
                  <span
                    v-if="option.code === 'withdrawal' && option.open && deadline"
                    class="return-reason__hint"
                    data-testid="return-deadline"
                  >
                    {{ $t('returns.deadline', { date: deadline }) }}
                  </span>
                  <span
                    v-if="option.refusalKey"
                    class="return-reason__refusal"
                    :data-testid="`return-reason-refusal-${option.code}`"
                  >
                    {{ $t(option.refusalKey) }}
                  </span>
                </span>
              </label>
            </div>
          </fieldset>

          <!-- Lines -->
          <fieldset v-if="reason" class="return-form__group">
            <legend class="return-form__legend">{{ $t('returns.lines_label') }}</legend>
            <ul class="return-lines" data-testid="return-lines">
              <li
                v-for="line in eligibility.lines"
                :key="line.order_line_id"
                class="return-line"
                :data-testid="`return-line-${line.order_line_id}`"
              >
                <ProductImage
                  :src="line.image_url ?? null"
                  alt=""
                  glyph-size="20px"
                  class="return-line__media"
                />
                <div class="return-line__main">
                  <span class="return-line__name">{{ line.product_name }}</span>
                  <span v-if="lineRefusal(line)" class="return-line__refusal">
                    {{ $t(lineRefusal(line)!) }}
                  </span>
                  <template v-else>
                    <span class="return-line__meta">
                      {{
                        $t(
                          'returns.line_available',
                          { n: maxFor(line), total: line.quantity },
                          maxFor(line),
                        )
                      }}
                    </span>
                  </template>
                  <span
                    v-if="line.already_returned > 0 && maxFor(line) > 0"
                    class="return-line__meta"
                  >
                    {{ $t('returns.already_returned', { n: line.already_returned }) }}
                  </span>
                  <span v-if="reason === 'defect' && line.warranty_until" class="return-line__meta">
                    {{ $t('returns.warranty_until', { date: formatDate(line.warranty_until) }) }}
                  </span>
                </div>
                <div v-if="maxFor(line) > 0" class="return-line__qty">
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:minus"
                    :disable="quantityOf(line) <= 0"
                    :aria-label="$t('returns.decrease', { name: line.product_name })"
                    :data-testid="`return-qty-minus-${line.order_line_id}`"
                    @click="setQuantity(line, quantityOf(line) - 1)"
                  />
                  <span
                    class="font-mono return-line__count"
                    role="status"
                    :aria-label="$t('returns.quantity_of', { name: line.product_name })"
                    :data-testid="`return-qty-${line.order_line_id}`"
                    >{{ quantityOf(line) }}</span
                  >
                  <q-btn
                    flat
                    round
                    dense
                    icon="ph:plus"
                    :disable="quantityOf(line) >= maxFor(line)"
                    :aria-label="$t('returns.increase', { name: line.product_name })"
                    :data-testid="`return-qty-plus-${line.order_line_id}`"
                    @click="setQuantity(line, quantityOf(line) + 1)"
                  />
                </div>
              </li>
            </ul>
          </fieldset>

          <template v-if="reason">
            <q-input
              v-model="comment"
              type="textarea"
              :label="$t('returns.comment')"
              :hint="$t('returns.comment_hint')"
              outlined
              dense
              autogrow
              :maxlength="COMMENT_MAX"
              data-testid="return-comment"
            />

            <q-file
              v-if="photosAllowed"
              v-model="photos"
              outlined
              dense
              multiple
              append
              :counter="(photos?.length ?? 0) > 0"
              :accept="PHOTO_ACCEPT"
              :max-files="eligibility.max_photos"
              :max-file-size="MAX_PHOTO_BYTES"
              :label="$t('returns.photos')"
              :hint="$t('returns.photos_hint', { n: eligibility.max_photos })"
              data-testid="return-photos"
              @rejected="onPhotosRejected"
            >
              <template #prepend><q-icon name="ph:camera" /></template>
            </q-file>

            <div v-if="eligibility.needs_iban" class="return-form__group" data-testid="return-iban">
              <p class="return-form__legend">{{ $t('returns.iban_title') }}</p>
              <p class="return-form__note">{{ $t('returns.iban_text') }}</p>
              <q-input
                v-model="iban"
                :label="$t('returns.iban')"
                outlined
                dense
                autocomplete="off"
                spellcheck="false"
                maxlength="60"
                class="font-mono"
                :error="ibanTouched && !ibanValid"
                :error-message="$t('returns.iban_invalid')"
                data-testid="return-iban-input"
                @blur="ibanTouched = true"
              />
              <q-input
                v-model="ibanHolder"
                :label="$t('returns.iban_holder')"
                outlined
                dense
                autocomplete="name"
                :maxlength="HOLDER_MAX"
                data-testid="return-iban-holder"
              />
            </div>

            <div
              v-if="reason === 'withdrawal'"
              class="return-form__group return-declaration"
              data-testid="return-declaration"
            >
              <p class="return-form__legend">{{ $t('returns.declaration_title') }}</p>
              <!-- The legal sentence, in the order's language: kept with the request. -->
              <blockquote class="return-declaration__text">
                {{ eligibility.declaration_text }}
              </blockquote>
              <p class="return-form__note">{{ $t('returns.declaration_note') }}</p>
              <q-checkbox
                v-model="declarationAck"
                :label="$t('returns.declaration_ack')"
                data-testid="return-declaration-ack"
              />
            </div>

            <AppNotice dense tone="info" icon="ph:truck" data-testid="return-shipping-notice">
              {{
                shippingPaidBy(reason) === 'customer'
                  ? $t('returns.shipping_customer')
                  : $t('returns.shipping_shop')
              }}
            </AppNotice>
          </template>
          <!-- Next to the submit button, where the customer is looking. -->
          <AppNotice v-if="error" dense tone="error" data-testid="return-error">
            {{ error }}
          </AppNotice>
        </q-card-section>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn v-close-popup flat no-caps :label="$t('common.cancel')" />
          <q-btn
            type="submit"
            unelevated
            no-caps
            color="primary"
            :label="$t('returns.submit')"
            :loading="sending"
            :disable="sending || !reason"
            data-testid="return-submit"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { formatDate } from '@app/utils';

import AppNotice from '@app/ui/AppNotice.vue';
import ProductImage from '@/components/ProductImage.vue';
import {
  createReturnRequest,
  getReturnEligibility,
  uploadReturnPhoto,
  type ReturnDetail,
  type ReturnEligibility,
  type ReturnEligibilityLine,
  type ReturnReason,
} from '@/api/returns';
import { apiErrorCode, apiErrorMessage } from '@/utils/errors';
import {
  RETURN_REASONS,
  ibanLooksValid,
  lineMax,
  lineRefusalKey,
  normalizeIban,
  reasonOpen,
  reasonRefusalKey,
  requestedLines,
  shippingPaidBy,
} from '@/utils/returns';

/**
 * « Retourner un article »: one form for the three reasons (withdrawal,
 * defect, delivery error). The server's eligibility drives what is offered;
 * it checks everything again on submit. Photos go once the request exists.
 */
const props = defineProps<{
  modelValue: boolean;
  orderId: string;
  orderReference: string;
}>();
const emit = defineEmits<{
  'update:modelValue': [open: boolean];
  created: [detail: ReturnDetail];
}>();

const { t } = useI18n();

/** Same cap as the messaging attachments the server reuses (5 MB). */
const MAX_PHOTO_MB = 5;
const MAX_PHOTO_BYTES = MAX_PHOTO_MB * 1024 * 1024;
/** The types the server takes (it reads the bytes; it refuses GIF, SVG…). */
const PHOTO_ACCEPT =
  'image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif,application/pdf';
/** The server's bounds (`COMMENT_MAX`, `HOLDER_MAX` of the returns models). */
const COMMENT_MAX = 2000;
const HOLDER_MAX = 140;
/** Refusals after which the form's bounds are stale: reload them. */
const STALE_CODES = new Set(['return.refused', 'return.line_refused']);

const loading = ref(false);
const loadError = ref<string | null>(null);
const eligibility = ref<ReturnEligibility | null>(null);
const reason = ref<ReturnReason | null>(null);
const quantities = ref<Record<string, number>>({});
const comment = ref('');
const photos = ref<File[] | null>(null);
const iban = ref('');
const ibanHolder = ref('');
const ibanTouched = ref(false);
const declarationAck = ref(false);
const sending = ref(false);
const error = ref<string | null>(null);
const created = ref<ReturnDetail | null>(null);
const photoError = ref<string | null>(null);
const photosRetried = ref(false);

function reset() {
  eligibility.value = null;
  loadError.value = null;
  reason.value = null;
  quantities.value = {};
  comment.value = '';
  photos.value = null;
  iban.value = '';
  ibanHolder.value = '';
  ibanTouched.value = false;
  declarationAck.value = false;
  error.value = null;
  created.value = null;
  photoError.value = null;
  photosRetried.value = false;
}

async function load() {
  reset();
  loading.value = true;
  try {
    const data = await getReturnEligibility(props.orderId);
    eligibility.value = data;
    // A single open reason is chosen for the customer.
    if (data.reasons.length === 1) reason.value = data.reasons[0] as ReturnReason;
  } catch (err) {
    loadError.value = apiErrorMessage(err) ?? t('returns.eligibility_failed');
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) void load();
  },
  { immediate: true },
);

const reasonOptions = computed(() => {
  const data = eligibility.value;
  if (!data) return [];
  return RETURN_REASONS.map((code) => ({
    code,
    open: reasonOpen(data, code),
    refusalKey: reasonRefusalKey(data, code),
  }));
});

const deadline = computed(() =>
  eligibility.value?.withdrawal_deadline ? formatDate(eligibility.value.withdrawal_deadline) : null,
);

const photosAllowed = computed(
  () => !!reason.value && !!eligibility.value?.photo_reasons.includes(reason.value),
);

// Another reason, other bounds: quantities follow.
watch(reason, () => {
  const data = eligibility.value;
  if (!data) return;
  const next: Record<string, number> = {};
  for (const line of data.lines) {
    const max = lineMax(line, reason.value);
    const current = quantities.value[line.order_line_id] ?? 0;
    // One line only: preselect what can go back.
    next[line.order_line_id] = data.lines.length === 1 ? max : Math.min(current, max);
  }
  quantities.value = next;
  error.value = null;
});

function maxFor(line: ReturnEligibilityLine): number {
  return lineMax(line, reason.value);
}

function lineRefusal(line: ReturnEligibilityLine): string | null {
  return lineRefusalKey(line, reason.value);
}

function quantityOf(line: ReturnEligibilityLine): number {
  return quantities.value[line.order_line_id] ?? 0;
}

function setQuantity(line: ReturnEligibilityLine, value: number) {
  quantities.value = {
    ...quantities.value,
    [line.order_line_id]: Math.min(Math.max(value, 0), maxFor(line)),
  };
}

const ibanValid = computed(() => ibanLooksValid(iban.value));

function onPhotosRejected() {
  error.value = t('returns.photos_rejected', {
    n: eligibility.value?.max_photos ?? 0,
    mb: MAX_PHOTO_MB,
  });
}

/** What keeps the form from being sent, or null. */
function validationError(): string | null {
  const data = eligibility.value;
  if (!data || !reason.value) return t('returns.choose_reason');
  if (requestedLines(data.lines, quantities.value, reason.value).length === 0)
    return t('returns.no_lines');
  if (data.needs_iban) {
    if (!ibanValid.value) {
      ibanTouched.value = true;
      return t('returns.iban_invalid');
    }
    if (!ibanHolder.value.trim()) return t('returns.holder_missing');
  }
  if (reason.value === 'withdrawal' && !declarationAck.value)
    return t('returns.declaration_missing');
  if (photosAllowed.value && (photos.value?.length ?? 0) > data.max_photos)
    return t('returns.photos_too_many', { n: data.max_photos });
  return null;
}

/** Send the chosen photos one by one; the ones not sent (from the first
 * refused) stay chosen, for another try from the confirmation step. */
async function uploadPhotos(detail: ReturnDetail): Promise<ReturnDetail> {
  let current = detail;
  const files = [...(photos.value ?? [])];
  photoError.value = null;
  for (const [index, file] of files.entries()) {
    try {
      current = await uploadReturnPhoto(detail.id, file);
    } catch (err) {
      // The request exists: say which part failed, keep the rest.
      photoError.value = t('returns.photos_failed', {
        error: apiErrorMessage(err) ?? t('returns.photo_failed_generic'),
      });
      photos.value = files.slice(index);
      return current;
    }
  }
  photos.value = null;
  return current;
}

const photosLeft = computed(() =>
  created.value
    ? Math.max(0, (eligibility.value?.max_photos ?? 0) - (created.value.photos?.length ?? 0))
    : 0,
);

/** A photo was refused and the return still takes some. */
const canRetryPhotos = computed(
  () => !!created.value?.can_add_photos && !!photoError.value && photosLeft.value > 0,
);

async function retryPhotos() {
  if (!created.value) return;
  sending.value = true;
  try {
    created.value = await uploadPhotos(created.value);
    photosRetried.value = !photoError.value;
  } finally {
    sending.value = false;
  }
}

/** The server refused on what changed since the form opened (another
 * request, the deadline): fetch the bounds again and clamp the form. */
async function refreshEligibility() {
  try {
    const data = await getReturnEligibility(props.orderId);
    eligibility.value = data;
    if (reason.value && !reasonOpen(data, reason.value)) {
      reason.value = null;
      quantities.value = {};
      return;
    }
    const next: Record<string, number> = {};
    for (const line of data.lines) {
      next[line.order_line_id] = Math.min(
        quantities.value[line.order_line_id] ?? 0,
        lineMax(line, reason.value),
      );
    }
    quantities.value = next;
  } catch {
    // Keep the form as it is: the error already shown stands.
  }
}

async function submit() {
  error.value = validationError();
  if (error.value || !eligibility.value || !reason.value) return;
  sending.value = true;
  try {
    const detail = await createReturnRequest(props.orderId, {
      reason: reason.value,
      lines: requestedLines(eligibility.value.lines, quantities.value, reason.value),
      comment: comment.value.trim() || null,
      iban: eligibility.value.needs_iban ? normalizeIban(iban.value) : null,
      iban_holder: eligibility.value.needs_iban ? ibanHolder.value.trim() : null,
    });
    const withPhotos = photosAllowed.value ? await uploadPhotos(detail) : detail;
    created.value = withPhotos;
    emit('created', withPhotos);
  } catch (err) {
    const message = apiErrorMessage(err) ?? t('returns.submit_failed');
    const code = apiErrorCode(err);
    if (code && STALE_CODES.has(code)) {
      await refreshEligibility();
      // After the reason watcher, which clears the error on a change.
      await nextTick();
      error.value = `${message} ${t('returns.eligibility_changed')}`;
    } else {
      error.value = message;
    }
  } finally {
    sending.value = false;
  }
}
</script>

<style scoped lang="scss">
.return-dialog {
  width: 640px;
  max-width: 100%;
}

.return-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.return-form__group {
  margin: 0;
  padding: 0;
  border: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.return-form__legend {
  margin: 0 0 4px;
  padding: 0;
  font-weight: 600;
}

.return-form__note {
  margin: 0;
  font-size: 13px;
  color: var(--n-ink-2);
}

.return-reasons {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.return-reason {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--n-line-2);
  border-radius: var(--n-radius, 8px);
  cursor: pointer;

  &--active {
    border-color: var(--n-accent);
  }

  &--disabled {
    cursor: not-allowed;
    opacity: 0.7;
  }
}

.return-reason__input {
  margin-top: 4px;
  accent-color: var(--n-accent);
}

.return-reason__body {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.return-reason__title {
  font-weight: 500;
}

.return-reason__hint {
  font-size: 13px;
  color: var(--n-ink-2);
}

.return-reason__refusal,
.return-line__refusal {
  font-size: 13px;
  color: var(--n-ink-3);
}

.return-lines {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.return-line {
  display: flex;
  align-items: center;
  gap: 12px;
}

.return-line__media {
  flex-shrink: 0;
  width: 48px;
}

.return-line__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.return-line__name {
  font-weight: 500;
}

.return-line__meta {
  font-size: 13px;
  color: var(--n-ink-2);
}

.return-line__qty {
  display: flex;
  align-items: center;
  gap: 4px;
}

.return-line__count {
  min-width: 24px;
  text-align: center;
}

.return-declaration__text {
  margin: 0;
  padding: 10px 12px;
  border-left: 3px solid var(--n-line-2);
  white-space: pre-line;
}

.return-dialog__done {
  margin: 0;
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.return-dialog__done-icon {
  flex-shrink: 0;
  color: var(--n-ok, var(--n-accent));
}

.return-dialog__number {
  margin: 12px 0;
  font-size: 1.2rem;
  font-weight: 600;
}
</style>
