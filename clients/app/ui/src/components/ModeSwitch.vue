<script setup lang="ts">
import { t } from '../i18n'
import type { ModeName } from '../types'

const props = defineProps<{ modes: ModeName[]; gated: ModeName[]; modelValue: ModeName }>()
const emit = defineEmits<{ 'update:modelValue': [ModeName] }>()

function pick(m: ModeName) {
  if (!props.gated.includes(m)) emit('update:modelValue', m)
}
</script>

<template>
  <section class="mode-section">
    <h2 id="mode-label" class="sr-only">{{ t('mode.label') }}</h2>
    <div class="modes" role="radiogroup" aria-labelledby="mode-label">
      <button
        v-for="m in modes"
        :key="m"
        type="button"
        class="mode"
        role="radio"
        :data-mode="m"
        :aria-checked="modelValue === m"
        :disabled="gated.includes(m)"
        @click="pick(m)"
      >
        <span class="mode-name">{{ t('mode.' + m) }}</span>
        <small v-if="gated.includes(m)" class="sr-only">{{ t('mode.' + m + '.locked') }}</small>
      </button>
    </div>
    <p class="mode-hint">{{ t('mode.' + modelValue + '.hint') }}</p>
  </section>
</template>
