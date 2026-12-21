<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api as realApi, asAppError, type Api } from './api'
import AskBox from './components/AskBox.vue'
import BrainLine from './components/BrainLine.vue'
import FreefallMark from './components/FreefallMark.vue'
import HistoryView from './components/HistoryView.vue'
import ModeSwitch from './components/ModeSwitch.vue'
import OnboardingView from './components/OnboardingView.vue'
import ScopePicker from './components/ScopePicker.vue'
import SettingsPage from './components/SettingsView.vue'
import ShareView from './components/ShareView.vue'
import TalkButton from './components/TalkButton.vue'
import TaskList from './components/TaskList.vue'
import { langFromLocale, setLang, t } from './i18n'
import type { BrainStatus, HistoryEntry, ModeName, SettingsView, TaskInfo } from './types'

// The API is injectable so the tests run without Tauri.
const props = withDefaults(defineProps<{ api?: Api }>(), { api: () => realApi })

type Page = 'home' | 'history' | 'settings' | 'share'
const page = ref<Page>('home')
const modes = ref<ModeName[]>(['dry-run', 'background', 'guide', 'drive'])
const gated = ref<ModeName[]>(['drive'])
const mode = ref<ModeName>('dry-run')
const tasks = ref<TaskInfo[]>([])
const brain = ref<BrainStatus>({ state: 'checking' })
const error = ref<{ key: string; detail: string | null } | null>(null)
const scope = ref<'screen' | 'app'>('screen')
const appName = ref('')
const view = ref<SettingsView | null>(null)
const onboarding = ref(false)
const unlisten: Array<() => void> = []

function upsert(task: TaskInfo) {
  const i = tasks.value.findIndex((x) => x.id === task.id)
  if (i >= 0) tasks.value[i] = task
  else tasks.value.push(task)
}

function fail(key: string, detail: string | null) {
  error.value = { key, detail }
  // Nothing is sent before the disclosure is accepted: show it.
  if (key === 'error.consent') page.value = 'share'
}

async function ask(text: string, modeOverride?: string) {
  error.value = null
  const m = (modeOverride ?? mode.value) as ModeName
  // Background mode acts inside one app: the app must be chosen first.
  if (m === 'background' && !(scope.value === 'app' && appName.value)) {
    error.value = { key: 'error.pick_app', detail: null }
    return
  }
  try {
    await props.api.ask(text, m, scope.value === 'app' && appName.value ? appName.value : null)
  } catch (e) {
    const err = asAppError(e)
    fail('error.' + err.code, err.detail)
  }
}

function again(e: HistoryEntry) {
  page.value = 'home'
  void ask(e.text, e.mode)
}

async function retry() {
  brain.value = { state: 'checking' }
  brain.value = await props.api.brainStatus(true)
}

function applyView(v: SettingsView) {
  view.value = v
  // Drive is listed always, but only usable while the user allows it.
  gated.value = v.settings.drive_consent ? [] : ['drive']
  if (!v.settings.drive_consent && mode.value === 'drive') mode.value = 'background'
  if (v.settings.language) setLang(v.settings.language)
}

// The talk key uses the popover's current mode and app.
watch([mode, scope, appName], () => {
  void props.api.setContext(mode.value, scope.value === 'app' && appName.value ? appName.value : null)
})

async function loadSettings() {
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      applyView(await props.api.settingsGet())
      return
    } catch {
      await new Promise((r) => setTimeout(r, 150 * (attempt + 1)))
    }
  }
}

watch(page, (p) => {
  if ((p === 'settings' || p === 'share') && !view.value) void loadSettings()
})

onMounted(async () => {
  try {
    unlisten.push(await props.api.onTask(upsert), await props.api.onBrain((s) => (brain.value = s)))
  } catch {
    // Event listeners may race startup; continue loading initial state.
  }
  // The webview's language is the OS display language (also on Windows).
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      const boot = await props.api.boot(navigator.language)
      setLang(boot.lang ?? langFromLocale(navigator.language))
      modes.value = boot.modes
      brain.value = boot.brain
      break
    } catch {
      await new Promise((r) => setTimeout(r, 150 * (attempt + 1)))
    }
  }
  try {
    tasks.value = await props.api.listTasks()
  } catch {
    tasks.value = []
  }
  await loadSettings()
  if (view.value) onboarding.value = !view.value.settings.onboarded
})
onBeforeUnmount(() => unlisten.forEach((f) => f()))
</script>

<template>
  <main class="app">
    <OnboardingView
      v-if="onboarding && view"
      :api="props.api"
      :view="view"
      @settings="applyView"
      @finished="onboarding = false"
    />
    <template v-else>
      <header class="topbar" data-tauri-drag-region>
        <div class="brand" data-tauri-drag-region>
          <FreefallMark :size="22" />
          <h1 data-tauri-drag-region>{{ t('app.name') }}</h1>
        </div>
        <nav class="seg-nav" aria-label="Freefall">
          <button v-for="p in (['home', 'history', 'settings'] as const)" :key="p" type="button" :class="{ on: page === p }" :data-nav="p" @click="page = p">
            {{ t('nav.' + p) }}
          </button>
        </nav>
      </header>
      <template v-if="page === 'home'">
        <AskBox @submit="ask" />
        <p v-if="error" class="error" role="alert">
          {{ t(error.key) }}<template v-if="error.detail"> <small>{{ error.detail }}</small></template>
        </p>
        <TalkButton :api="props.api" :view="view" @error="fail" />
        <ModeSwitch v-model="mode" :modes="modes" :gated="gated" />
        <ScopePicker v-model:scope="scope" v-model:app="appName" :api="props.api" />
        <TaskList :tasks="tasks" @stop="(id) => props.api.stopTask(id)" />
        <BrainLine :status="brain" @retry="retry" />
        <p class="privacy">{{ t('privacy.note') }}</p>
      </template>
      <HistoryView v-else-if="page === 'history'" :api="props.api" @again="again" />
      <SettingsPage
        v-else-if="page === 'settings' && view"
        :api="props.api"
        :view="view"
        @changed="applyView"
        @share="page = 'share'"
        @restart-onboarding="props.api.onboarding('restart').then(() => (onboarding = true))"
      />
      <ShareView v-else-if="page === 'share' && view" :api="props.api" :view="view" @accepted="(v) => { applyView(v); page = 'home' }" />
    </template>
  </main>
</template>
