<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import type { Api } from '../api'
import { comboFromEvent } from '../shortcut'
import { format, setLang, t } from '../i18n'
import type { ChatgptSignIn, NotesAnswer, SettingsView, SpeechProgress, SpeechStatus } from '../types'
import KeysPanel from './KeysPanel.vue'

type SettingsApi = Pick<
  Api,
  | 'settingsSet' | 'keyStatus' | 'keySet' | 'keyRemove' | 'chatgptCheck' | 'speechStatus' | 'speechInstall'
  | 'speechCancel' | 'speechRemove' | 'onSpeech' | 'notes' | 'historyClear' | 'updateCheck'
>
const props = defineProps<{ api: SettingsApi; view: SettingsView }>()
const emit = defineEmits<{ changed: [SettingsView]; share: []; restartOnboarding: [] }>()

const s = computed(() => props.view.settings)
const message = ref('')
const recording = ref(false)
const chatgpt = ref<ChatgptSignIn | null>(null)
const speech = ref<SpeechStatus | null>(null)
const progress = reactive<Record<string, number>>({})
const speechError = ref('')
const notes = ref<NotesAnswer | null>(null)
const noteApp = ref('')
const noteText = ref('')
const notesError = ref('')
const update = ref('')
const askDrive = ref(false)
let stopSpeech: (() => void) | undefined

async function set(patch: Record<string, unknown>) {
  try {
    emit('changed', await props.api.settingsSet(patch))
    message.value = t('settings.saved')
    if ('language' in patch) setLang((patch.language as 'en' | 'nl') || (navigator.language.startsWith('nl') ? 'nl' : 'en'))
  } catch (e) {
    message.value = `${t('settings.error')}: ${String(e)}`
  }
}

async function setDrive(on: boolean) {
  askDrive.value = false
  await set({ drive_consent: on })
}

async function pickProvider(id: string) {
  if (id === 'chatgpt') {
    chatgpt.value = await props.api.chatgptCheck()
    if (chatgpt.value !== 'chatgpt') return // only with a ChatGPT sign-in
  }
  await set({ provider: id, model: '' })
}
async function checkCodex() {
  chatgpt.value = await props.api.chatgptCheck()
}

// Shortcut recorder: the next key combination becomes the talk shortcut.
function onKey(e: KeyboardEvent) {
  if (!recording.value) return
  e.preventDefault()
  if (e.key === 'Escape') {
    recording.value = false
    return
  }
  const combo = comboFromEvent(e)
  if (!combo) return
  recording.value = false
  void set({ talk_shortcut: combo })
}

async function refreshSpeech() {
  try {
    speech.value = await props.api.speechStatus()
  } catch (e) {
    speechError.value = String(e)
  }
}
async function download(model: string) {
  speechError.value = ''
  progress[model] = 0
  try {
    await props.api.speechInstall(model)
  } catch (e) {
    delete progress[model]
    speechError.value = String(e)
  }
}
function onSpeech(p: SpeechProgress) {
  if (p.state === 'progress') progress[p.model] = p.fraction
  else {
    delete progress[p.model]
    if (p.state === 'error') speechError.value = p.detail
    void refreshSpeech()
  }
}
const ready = (m: string) => speech.value?.models.some(([id, ok]) => id === m && ok) ?? false
const sttMode = computed({
  get: () => (s.value.stt === '' ? 'default' : s.value.stt === 'whisper-local' ? 'whisper' : 'model'),
  set: (v: string) => {
    if (v === 'default') void set({ stt: '' })
    else if (v === 'whisper') void set({ stt: 'whisper-local' })
    else void set({ stt: props.view.speech_models.find(ready) ?? '' })
  },
})

async function loadNotes() {
  try {
    notes.value = await props.api.notes('list')
  } catch (e) {
    notesError.value = String(e)
  }
}
async function addNote() {
  notesError.value = ''
  try {
    const a = await props.api.notes('add', noteApp.value, noteText.value)
    notes.value = a
    if (!a.ok) notesError.value = a.error ?? ''
    else noteText.value = ''
  } catch (e) {
    notesError.value = String(e)
  }
}
async function removeNotes(app: string) {
  notes.value = await props.api.notes('remove', app)
}
async function checkUpdate() {
  update.value = t('update.checking')
  try {
    const r = await props.api.updateCheck()
    update.value =
      r.status === 'available' ? format('update.available', { v: r.version ?? '' }) : r.status === 'error' ? t('update.error') : t('update.up_to_date')
  } catch {
    update.value = t('update.error')
  }
}
async function clearHistory() {
  await props.api.historyClear()
  message.value = t('privacy.history_cleared')
}

onMounted(async () => {
  window.addEventListener('keydown', onKey, true)
  stopSpeech = await props.api.onSpeech(onSpeech)
  void refreshSpeech()
  void loadNotes()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey, true)
  stopSpeech?.()
})
</script>

<template>
  <section class="settings" data-testid="settings">
    <p v-if="message" class="muted" role="status" data-testid="settings-message">{{ message }}</p>

    <h2>{{ t('settings.models') }}</h2>
    <label for="provider">{{ t('models.provider') }}</label>
    <select id="provider" :value="s.provider" @change="pickProvider(($event.target as HTMLSelectElement).value)">
      <option v-for="p in view.providers" :key="p.id" :value="p.id">{{ p.name }}</option>
    </select>
    <p class="muted">{{ t('provider.' + s.provider + '.hint') }}</p>
    <label for="model">{{ t('models.model') }}</label>
    <input id="model" type="text" :value="s.model" maxlength="100" @change="set({ model: ($event.target as HTMLInputElement).value })" />
    <p v-if="s.provider === 'demo'" class="muted">{{ t('models.demo.notice') }}</p>
    <div v-if="view.providers.find((p) => p.id === s.provider)?.key_account">
      <KeysPanel :api="api" />
    </div>
    <div v-if="s.provider === 'chatgpt' || chatgpt">
      <p class="muted">{{ t('chatgpt.explainer') }}</p>
      <button type="button" @click="checkCodex">{{ t('models.chatgpt.check') }}</button>
      <p v-if="chatgpt" data-testid="chatgpt-status">{{ t('chatgpt.' + chatgpt) }}</p>
    </div>

    <h2>{{ t('settings.voice') }}</h2>
    <label>{{ t('voice.talk_key') }}</label>
    <div class="row2">
      <code data-testid="talk-key">{{ view.talk_display }}</code>
      <button type="button" data-testid="record" @click="recording = !recording">
        {{ recording ? t('voice.recording') : t('voice.record') }}
      </button>
      <button type="button" @click="set({ talk_shortcut: view.default_talk })">{{ t('voice.reset') }}</button>
    </div>
    <p v-if="view.layouts > 1" class="muted">{{ t('voice.layouts') }}</p>
    <label class="check"><input type="checkbox" :checked="s.voice_on" @change="set({ voice_on: ($event.target as HTMLInputElement).checked })" /> {{ t('voice.speak') }}</label>
    <p class="muted">{{ t('voice.speak.hint') }}</p>
    <label v-if="s.voice_on" for="rate">{{ t('voice.rate') }}</label>
    <input v-if="s.voice_on" id="rate" type="range" min="0.1" max="1" step="0.05" :value="s.voice_rate" @change="set({ voice_rate: Number(($event.target as HTMLInputElement).value) })" />
    <p class="muted">{{ format('voice.mic', { name: view.mic }) }}</p>

    <h3>{{ t('stt.title') }}</h3>
    <div class="radios" role="radiogroup">
      <label><input type="radio" name="stt" value="default" :checked="sttMode === 'default'" @change="sttMode = 'default'" /> {{ t('stt.default') }}</label>
      <label><input type="radio" name="stt" value="model" :checked="sttMode === 'model'" @change="sttMode = 'model'" /> {{ t('stt.local_model') }}</label>
      <label><input type="radio" name="stt" value="whisper" :checked="sttMode === 'whisper'" @change="sttMode = 'whisper'" /> {{ t('stt.whisper') }}</label>
    </div>
    <p class="muted" data-testid="stt-note">{{ view.voice_local ? t('stt.local.note') : t('stt.cloud.note') }}</p>
    <label for="lang">{{ t('stt.language') }}</label>
    <select id="lang" :value="s.stt_language" @change="set({ stt_language: ($event.target as HTMLSelectElement).value })">
      <option v-for="c in view.stt_languages" :key="c" :value="c">{{ c === '' ? t('stt.language.auto') : c }}</option>
    </select>
    <h4>{{ t('stt.models') }}</h4>
    <p v-if="speech?.runtime.state === 'needs-runtime'" class="muted">{{ t('stt.needs_runtime') }}</p>
    <p v-if="speech?.runtime.state === 'unavailable'" class="muted">{{ t('stt.unavailable') }}</p>
    <ul v-if="speech && speech.runtime.state !== 'unavailable'" class="models" data-testid="speech-models">
      <li v-for="[id] in speech.models" :key="id" :data-model="id">
        <span>{{ id }}</span>
        <span v-if="id in progress">{{ format('stt.progress', { p: Math.round(progress[id]! * 100) }) }}</span>
        <span v-else>{{ ready(id) ? t('stt.ready') : t('stt.missing') }}</span>
        <button v-if="id in progress" type="button" data-action="cancel" @click="api.speechCancel()">{{ t('stt.cancel') }}</button>
        <button v-else-if="!ready(id)" type="button" data-action="download" @click="download(id)">{{ t('stt.download') }}</button>
        <template v-else>
          <button type="button" data-action="use" :disabled="s.stt === id" @click="set({ stt: id })">{{ t('stt.use') }}</button>
          <button type="button" data-action="remove" @click="api.speechRemove(id).then(refreshSpeech)">{{ t('stt.remove') }}</button>
        </template>
      </li>
    </ul>
    <p v-if="speechError" class="error"><small>{{ speechError }}</small></p>
    <p class="muted">{{ t('stt.restart') }}</p>

    <h2>{{ t('drive.title') }}</h2>
    <section class="drive" data-testid="drive">
      <p>{{ t('drive.explain') }}</p>
      <p>{{ t('drive.takeover') }}</p>
      <p class="muted">{{ t('drive.confirm') }}</p>
      <p data-testid="drive-state">{{ s.drive_consent ? t('drive.on') : t('drive.off') }}</p>
      <button v-if="s.drive_consent" type="button" data-testid="drive-revoke" @click="setDrive(false)">{{ t('drive.revoke') }}</button>
      <button v-else-if="!askDrive" type="button" data-testid="drive-ask" @click="askDrive = true">{{ t('drive.ask') }}</button>
      <div v-else class="row2">
        <button type="button" data-testid="drive-allow" @click="setDrive(true)">{{ t('drive.allow') }}</button>
        <button type="button" data-testid="drive-cancel" @click="askDrive = false">{{ t('drive.cancel') }}</button>
      </div>
    </section>

    <h2>{{ t('settings.brain') }}</h2>
    <label class="check"><input type="checkbox" :checked="s.auto_start_brain" @change="set({ auto_start_brain: ($event.target as HTMLInputElement).checked })" /> {{ t('brain.auto') }}</label>
    <p class="muted">{{ t('brain.auto.hint') }}</p>

    <h2>{{ t('settings.privacy') }}</h2>
    <button type="button" @click="emit('share')">{{ t('privacy.disclosure') }}</button>
    <h3>{{ t('privacy.notes') }}</h3>
    <p class="muted">{{ t('privacy.notes.hint') }}</p>
    <ul v-if="notes && Object.keys(notes.apps).length" class="notes" data-testid="notes">
      <li v-for="(lines, app) in notes.apps" :key="app">
        <strong>{{ app }}</strong>
        <span v-for="l in lines" :key="l" class="muted"> {{ l }}</span>
        <button type="button" @click="removeNotes(String(app))">{{ t('privacy.notes.remove') }}</button>
      </li>
    </ul>
    <p v-else class="muted">{{ t('privacy.notes.none') }}</p>
    <div class="row2">
      <input v-model="noteApp" type="text" maxlength="80" :placeholder="t('privacy.notes.app')" :aria-label="t('privacy.notes.app')" />
      <input v-model="noteText" type="text" maxlength="200" :placeholder="t('privacy.notes.note')" :aria-label="t('privacy.notes.note')" />
      <button type="button" data-testid="note-add" :disabled="!noteApp.trim() || !noteText.trim()" @click="addNote">{{ t('privacy.notes.add') }}</button>
    </div>
    <p v-if="notesError" class="error"><small>{{ notesError }}</small></p>
    <button type="button" class="danger" @click="clearHistory">{{ t('privacy.history_clear') }}</button>

    <h2>{{ t('settings.general') }}</h2>
    <label for="ui-lang">{{ t('general.language') }}</label>
    <select id="ui-lang" :value="s.language" @change="set({ language: ($event.target as HTMLSelectElement).value })">
      <option value="">{{ t('general.language.os') }}</option>
      <option value="en">English</option>
      <option value="nl">Nederlands</option>
    </select>
    <label class="check"><input type="checkbox" :checked="s.launch_at_login" @change="set({ launch_at_login: ($event.target as HTMLInputElement).checked })" /> {{ t('general.login') }}</label>
    <label class="check"><input type="checkbox" :checked="s.update_daily" @change="set({ update_daily: ($event.target as HTMLInputElement).checked })" /> {{ t('general.update_daily') }}</label>
    <div class="row2">
      <button type="button" @click="checkUpdate">{{ t('general.update_now') }}</button>
      <span class="muted" data-testid="update-status">{{ update }}</span>
    </div>
    <button type="button" @click="emit('restartOnboarding')">{{ t('general.onboarding') }}</button>
  </section>
</template>
