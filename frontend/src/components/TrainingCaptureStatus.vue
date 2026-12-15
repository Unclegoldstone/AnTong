<script setup lang="ts">
import { computed } from 'vue'
import { Database, TriangleAlert } from 'lucide-vue-next'
import type { Source, TaskState } from '../types'
import { fileSize } from '../lib'

const props = defineProps<{ source: Source; task: TaskState }>()
const capture = computed(() => props.task.trainingCapture)
const size = computed(() => {
  const bytes = capture.value?.bytes || 0
  return bytes >= 1024 ** 3 ? (bytes / 1024 ** 3).toFixed(2) + ' GiB' : fileSize(bytes)
})
const active = computed(() => ['running', 'starting', 'stopping'].includes(props.task.status))
const label = computed(() => {
  if (capture.value?.stopped) return '采集已自动停止'
  if (props.task.status === 'stopping') return '正在结束'
  if (active.value) return '已开启'
  return '上次任务'
})
</script>

<template>
  <section v-if="capture?.enabled" class="capture-card" aria-label="模型训练数据采集状态" :class="{ warning: capture.stopped || capture.error }">
    <header><Database :size="14" />训练数据采集<span>{{ label }}</span></header>
    <div class="counts">
      <span>已保存 <b>{{ capture.saved }}</b> 张</span>
      <span>占用 {{ size }}</span>
      <span>待写入 {{ capture.pending }} 张</span>
      <span>未保存 {{ capture.dropped }} 张</span>
    </div>
    <div v-if="capture.error || capture.stopped" class="notice" role="alert"><TriangleAlert :size="14" />
      <span>{{ capture.error || '训练数据采集已停止，请检查保存目录及可用空间。' }}</span>
    </div>
  </section>
  <div v-else-if="source.collectTrainingData" class="capture-note">
    <template v-if="!source.incrementIds?.includes('increment_001_ppe')">勾选增量 1 后才能采集训练数据。</template>
    <template v-else-if="task.status === 'running'">暂未收到采集状态，请检查后端版本或连接。</template>
    <template v-else>训练数据采集已开启，开始分析后保存原图和预测文件。</template>
  </div>
</template>

<style scoped>
.capture-card, .capture-note {
  margin-top: 12px; padding: 10px 11px; border-radius: 7px; color: #67545f;
  background: #f8f3f5; font-size: 11px; line-height: 1.6;
}
header, .notice { display: flex; align-items: center; gap: 5px; }
header { font-size: 12px; font-weight: 600; color: var(--wine); }
header span { margin-left: auto; font-size: 11px; font-weight: 500; }
.counts { margin-top: 6px; display: flex; flex-wrap: wrap; gap: 3px 10px; font-variant-numeric: tabular-nums; }
.counts span { flex: 1 0 44%; }
.warning { background: #fff4ee; }
.warning header, .notice { color: #9c3b20; }
.notice { margin-top: 6px; align-items: flex-start; overflow-wrap: anywhere; }
.notice svg { flex-shrink: 0; margin-top: 2px; }
</style>
