<template>
  <q-btn
    v-if="shop.isOn('messaging')"
    :flat="!primary"
    :unelevated="primary"
    no-caps
    color="primary"
    icon="ph:chat-circle-text"
    :label="label"
    :to="target"
    :class="primary ? 'ask-button--primary' : 'ask-button'"
    data-testid="ask-button"
  />
  <q-btn
    v-else-if="primary && fallback?.kind === 'mail'"
    unelevated
    no-caps
    color="primary"
    icon="ph:envelope-simple"
    :label="label"
    :href="fallback.href"
    class="ask-button--primary"
    data-testid="ask-button-mail"
  />
  <q-btn
    v-else-if="primary && fallback?.kind === 'phone'"
    unelevated
    no-caps
    color="primary"
    icon="ph:phone"
    :label="$t('contact.call_us', { phone: fallback.phone })"
    :href="fallback.href"
    class="ask-button--primary"
    data-testid="ask-button-phone"
  />
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue';

import { useAuthStore } from '@/stores/auth';
import { useLegalEntityStore } from '@/stores/legalEntity';
import { useShopModulesStore } from '@/stores/shopModules';
import { shopContactLink } from '@/utils/shopContact';

/**
 * « A question? »: opens a pre-filled request about what the page shows —
 * the customer's messages (topic and attachment set), or the public contact
 * page for a visitor (topic and subject set). Chantier accueil et
 * messagerie, lot MSG3.
 *
 * With messaging off, the page's main action (``primary``: an article on
 * quote where quotes are off too) falls back to an e-mail to the shop's
 * contact address, else a call to its contact phone (``shopContactLink``),
 * so the page keeps a way to reach the shop; the secondary « A question? »
 * link is simply left out. With neither, nothing: the admin's setup
 * checklist warns about it.
 */
const props = defineProps<{
  label: string;
  topic: string;
  contextType?: 'order' | 'product' | 'group_request';
  contextId?: string;
  /** Subject for a visitor's request (the product's name…). */
  subject?: string;
  /** The page's main action (« Contact us » where a quote is not offered). */
  primary?: boolean;
}>();

const auth = useAuthStore();
const shop = useShopModulesStore();
const legal = useLegalEntityStore();

const fallback = computed(() =>
  shopContactLink(legal.entity.contactEmail, legal.entity.contactPhone, props.subject),
);

onMounted(() => {
  if (props.primary && !shop.isOn('messaging')) void legal.load();
});

const target = computed(() =>
  auth.isAuthenticated
    ? {
        name: 'account',
        query: {
          tab: 'messages',
          new: '1',
          topic: props.topic,
          ...(props.subject ? { subject: props.subject } : {}),
          ...(props.contextType && props.contextId
            ? { context_type: props.contextType, context_id: props.contextId }
            : {}),
        },
      }
    : {
        name: 'contact',
        query: { topic: props.topic, ...(props.subject ? { subject: props.subject } : {}) },
      },
);
</script>

<style scoped lang="scss">
.ask-button {
  padding-left: 0;
  padding-right: 0;
}
</style>
