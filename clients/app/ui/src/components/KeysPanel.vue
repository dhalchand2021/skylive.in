<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import type { Api } from '../api'
import { t } from '../i18n'

const props = defineProps<{ api: Pick<Api, 'keyStatus' | 'keySet' | 'keyRemove'> }>()
const status = ref<Record<string, boolean>>({})
// Typed values live here only until saved; a stored key is never read back.
const drafts = reactive<Record<string, string>>({})
const error = ref('')

async function refresh() {
  try {
    status.value = await props.api.keyStatus()
  } catch (e) {
    error.value = String(e)
  }
}
async function save(name: string) {
  const value = drafts[name]?.trim()
  if (!value) return
  try {
    await props.api.keySet(name, value)
    error.value = ''
  } catch (e) {
    error.value = String(e)
  }
  drafts[name] = ''
  await refresh()
}
async function remove(name: string) {
  await props.api.keyRemove(name)
  await refresh()
}
onMounted(refresh)
</script>

<template>
  <section class="keys">
    <h2>{{ t('keys.title') }}</h2>
    <p class="muted">{{ t('keys.hint') }}</p>
    <div v-for="(isSet, name) in status" :key="name" class="key">
      <label :for="'k-' + name">{{ name }}</label>
      <span v-if="isSet">{{ t('keys.saved') }}</span>
      <template v-else>
        <input :id="'k-' + name" v-model="drafts[name]" type="password" autocomplete="off" :placeholder="t('keys.missing')" />
        <button type="button" @click="save(name)">{{ t('keys.save') }}</button>
      </template>
      <button v-if="isSet" type="button" @click="remove(name)">{{ t('keys.remove') }}</button>
    </div>
    <p v-if="error" class="error"><small>{{ error }}</small></p>
  </section>
</template>
