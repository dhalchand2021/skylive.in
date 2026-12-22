<script setup lang="ts">
import { computed } from 'vue'
import type { Api } from '../api'
import { format, t } from '../i18n'
import type { SettingsView } from '../types'

// What is sent, and to whom. Nothing is sent before this is accepted for
// everyone who would receive data (the backend refuses a request until then).
const props = defineProps<{ api: Pick<Api, 'acceptConsent'>; view: SettingsView }>()
const emit = defineEmits<{ accepted: [SettingsView] }>()
const who = computed(() => props.view.recipients.join(', '))

async function accept() {
  emit('accepted', await props.api.acceptConsent())
}
</script>

<template>
  <section class="share" data-testid="share">
    <h2>{{ t('share.title') }}</h2>
    <ul>
      <li>{{ t('share.sends.screen') }}</li>
      <li>{{ t('share.sends.request') }}</li>
    </ul>
    <p>
      <strong>{{ t('share.to') }}:</strong>
      {{ view.recipients.length ? who : t('share.none') }}
    </p>
    <p v-if="!view.recipients.length" class="muted">{{ t('share.sends.local') }}</p>
    <p class="muted">{{ t('share.private') }} {{ t('share.stop') }}</p>
    <p v-if="view.consent_covered && view.recipients.length" class="muted" data-testid="accepted">
      {{ format('share.accepted', { who }) }}
    </p>
    <button v-else-if="!view.consent_covered" type="button" data-testid="accept" @click="accept">{{ t('share.accept') }}</button>
  </section>
</template>
