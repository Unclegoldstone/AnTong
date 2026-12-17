<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Camera, Expand, X } from 'lucide-vue-next'
import SnapshotImage from './SnapshotImage.vue'
import { inspectionView } from '../snapshots'
import type { DisplaySettings, Increment, IncrementSnapshot, Source, TaskState } from '../types'
const props = defineProps<{ source?: Source; increments: Increment[]; snapshots?: Record<string, IncrementSnapshot>; display?: DisplaySettings; outputs?: TaskState['outputs']; status?: TaskState['status'] }>()
const cards = computed(() => (props.source?.incrementIds || []).map(id => {
  const snapshot = props.snapshots?.[id]
  const ppe = id === 'increment_001_ppe'
  const view = ppe ? inspectionView(props.outputs?.[id], snapshot, props.status)
    : { snapshot, caption: '', statistics: snapshot?.output.statistics ?? [] }
  return { id, name: props.increments.find(m => m.id === id)?.name || id, ppe, ...view }
}))
const enlarged = ref<string>()
const dialog = ref<HTMLDialogElement>()
const selected = computed(() => cards.value.find(card => card.id === enlarged.value))
function open(id: string) { enlarged.value = id; dialog.value?.showModal() }
function close() { dialog.value?.close(); enlarged.value = undefined }
watch(() => props.source?.id, close)
function time(snapshot: IncrementSnapshot) {
  return props.source?.kind === 'file' ? `视频第 ${snapshot.mediaTime.toFixed(2)} 秒 · 第 ${snapshot.cycle} 轮` : new Date(snapshot.capturedAt).toLocaleTimeString('zh-CN', { hour12: false })
}
</script>
<template>
  <aside class="snapshot-panel panel" aria-label="增量快照" tabindex="0">
    <div class="panel-heading"><h2><Camera :size="17" />增量快照</h2><span class="small-tag">最近一次</span></div>
    <p class="snapshot-panel-note">{{ source?.name || '选择输入源查看快照' }}<span>每个增量保留最近检测结果，新采样完成后更新。</span></p>
    <div class="snapshot-list">
      <article v-for="card in cards" :key="card.id" class="snapshot-card" :data-increment="card.id">
        <h3>{{ card.name }}</h3>
        <p v-if="card.caption" class="inspection-caption">{{ card.caption }}</p>
        <template v-if="card.snapshot">
          <button type="button" class="snapshot-open" :aria-label="'放大快照 ' + card.name" @click="open(card.id)"><SnapshotImage :snapshot="card.snapshot" :display="display" /><span><Expand :size="12" />点击放大</span></button>
          <time><template v-if="card.ppe && card.snapshot.output.inspection?.status === 'completed'">最近完成 · </template>{{ time(card.snapshot) }}</time>
        </template>
        <div v-else-if="!card.statistics.length" class="snapshot-empty"><Camera :size="25" /><span>{{ card.ppe ? '暂无完整的着装检测结果' : '等待此增量的首次采样' }}</span></div>
        <p v-else class="snapshot-no-target">最近一次着装检测结果 · 暂无对应画面</p>
        <div v-if="card.statistics.length" class="snapshot-metrics">
          <div v-for="metric in card.statistics.filter(m => m.display !== false)" :key="metric.key" :class="{ violation: metric.key === 'improper_attire' && metric.value > 0 }">
            <span>{{ metric.name }}</span><b>{{ metric.value }}<small>{{ metric.unit }}</small></b>
          </div>
        </div>
        <p v-if="card.ppe && card.statistics.length" class="snapshot-no-target">未判违规者按合规统计，含证据不足者</p>
        <p v-else-if="card.snapshot && !card.snapshot.output.annotations.length" class="snapshot-no-target">本次采样无可显示标记</p>
      </article>
      <div v-if="!cards.length" class="snapshot-empty"><Camera :size="28" /><span>选择输入源和增量后开始分析</span></div>
    </div>
    <dialog ref="dialog" class="modal snapshot-modal" @close="enlarged = undefined" @click="event => { if (event.target === dialog) close() }">
      <template v-if="selected?.snapshot"><div class="modal-heading"><h2>{{ selected.name }}</h2><button type="button" class="icon-button" aria-label="关闭快照" @click="close"><X :size="18" /></button></div><SnapshotImage :snapshot="selected.snapshot" :display="display" /><p class="snapshot-enlarged-time">{{ time(selected.snapshot) }} · 最近完成的采样结果</p></template>
    </dialog>
  </aside>
</template>
<style scoped>
.inspection-caption { color:var(--wine); margin:0 12px 10px; font-size:11px; line-height:1.5 }
.snapshot-metrics .violation, .snapshot-metrics .violation b { color:#b42436; font-weight:700 }
</style>
