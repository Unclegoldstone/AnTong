<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowDownToLine, ChevronLeft, ChevronRight, RefreshCw, X } from 'lucide-vue-next'
import { api } from '../api'
import GatePhotos from './GatePhotos.vue'
import type { PassageFilters, PassagePage, PassageRow } from '../types'

const props = defineProps<{ baseUrl: string }>()
const empty = (): PassageFilters => ({ source:'', start:'', end:'', status:'', direction:'' })
const draft = ref(empty())
const applied = ref(empty())
const result = ref<PassagePage>()
const busy = ref(false)
const error = ref('')
const photo = ref<HTMLDialogElement>()
const selected = ref<PassageRow>()
const photoError = ref(false)
const unavailable = { disabled:'仅记录数据', expired:'已清理', missing:'无有效帧', failed:'保存失败' }
const pages = computed(() => result.value ? Math.ceil(result.value.totals.total / result.value.page_size) : 0)
const direction = (row: PassageRow) => row.direction === 'near_to_far' ? '近端 → 远端' : '远端 → 近端'
const metrics = computed(() => {
  const t = result.value?.totals
  return t ? [
    ['通行车辆', t.total, '辆'], ['正常车辆', t.normal, '辆'], ['超速车辆', t.overspeed, '辆'],
    ['平均速度', t.average?.toFixed(2) ?? '—', 'km/h'], ['最高速度', t.maximum?.toFixed(2) ?? '—', 'km/h'],
    ['超速率', t.rate.toFixed(2), '%'],
  ] : []
})

async function load(page = 1, filters = draft.value) {
  if (busy.value) return
  const query = { ...filters }
  if (query.end.length === 16) query.end += ':59'
  if (query.start && query.end && query.start > query.end) {
    error.value = '开始时间不能晚于结束时间'
    return
  }
  busy.value = true
  error.value = ''
  try {
    result.value = await api.passages(props.baseUrl, query, page)
    applied.value = query
  } catch (e) {
    error.value = e instanceof Error ? e.message : '通行记录读取失败'
  } finally {
    busy.value = false
  }
}
function view(row: PassageRow) {
  selected.value = row
  photoError.value = false
  photo.value?.showModal()
}
onMounted(() => load())
</script>

<template>
  <div class="passages">
    <form class="filters" @submit.prevent="load()">
      <label>输入源<select v-model="draft.source"><option value="">全部输入源</option>
        <option v-for="s in result?.sources" :key="s.source_code" :value="s.source_code">{{ s.source_name }} · {{ s.source_code }}</option>
      </select></label>
      <label>开始时间<input type="datetime-local" v-model="draft.start" /></label>
      <label>结束时间<input type="datetime-local" v-model="draft.end" /></label>
      <label>通行状态<select v-model="draft.status"><option value="">全部车辆</option>
        <option value="normal">正常</option><option value="overspeed">超速</option>
      </select></label>
      <label>行驶方向<select v-model="draft.direction"><option value="">全部方向</option>
        <option value="near_to_far">近端 → 远端</option><option value="far_to_near">远端 → 近端</option>
      </select></label>
      <button class="primary-button" :disabled="busy">查询</button>
      <button type="button" class="secondary-button" :disabled="busy" @click="draft = empty(); load()">重置</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="result" class="totals">
      <div v-for="[label, value, unit] in metrics" :key="label">
        <span>{{ label }}</span><strong>{{ value }}</strong> <small>{{ unit }}</small>
      </div>
    </div>
    <section class="results" :aria-busy="busy">
      <header>
        <span>按通行时间倒序排列 · 统计与导出包含查询结果的全部页</span>
        <button class="secondary-button" :disabled="busy" @click="load(1, applied)"><RefreshCw :size="14"/>刷新</button>
        <a v-if="result?.totals.total" class="secondary-button" :href="api.passageCsv(baseUrl,applied)"><ArrowDownToLine :size="15"/>导出 CSV</a>
      </header>
      <div class="scroll" v-if="result?.items.length">
        <table>
          <thead><tr><th>通行时间</th><th>输入源</th><th>车辆 ID</th><th>行驶方向</th><th>距离 / 用时</th><th>区间速度</th><th>限速</th><th>超出</th><th>状态</th><th>抓拍照片</th></tr></thead>
          <tbody><tr v-for="r in result.items" :key="r.id">
            <td>{{ r.passed_at.replace('T',' ') }}<small>{{ r.time_source === 'ocr' ? '画面时间' : '系统时间' }}<template v-if="r.confirmation_seconds != null"> · 视频 {{ r.confirmation_seconds.toFixed(2) }} s</template></small></td>
            <td :title="r.source_name">{{ r.source_name }}<small>{{ r.source_code }}</small></td>
            <td>{{ r.target_id }}</td><td>{{ direction(r) }}</td>
            <td>{{ r.distance_m.toFixed(2) }} m<small>{{ r.elapsed_s.toFixed(3) }} s</small></td>
            <td><strong :class="r.overspeed ? 'over' : 'normal'">{{ r.speed_kmh.toFixed(2) }} km/h</strong></td>
            <td>{{ r.limit_kmh }} km/h</td><td>{{ r.overspeed ? '+' + r.excess_kmh.toFixed(2) + ' km/h' : '—' }}</td>
            <td><span class="state" :class="r.overspeed ? 'over' : 'normal'">{{ r.overspeed ? '超速' : '正常' }}</span></td>
            <td><button v-if="r.photos && r.photo_status === 'saved'" class="text-button" @click="view(r)">
              {{ r.photos.entry.status === 'saved' && r.photos.exit.status === 'saved' ? '入口 / 出口' : '查看照片（缺一张）' }}
            </button><template v-else-if="r.photo_status === 'saved'">
              <button class="text-button" @click="view(r)">查看照片</button>
              <a :href="api.passageImage(baseUrl,r.id,true)" aria-label="下载照片" title="下载照片"><ArrowDownToLine :size="15"/></a>
            </template><small v-else>{{ unavailable[r.photo_status] }}</small></td>
          </tr></tbody>
        </table>
      </div>
      <div v-else class="inspection-empty" role="status">{{ busy ? '正在读取通行记录…' : '暂无符合条件的车辆通行记录' }}</div>
      <nav v-if="result && pages > 1" class="inspection-pagination">
        <button class="secondary-button" :disabled="busy || result.page <= 1" @click="load(result.page-1,applied)"><ChevronLeft :size="14"/>上一页</button>
        第 {{ result.page }} / {{ pages }} 页
        <button class="secondary-button" :disabled="busy || result.page >= pages" @click="load(result.page+1,applied)">下一页<ChevronRight :size="14"/></button>
      </nav>
    </section>
    <dialog ref="photo" class="modal zoom" @close="selected=undefined">
      <template v-if="selected">
        <div class="modal-heading">
          <h2>{{ selected.source_name }} · 车辆 #{{ selected.target_id }} · {{ selected.speed_kmh.toFixed(2) }} km/h</h2>
          <button class="icon-button" aria-label="关闭照片" @click="photo?.close()"><X :size="18"/></button>
        </div>
        <GatePhotos v-if="selected.photos" :key="selected.id" :base-url="baseUrl" :record-id="selected.id" :photos="selected.photos" />
        <p v-else-if="photoError" role="alert">照片不存在或已清理，请刷新记录。</p>
        <a v-else :href="api.passageImage(baseUrl,selected.id)" target="_blank" rel="noreferrer">
          <img :src="api.passageImage(baseUrl,selected.id)" alt="车辆通行抓拍，点击查看原尺寸" @error="photoError=true"/>
        </a>
        <header><span>{{ selected.passed_at.replace('T',' ') }} · {{ direction(selected) }}</span>
          <a v-if="!selected.photos && !photoError" class="secondary-button" :href="api.passageImage(baseUrl,selected.id,true)"><ArrowDownToLine :size="15"/>下载照片</a>
        </header>
      </template>
    </dialog>
  </div>
</template>

<style scoped>
.passages { font-size:12px; color:#403741; font-variant-numeric:tabular-nums }
.filters,header { display:flex; flex-wrap:wrap; align-items:end; gap:10px }
.filters label { display:grid; gap:6px; font-size:12px; color:#6f626c }
.filters input,.filters select { width:auto; max-width:205px; height:34px; font-size:12px; background:#fff }
.secondary-button,.primary-button { height:34px; display:inline-flex; align-items:center; gap:6px; font-size:12px; text-decoration:none }
.totals { display:grid; grid-template-columns:repeat(6,1fr); margin:20px 0 10px; padding:16px 0; border:1px solid #e8e3e6; border-radius:9px; background:#fcfafb }
.totals div { padding:0 16px; border-left:1px solid #e8e3e6 }
.totals div:first-child { border:0 }
.totals span { display:block; margin-bottom:7px; color:#736472 }
.totals strong { font-size:23px; font-weight:650 }
.totals div:nth-child(3) strong,.over,[role=alert] { color:#b02037 }
.totals div:nth-child(2) strong,.normal { color:#08734f }
header { align-items:center; padding:10px 0; color:#736472 }
header span { margin-right:auto }
.scroll { overflow:auto; max-height:48vh; border:1px solid #ebe5e8; border-radius:7px }
table { border-collapse:collapse; width:100%; white-space:nowrap; text-align:left }
th { position:sticky; top:0; background:#f7f4f6; font-weight:600; z-index:1 }
td,th { padding:11px 12px; border-bottom:1px solid #f0ecee; max-width:180px; overflow:hidden; text-overflow:ellipsis }
td small { display:block; margin-top:3px; color:#796e78; font-size:11px }
td a { vertical-align:middle; margin-left:8px; color:#881c32 }
tr:hover { background:#fdf9fa }
.state { border-radius:4px; padding:3px 7px; background:#e5f6ef }
.state.over { background:#ffebee }
.zoom { width:min(1200px,95vw); max-width:95vw; max-height:92vh; overflow:auto }
.zoom img { display:block; width:100%; object-fit:contain; max-height:68vh }
@media(max-width:900px) { .totals { grid-template-columns:repeat(3,1fr); row-gap:16px } .totals strong { font-size:18px } }
</style>
