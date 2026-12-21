<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { Api } from '../api'
import { filterEntries, groupEntries } from '../history'
import { t } from '../i18n'
import type { HistoryEntry } from '../types'

// Tasks of past runs with what happened. Kept on this computer only.
const props = defineProps<{ api: Pick<Api, 'historyList' | 'historyClear'> }>()
const emit = defineEmits<{ again: [HistoryEntry] }>()
const entries = ref<HistoryEntry[]>([])
const query = ref('')
const selected = ref<string | null>(null)

const groups = computed(() => groupEntries(filterEntries(entries.value, query.value)))
const detail = computed(() => entries.value.find((e) => e.uid === selected.value) ?? null)

async function load() {
  entries.value = await props.api.historyList()
}
async function clear() {
  await props.api.historyClear()
  selected.value = null
  await load()
}
onMounted(load)
</script>

<template>
  <section class="history" data-testid="history">
    <h2>{{ t('history.title') }}</h2>
    <input v-model="query" type="search" :placeholder="t('history.search')" :aria-label="t('history.search')" />
    <p v-if="!entries.length" class="muted">{{ t('history.empty') }}</p>
    <div v-for="[group, list] in groups" :key="group" class="group">
      <h3>{{ t('history.' + group) }}</h3>
      <ul>
        <li v-for="e in list" :key="e.uid">
          <button type="button" class="row" :class="{ on: e.uid === selected }" :data-uid="e.uid" @click="selected = e.uid">
            <span>{{ e.text || t('history.voice') }}</span>
            <span :class="'state-' + e.state">{{ t('tasks.state.' + e.state) }}</span>
          </button>
        </li>
      </ul>
    </div>
    <div v-if="detail" class="detail" data-testid="history-detail">
      <h3>{{ detail.text || t('history.voice') }}</h3>
      <p class="muted">
        {{ t('history.mode') }}: {{ t('mode.' + detail.mode) }}<template v-if="detail.app">, {{ t('history.app') }}: {{ detail.app }}</template>
      </p>
      <p v-if="detail.error" class="error"><small>{{ detail.error }}</small></p>
      <h4>{{ t('history.detail') }}</h4>
      <pre v-if="detail.lines.length">{{ detail.lines.join('\n') }}</pre>
      <p v-else class="muted">{{ t('history.none_lines') }}</p>
      <button v-if="detail.text" type="button" @click="emit('again', detail)">{{ t('history.again') }}</button>
    </div>
    <p v-else-if="entries.length" class="muted">{{ t('history.pick') }}</p>
    <button v-if="entries.length" type="button" class="danger" data-testid="history-clear" @click="clear">{{ t('history.clear') }}</button>
  </section>
</template>
