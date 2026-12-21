<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import type { Api } from '../api'
import { asAppError } from '../api'
import { format, t } from '../i18n'
import type { ChatgptSignIn, OnboardingStepName, OnboardingView, PermissionRow, SettingsView, TaskInfo } from '../types'
import FreefallMark from './FreefallMark.vue'
import KeysPanel from './KeysPanel.vue'
import ShareView from './ShareView.vue'

// First run: Agent, What is sent, Permissions, Voice, Practice, Done. The
// backend holds the order and the gates (the disclosure and the permissions
// page cannot be skipped); this view only shows them.
type OnbApi = Pick<
  Api,
  | 'onboarding' | 'settingsSet' | 'acceptConsent' | 'keyStatus' | 'keySet' | 'keyRemove' | 'chatgptCheck'
  | 'permissionsCheck' | 'ask' | 'onTask'
>
const props = defineProps<{ api: OnbApi; view: SettingsView }>()
const emit = defineEmits<{ settings: [SettingsView]; finished: [] }>()

const STEPS: OnboardingStepName[] = ['agent', 'share', 'permissions', 'voice', 'practice', 'done']
const flow = ref<OnboardingView | null>(null)
const chatgpt = ref<ChatgptSignIn | null>(null)
const perms = ref<PermissionRow[]>([])
const practice = ref<TaskInfo | null>(null)
const practiceError = ref('')
let stopTasks: (() => void) | undefined

const step = computed(() => flow.value?.flow.step ?? 'agent')
const number = computed(() => Math.min(STEPS.indexOf(step.value) + 1, STEPS.length))
const provider = computed(() => props.view.settings.provider)

async function act(a: 'state' | 'next' | 'back' | 'skip') {
  flow.value = await props.api.onboarding(a)
  if (flow.value.flow.finished) emit('finished')
  if (flow.value.flow.step === 'permissions') await loadPerms()
}
async function loadPerms() {
  perms.value = await props.api.permissionsCheck()
}
async function pick(id: string) {
  if (id === 'chatgpt') {
    chatgpt.value = await props.api.chatgptCheck()
    if (chatgpt.value !== 'chatgpt') return
  }
  emit('settings', await props.api.settingsSet({ provider: id, model: '' }))
}
async function accepted(v: SettingsView) {
  emit('settings', v)
  await act('state')
}
async function runPractice() {
  practiceError.value = ''
  practice.value = null
  try {
    await props.api.ask('show me a dry run', 'dry-run', null)
  } catch (e) {
    const err = asAppError(e)
    practiceError.value = t('error.' + err.code) + (err.detail ? ` ${err.detail}` : '')
  }
}
const planned = computed(() => practice.value?.lines.filter((l) => / ok=true/.test(l)).length ?? 0)

onMounted(async () => {
  stopTasks = await props.api.onTask((task) => {
    if (step.value === 'practice') practice.value = task
  })
  await act('state')
})
onBeforeUnmount(() => stopTasks?.())
</script>

<template>
  <section v-if="flow" class="onboarding" data-testid="onboarding">
    <div class="onb-hero" data-tauri-drag-region aria-hidden="true">
      <div class="onb-chips" data-tauri-drag-region>
        <span class="onb-chip chip-1">Local</span>
        <span class="onb-chip chip-2">OpenRouter</span>
        <span class="onb-chip chip-3">Anthropic</span>
        <span class="onb-chip chip-4">OpenAI</span>
        <span class="onb-chip chip-5">Gemini</span>
      </div>
      <div class="onb-mark">
        <FreefallMark :size="44" />
      </div>
    </div>
    <div class="onb-body">
      <div class="onb-progress">
        <ol class="pills" aria-label="Setup steps">
          <li v-for="(s, i) in STEPS" :key="s" :class="{ on: s === step, seen: flow.flow.seen.includes(s) }">
            <span class="sr-only">{{ i + 1 }} {{ t('onb.' + s) }}</span>
          </li>
        </ol>
        <p class="muted onb-step-text" data-testid="onb-step">{{ format('onb.step', { n: number, total: STEPS.length }) }}: {{ t('onb.' + step) }}</p>
      </div>
      <h1 class="sr-only">{{ t('onb.title') }}</h1>

    <div v-if="step === 'agent'" data-testid="page-agent">
      <h2>{{ t('onb.agent.title') }}</h2>
      <p class="muted">{{ t('onb.agent.sub') }}</p>
      <div class="providers" role="radiogroup">
        <button
          v-for="p in view.providers"
          :key="p.id"
          type="button"
          class="mode"
          role="radio"
          :data-provider="p.id"
          :aria-checked="provider === p.id"
          @click="pick(p.id)"
        >
          {{ p.name }}
          <small>{{ t('provider.' + p.id + '.hint') }}</small>
        </button>
      </div>
      <p v-if="provider === 'demo'" class="muted">{{ t('models.demo.notice') }}</p>
      <KeysPanel v-if="view.providers.find((p) => p.id === provider)?.key_account" :api="api" />
      <p v-if="chatgpt" data-testid="chatgpt-status">{{ t('chatgpt.' + chatgpt) }}</p>
      <p v-if="provider === 'chatgpt'" class="muted">{{ t('chatgpt.explainer') }}</p>
    </div>

    <ShareView v-else-if="step === 'share'" :api="api" :view="view" @accepted="accepted" />

    <div v-else-if="step === 'permissions'" data-testid="page-permissions">
      <h2>{{ t('onb.permissions.title') }}</h2>
      <p class="muted">{{ t('onb.permissions.sub') }}</p>
      <ul class="perms">
        <li v-for="r in perms" :key="r.id" :class="'perm-' + r.state" :data-perm="r.id">
          <strong>{{ t('perm.' + r.id + '.title') }}</strong>
          <span>{{ t('perm.' + r.id + '.' + r.state) }}</span>
        </li>
      </ul>
      <button type="button" @click="loadPerms">{{ t('recheck') }}</button>
    </div>

    <div v-else-if="step === 'voice'" data-testid="page-voice">
      <h2>{{ t('onb.voice.title') }}</h2>
      <p class="muted">{{ t('onb.voice.sub') }}</p>
      <p>
        {{ view.hotkey.state === 'global' ? format('talk.hint.global', { key: view.talk_display }) : view.hotkey.state === 'wayland' ? t('talk.wayland') : format('talk.failed', { detail: view.hotkey.detail }) }}
      </p>
      <p class="muted">{{ view.voice_local ? t('stt.local.note') : t('stt.cloud.note') }}</p>
    </div>

    <div v-else-if="step === 'practice'" data-testid="page-practice">
      <h2>{{ t('onb.practice.title') }}</h2>
      <p class="muted">{{ t('onb.practice.sub') }}</p>
      <button type="button" data-testid="practice-run" :disabled="!flow.may_send || practice?.state === 'running'" @click="runPractice">
        {{ practice ? t('onb.practice.again') : t('onb.practice.run') }}
      </button>
      <p v-if="practice?.state === 'running'">{{ t('onb.practice.running') }}</p>
      <p v-else-if="practice?.state === 'done'" data-testid="practice-result">{{ format('onb.practice.result', { n: planned }) }}</p>
      <p v-else-if="practice?.state === 'failed' || practiceError" class="error">{{ t('onb.practice.failed') }} <small>{{ practice?.error ?? practiceError }}</small></p>
    </div>

    <div v-else data-testid="page-done">
      <h2>{{ t('onb.done.title') }}</h2>
      <p>{{ t('onb.done.sub') }}</p>
    </div>

      <p v-if="step === 'share' && !flow.can_continue" class="muted">{{ t('onb.locked') }}</p>
      <div class="nav">
        <button v-if="flow.can_back" type="button" class="btn-ghost" data-action="back" @click="act('back')">{{ t('onb.back') }}</button>
        <button v-if="flow.can_skip" type="button" class="btn-ghost" data-action="skip" @click="act('skip')">{{ t('onb.skip') }}</button>
        <button type="button" class="btn-primary" data-action="next" :disabled="!flow.can_continue" @click="act('next')">
          {{ step === 'done' ? t('onb.finish') : t('onb.next') }}
        </button>
      </div>
    </div>
  </section>
</template>
