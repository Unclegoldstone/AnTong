<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-vue-next'
import { api } from '../api'
import type { HistoryFilters } from '../attireReview'
import type { InspectionPage, ViolationRecord } from '../types'

const props = defineProps<{ baseUrl: string }>()
const emit = defineEmits<{ evidence: [record: ViolationRecord, filters: HistoryFilters] }>()
const filters = ref({ source: '', date: '', task_id: '' })
const result = ref<InspectionPage>()
const pages = computed(() => Math.max(1, Math.ceil((result.value?.total || 0) / (result.value?.page_size || 30))))
const busy = ref(false)
const error = ref('')
const columns = {
  total_people: '总人数', pending_people: '待复核', compliant: '合规', improper_attire: '确认违规',
  no_helmet: '未佩戴安全帽', no_vest: '未穿安全服', both_missing: '两项均缺',
} as const
let applied = { ...filters.value }
let requestId = 0

async function load(page = 1, reset = false) {
  const id = ++requestId
  busy.value = true
  error.value = ''
  const query = reset ? { ...filters.value } : applied
  try {
    const next = await api.inspections(props.baseUrl, { ...query, page })
    if (id !== requestId) return
    result.value = next
    applied = query
  } catch (e) {
    if (id !== requestId) return
    result.value = undefined
    error.value = e instanceof Error ? e.message : '无法读取着装检测记录'
  } finally { if (id === requestId) busy.value = false }
}
async function viewEvidence(id: string) {
  busy.value = true
  error.value = ''
  try {
    emit('evidence', await api.violation(props.baseUrl, id), { ...applied })
  } catch (e) {
    error.value = e instanceof Error ? e.message : '无法读取违规证据'
  } finally { busy.value = false }
}
defineExpose({ refresh: () => load(result.value?.page) })
onMounted(() => load())
</script>

<template>
  <section class="inspection-history" aria-label="增量 1 着装检测记录">
    <form class="inspection-filters" @submit.prevent="load(1, true)">
      <label>输入源编号<input v-model.trim="filters.source" placeholder="全部输入源" /></label>
      <label>检测日期<input v-model="filters.date" type="date" /></label>
      <label>任务 ID<input v-model.trim="filters.task_id" placeholder="全部任务" /></label>
      <button type="submit" class="primary-button" :disabled="busy">筛选</button>
      <button type="button" class="secondary-button" :disabled="busy" @click="load(result?.page)"><RefreshCw :size="14" />重新加载</button>
    </form>
    <p v-if="error" class="inspection-error" role="alert">{{ error }}</p>
    <p v-if="busy" role="status" class="inspection-intro">正在读取记录…</p>
    <template v-if="result">
      <div class="inspection-summary">
        <span>已完成 <b>{{ result.totals.completed }}</b> 次</span>
        <span>未完成 <b>{{ result.totals.incomplete }}</b> 次</span>
        <span>确认违规 <b>{{ result.totals.violating_inspections }}</b> 次</span>
        <span>累计检测 <b>{{ result.totals.total_people }}</b> 人次</span>
        <span>合规 <b>{{ result.totals.compliant }}</b> 人次</span>
        <span>违规 <b>{{ result.totals.improper_attire }}</b> 人次</span>
        <span class="pending" role="status">待复核 <b>{{ result.totals.pending_records }}</b> 条 · <b>{{ result.totals.pending_people }}</b> 人次</span>
      </div>
      <p class="inspection-intro">算法标出的人员先计入待复核，保存后按人工结论计入合规或违规。其他人员按合规统计。两项均缺只算 1 人违规，不同轮次分别计数。采样不足 8 帧或最后一个时段无画面时，本轮不计入人数。点击任务 ID 可筛选该任务。</p>
      <div v-if="result.items.length" class="inspection-scroll">
        <table aria-label="着装检测明细">
          <thead><tr>
            <th>检测时间 / 视频位置</th><th>输入源 / 任务 ID</th><th>采样帧</th>
            <th v-for="(label, key) in columns" :key="key">{{ label }}</th><th>证据</th>
          </tr></thead>
          <tbody>
            <tr v-for="row in result.items" :key="row.id">
              <td>{{ row.saved_at.replace('T', ' ').slice(0, 19) }}<small v-if="row.video_seconds != null">视频第 {{ row.video_seconds.toFixed(2) }} 秒 · 第 {{ row.cycle_index }} 轮 · 片段 {{ row.segment_index }}</small></td>
              <td>{{ row.source_code }} · {{ row.source_name }}
                <button type="button" class="text-button task-filter" :disabled="busy" @click="filters.task_id = row.task_id; load(1, true)">{{ row.task_id }}</button>
              </td>
              <td>{{ row.inspection.collected }} / {{ row.inspection.expected }}<small>{{ row.inspection.status === 'incomplete' ? '未完成' : '已完成' }}</small></td>
              <td v-for="(_, key) in columns" :key="key" :class="{ violation: key === 'improper_attire' && row.statistics?.improper_attire, pending: key === 'pending_people' && row.statistics?.pending_people }">{{ row.statistics?.[key] ?? '—' }}</td>
              <td><button v-if="row.violation_id" type="button" class="text-button" :disabled="busy" @click="viewEvidence(row.violation_id)">{{ row.statistics?.pending_people ? '去复核' : '查看证据' }}</button><span v-else>—</span></td>
            </tr>
          </tbody>
          <tfoot><tr>
            <td colspan="3">全部筛选结果（人次）</td>
            <td v-for="(_, key) in columns" :key="key">{{ result.totals[key] }}</td><td></td>
          </tr></tfoot>
        </table>
      </div>
      <p v-else class="inspection-empty">暂无符合条件的着装检测记录</p>
      <div class="inspection-pagination">
        <button class="secondary-button" type="button" :disabled="busy || result.page <= 1" @click="load(result.page - 1)"><ChevronLeft :size="14" />上一页</button>
        <span>共 {{ result.total }} 条 · {{ result.page }} / {{ pages }}</span>
        <button class="secondary-button" type="button" :disabled="busy || result.page >= pages" @click="load(result.page + 1)">下一页<ChevronRight :size="14" /></button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.inspection-history { display:flex; flex-direction:column; gap:12px; min-height:0; color:#654f5d; font-size:12px }
.inspection-filters label { display:grid; gap:5px }
.inspection-filters input { height:34px; padding:0 9px; border-radius:6px; border:1px solid var(--border); color:inherit; background:white }
.inspection-summary { display:flex; flex-wrap:wrap; align-items:baseline; gap:10px 24px; padding:14px; border-radius:8px; background:#fbf5f7 }
.inspection-summary b { margin:0 4px; font-size:18px; color:var(--wine) }
.inspection-scroll { overflow:auto; min-height:140px; border:1px solid var(--border); border-radius:8px }
table { width:100%; white-space:nowrap; border-spacing:0; text-align:left; font-variant-numeric:tabular-nums }
th, td { padding:10px 9px; border-bottom:1px solid var(--border) }
th { position:sticky; top:0; background:#fbf5f7; color:var(--wine) }
tfoot td { font-weight:600; color:var(--wine); background:#fbf5f7 }
small, .task-filter { display:block; margin-top:5px; font-size:11px }
small { color:#846975 }
.task-filter { padding:0; max-width:22ch; white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.pending, .inspection-summary .pending b { color:#965411; font-weight:700 }
.violation { font-weight:700; color:#b12336 }
</style>
