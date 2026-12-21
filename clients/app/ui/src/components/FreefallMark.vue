<script setup lang="ts">
import type { CompanionState } from '../types'

withDefaults(defineProps<{ state?: CompanionState; size?: number }>(), {
  state: 'idle',
  size: 22,
})
</script>

<template>
  <svg
    class="ff-mark"
    :class="'ff-mark-' + state"
    :width="size"
    :height="size"
    viewBox="0 0 32 32"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ff-drop"
      d="M5.5 5.5L23.2 10.6C27.2 11.8 29.4 16 28.1 20C26.9 24 22.7 26.2 18.7 25C15.1 23.9 12.6 21 11.4 17.4L5.5 5.5Z"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linejoin="round"
    />
    <ellipse
      class="ff-shine"
      cx="16.2"
      cy="14.5"
      rx="3.4"
      ry="2.1"
      transform="rotate(-24 16.2 14.5)"
    />
    <g v-if="state === 'paused'" class="ff-glyph">
      <rect x="15.8" y="13.5" width="2.4" height="7" rx="1.1" />
      <rect x="20" y="13.5" width="2.4" height="7" rx="1.1" />
    </g>
    <g v-else-if="state === 'error'" class="ff-glyph">
      <rect x="18" y="12.8" width="2.4" height="5.2" rx="1.1" />
      <circle cx="19.2" cy="20.4" r="1.3" />
    </g>
    <path
      v-else-if="state === 'done'"
      class="ff-check"
      d="M15.4 17.5L18.1 20.1L22.8 14.8"
      stroke-width="2.2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>
</template>
