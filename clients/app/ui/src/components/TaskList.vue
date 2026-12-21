<script setup lang="ts">
import { t } from '../i18n'
import type { TaskInfo } from '../types'

defineProps<{ tasks: TaskInfo[] }>()
const emit = defineEmits<{ stop: [number] }>()
</script>

<template>
  <section class="tasks">
    <h2>{{ t('tasks.title') }}</h2>
    <p v-if="tasks.length === 0" class="muted">{{ t('tasks.empty') }}</p>
    <ul v-else>
      <li v-for="task in [...tasks].reverse()" :key="task.id" class="task" :data-state="task.state">
        <div class="row">
          <span>{{ task.text }}</span>
          <span :class="'state-' + task.state">{{ t('tasks.state.' + task.state) }}</span>
          <button v-if="task.state === 'running'" type="button" @click="emit('stop', task.id)">{{ t('tasks.stop') }}</button>
        </div>
        <p v-if="task.error" class="error"><small>{{ task.error }}</small></p>
        <pre v-if="task.lines.length">{{ task.lines.join('\n') }}</pre>
      </li>
    </ul>
  </section>
</template>
