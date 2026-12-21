<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Api } from '../api'
import { asAppError } from '../api'
import { format, t } from '../i18n'
import type { SettingsView } from '../types'

// Hold to talk. The microphone opens on press and closes on release (the
// backend does both); the global shortcut does the same where the OS allows it.
const props = defineProps<{ api: Pick<Api, 'pttPress' | 'pttRelease'>; view: SettingsView | null }>()
const emit = defineEmits<{ error: [string, string | null] }>()
const held = ref(false)

const hint = computed(() => {
  const v = props.view
  if (!v) return ''
  if (v.hotkey.state === 'wayland') return t('talk.wayland')
  if (v.hotkey.state === 'failed') return format('talk.failed', { detail: v.hotkey.detail })
  return format('talk.hint.global', { key: v.talk_display })
})

const shortcut = computed(() => props.view?.talk_display || '')

async function down() {
  if (held.value) return
  held.value = true
  try {
    await props.api.pttPress()
  } catch (e) {
    held.value = false
    const err = asAppError(e)
    emit('error', 'error.' + err.code, err.detail)
  }
}
async function up() {
  if (!held.value) return
  held.value = false
  await props.api.pttRelease()
}
</script>

<template>
  <div class="talk">
    <button
      type="button"
      class="talkbtn"
      :class="{ held }"
      data-testid="talk"
      @pointerdown.prevent="down"
      @pointerup="up"
      @pointerleave="up"
      @keydown.space.prevent="down"
      @keyup.space.prevent="up"
    >
      <span class="mic-ring" aria-hidden="true">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="9" y="2" width="6" height="12" rx="3" />
          <path d="M5 10a7 7 0 0 0 14 0" />
          <line x1="12" y1="17" x2="12" y2="21" />
          <line x1="9" y1="21" x2="15" y2="21" />
        </svg>
      </span>
      <span class="talk-label">{{ held ? t('talk.listening') : t('talk.button') }}</span>
      <kbd v-if="shortcut" class="kbd">{{ shortcut }}</kbd>
    </button>
    <p class="muted talk-hint" data-testid="talk-hint">{{ hint }}</p>
  </div>
</template>
