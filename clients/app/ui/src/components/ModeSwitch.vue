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
  <section>
    <h2 id="mode-label">{{ t('mode.label') }}</h2>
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
        {{ t('mode.' + m) }}
        <small>{{ gated.includes(m) ? t('mode.' + m + '.locked') : t('mode.' + m + '.hint') }}</small>
      </button>
    </div>
  </section>
</template>
