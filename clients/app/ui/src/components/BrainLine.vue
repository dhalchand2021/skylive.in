<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import type { BrainStatus } from '../types'

const props = defineProps<{ status: BrainStatus }>()
const emit = defineEmits<{ retry: [] }>()
const key = computed(() =>
  props.status.state === 'disconnected' ? 'brain.disconnected' : 'brain.' + props.status.state,
)
const ok = computed(() => props.status.state === 'connected' || props.status.state === 'started')
const bad = computed(() => props.status.state === 'disconnected')
</script>

<template>
  <div class="status" role="status">
    <span><span class="dot" :class="{ ok, bad }"></span>{{ t(key) }}</span>
    <button v-if="bad" type="button" @click="emit('retry')">{{ t('brain.retry') }}</button>
  </div>
  <p v-if="status.state === 'disconnected'" class="error"><small>{{ status.detail }}</small></p>
</template>
