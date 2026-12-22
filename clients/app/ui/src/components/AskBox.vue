<script setup lang="ts">
import { ref } from 'vue'
import { t } from '../i18n'

defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ submit: [string] }>()
const text = ref('')

function send() {
  const v = text.value.trim()
  if (!v) return
  emit('submit', v)
  text.value = ''
}
</script>

<template>
  <form class="ask" @submit.prevent="send">
    <input v-model="text" type="text" maxlength="4000" :placeholder="t('ask.placeholder')" :aria-label="t('ask.placeholder')" />
    <button type="submit" :disabled="disabled || !text.trim()">{{ t('ask.send') }}</button>
  </form>
</template>
