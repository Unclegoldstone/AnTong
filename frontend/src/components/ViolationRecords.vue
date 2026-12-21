<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight, Expand, FolderOpen, RefreshCw, X } from 'lucide-vue-next'
import { api, ApiError } from '../api'
import { flushReviewEdits, reviewShortcut, reviewState, reviewSummary, toggleReview,
  type HistoryFilters, type ReviewEdit, type ReviewMove } from '../attireReview'
import GatePhotos from './GatePhotos.vue'
import PersonReviewCard from './PersonReviewCard.vue'
import type { Box, ReviewLabel, ViolationRecord } from '../types'

const props = defineProps<{ baseUrl: string }>()
const emit = defineEmits<{ reviewed: [] }>()
const dialog = ref<HTMLDialogElement>()
const records = ref<ViolationRecord[]>([])
const selected = ref<ViolationRecord>()
const options = ref<Awaited<ReturnType<typeof api.violationOptions>>>({ sources: [], dates: [], increments: [] })
const defaults = { source: '', date: '', increment: '', category: '', pending_only: false }
const filters = ref({ ...defaults })
const page = ref(1)
const total = ref(0)
const pendingRecords = ref(0)
const pendingPeople = ref(0)
const loading = ref(false)
const edits = ref(new Map<number, ReviewEdit>())
const saving = computed(() => edits.value.size > 0)
const busy = computed(() => loading.value || saving.value)
const reviewErrors = ref<Record<number, string>>({})
const reviewNotice = ref('')
const ppe = 'increment_001_ppe'
const isPPE = computed(() => selected.value?.increment_id === ppe)
const allowPending = computed(() => (!filters.value.increment || filters.value.increment === ppe)
  && !['intrusion', 'overspeed'].includes(filters.value.category))
const error = ref('')
const historyFilters = ref<HistoryFilters>()
const single = computed(() => !!historyFilters.value)
const navigationHint = ref('')
let afterSave: ReviewMove | undefined
const greenBoxKey = 'antong:violations:showNonViolationBoxes'
const showGreenBoxes = ref(false)
try {
  showGreenBoxes.value = localStorage.getItem(greenBoxKey) === 'true'
} catch { /* 浏览器禁用存储时仍可在本页切换。 */ }
watch(showGreenBoxes, enabled => {
  try { localStorage.setItem(greenBoxKey, String(enabled)) } catch { /* 仅本页生效。 */ }
})
const pages = computed(() => Math.max(1, Math.ceil(total.value / 30)))
const categories: Record<string, string> = {
  improper_attire: '不规范着装', intrusion: '危险区入侵', overspeed: '车辆超速',
  no_hardhat: '未戴安全帽（历史）', no_safety_vest: '未穿安全服（历史）',
}
let requestId = 0
let optionsRequestId = 0
watch(() => selected.value?.id, () => {
  reviewErrors.value = {}
  navigationHint.value = ''
})

function time(record: ViolationRecord) {
  if (record.photos && record.passage?.passed_at) return record.passage.passed_at.replace('T', ' ')
  if (record.timestamp.value) return record.timestamp.value.replace('T', ' ').slice(0, 19)
  if (record.video_seconds != null) return '视频第 ' + record.video_seconds.toFixed(2) + ' 秒'
  return record.saved_at.replace('T', ' ').slice(0, 19)
}
function category(record: ViolationRecord) {
  const label = record.categories.map(key => categories[key] || key).join('、')
  return record.passage?.record_no ? label + ' · 记录号 ' + record.passage.record_no : label
}
function boxStyle([x1, y1, x2, y2]: Box) {
  return { left: x1 * 100 + '%', top: y1 * 100 + '%', width: (x2 - x1) * 100 + '%', height: (y2 - y1) * 100 + '%' }
}
function onReviewKey(event: KeyboardEvent) {
  if (!dialog.value?.open || !selected.value || !allowPending.value) return
  const move = reviewShortcut(event)
  if (!move) return
  event.preventDefault()
  if (event.repeat || loading.value) return
  if (saving.value) {
    afterSave = move
    navigationHint.value = '正在保存，完成后切换…'
    return
  }
  if (Object.keys(reviewErrors.value).length) {
    navigationHint.value = '请先核对未保存的复核结果'
    return
  }
  void load(page.value, false, true, move)
}

async function load(nextPage = 1, updateOptions = false, keepDetail = false, move?: ReviewMove): Promise<void> {
  const id = ++requestId
  loading.value = !keepDetail || !!move
  navigationHint.value = ''
  reviewNotice.value = ''
  if (!allowPending.value) filters.value.pending_only = false
  error.value = ''
  if (!keepDetail) reviewErrors.value = {}
  if (updateOptions) {
    const optionsId = ++optionsRequestId
    void api.violationOptions(props.baseUrl).then(value => {
      if (optionsId === optionsRequestId) options.value = value
    }).catch(() => { /* 即使筛选选项不可用，仍然展示可读取的证据。 */ })
  }
  try {
    const anchor = selected.value?.id
    let target: ViolationRecord | null | undefined
    if (move && anchor && historyFilters.value) {
      target = await api.inspectionNeighbor(props.baseUrl, historyFilters.value, anchor, move)
      if (id !== requestId) return
    } else {
      const result = await api.violations(props.baseUrl, {
        ...filters.value, page: nextPage, ...(move ? { anchor_id: anchor, move } : {}),
      })
      if (id !== requestId) return
      const last = Math.max(1, Math.ceil(result.total / 30))
      if (!move && nextPage > last) return load(last, false, keepDetail)
      records.value = result.items
      total.value = result.total
      pendingRecords.value = result.pending_records
      pendingPeople.value = result.pending_people
      page.value = result.page
      // 仅刷新列表时保留已审详情，只有主动切换才选择其他记录。
      const match = result.items.find(record => record.id === anchor)
      selected.value = match ?? (keepDetail ? selected.value : result.items[0])
      target = result.selected
    }
    if (move) {
      if (target === undefined) throw new Error('请更新复核服务')
      if (!target) {
        navigationHint.value = move === 'next_pending' ? '没有下一条待复核记录' : '没有上一条已复核记录'
        return
      }
      selected.value = target
      await nextTick()
      if (id !== requestId) return
      dialog.value?.querySelector('.evidence-record[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  } catch (reason) {
    if (id !== requestId) return
    if (move) {
      navigationHint.value = '切换失败，请重试'
      return
    }
    if (keepDetail) {
      reviewNotice.value = '待复核列表刷新失败，请稍后刷新。'
      return
    }
    error.value = reason instanceof Error ? reason.message : '读取违规记录失败'
    records.value = []
    selected.value = undefined
    total.value = 0
  } finally {
    if (id === requestId) loading.value = false
  }
}
async function chooseReview(index: number, key: ReviewLabel) {
  const record = selected.value
  if (loading.value || !record || record.increment_id !== ppe) return
  const review = record.person_reviews?.[index]
  const current = edits.value.get(index)
  const previous = current?.labels ?? review?.labels ?? []
  const labels = toggleReview(previous, key)
  if (labels === previous) return

  if (!afterSave) navigationHint.value = ''
  const running = saving.value
  delete reviewErrors.value[index]
  edits.value.set(index, { labels, revision: current?.revision ?? review?.revision ?? 0 })
  if (running) return

  // 同一帧的写入按顺序执行，避免整条记录的响应相互覆盖。
  const id = ++requestId
  const base = props.baseUrl
  await flushReviewEdits(edits.value, async (person, edit) => {
    const updated = await api.reviewPerson(base, record.id, person, edit.labels, edit.revision)
    const saved = updated.person_reviews?.[person]
    if (!saved) throw new Error('未收到复核结果')
    selected.value = updated
    return saved
  }, (person, reason) => {
    reviewErrors.value[person] = reason instanceof ApiError && reason.status === 409
      ? '其他人已修改此项，请核对最新结果后重新选择。'
      : '未能确认保存结果，请核对后重选。'
  })
  if (id !== requestId) return
  if (Object.keys(reviewErrors.value).length) {
    afterSave = undefined
    navigationHint.value = '请先核对未保存的复核结果'
    // 已被其他人审完的记录会退出待复核列表，必须单独核对当前详情。
    try {
      const latest = await api.violation(base, record.id)
      if (id !== requestId || selected.value?.id !== record.id) return
      selected.value = latest
    } catch {
      if (id !== requestId || selected.value?.id !== record.id) return
      reviewNotice.value = '暂时无法获取最新结果，请重新打开记录核对。'
      return
    }
  }
  emit('reviewed')
  const move = afterSave
  afterSave = undefined
  if (move || !single.value) void load(page.value, false, true, move)
}
function open(record?: ViolationRecord, scope?: HistoryFilters) {
  reviewNotice.value = ''
  navigationHint.value = ''
  historyFilters.value = record ? (scope ?? { source: '', date: '', task_id: '' }) : undefined
  selected.value = record
  error.value = ''
  records.value = []
  total.value = 0
  pendingRecords.value = pendingPeople.value = 0
  page.value = 1
  filters.value = { ...defaults }
  options.value = { sources: [], dates: [], increments: [] }
  dialog.value?.showModal()
  // 勾选后原复选框会变为禁用，浏览器可能把键盘焦点移回页面。
  window.addEventListener('keydown', onReviewKey)
  if (!record) void load(1, true)
}
function closed() {
  window.removeEventListener('keydown', onReviewKey)
  afterSave = undefined
  requestId++
  optionsRequestId++
  loading.value = false
  records.value = []
  selected.value = undefined
}
onBeforeUnmount(() => window.removeEventListener('keydown', onReviewKey))
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" aria-labelledby="violation-title" class="modal evidence-modal" :class="{ single }" @close="closed"
          @cancel="saving && $event.preventDefault()">
    <div class="modal-heading">
      <h2 id="violation-title">
        <FolderOpen :size="19" />违规记录
        <template v-if="!single && !error && !loading">
          <span>共 {{ total }} 条</span>
          <span v-if="allowPending" class="pending-count" role="status">
            着装待复核 {{ pendingRecords }} 条 · {{ pendingPeople }} 人次
          </span>
        </template>
      </h2>
      <div v-if="selected && allowPending" class="review-shortcuts">
        <span v-if="navigationHint" role="status">{{ navigationHint }}</span>
        <span><kbd>↑</kbd> 上一条已复核</span>
        <span><kbd>↓</kbd> 下一条待复核</span>
      </div>
      <button type="button" aria-label="关闭违规记录" class="icon-button" :disabled="saving" @click="dialog?.close()"><X :size="18" /></button>
    </div>
    <fieldset v-if="!single" class="evidence-filters" :disabled="saving">
      <select v-model="filters.source" aria-label="输入源" @change="load()">
        <option value="">全部输入源</option>
        <option v-for="s in options.sources" :key="s.source_code" :value="s.source_code">{{ s.source_code }} · {{ s.source_name }}</option>
      </select>
      <select v-model="filters.date" aria-label="日期" @change="load()">
        <option value="">全部日期</option>
        <option v-for="d in options.dates" :key="d" :value="d">{{ d === 'unknown_date' ? '日期未识别' : d }}</option>
      </select>
      <select v-model="filters.increment" aria-label="增量" @change="load()">
        <option value="">全部增量</option>
        <option value="increment_001_ppe">增量 1 · 着装</option>
        <option value="increment_003_danger_area">增量 3 · 入侵</option>
        <option value="increment_004_vehicle_speed">增量 4 · 超速</option>
      </select>
      <select v-model="filters.category" aria-label="违规类别" @change="load()">
        <option value="">全部违规类别</option>
        <option v-for="(name, key) in categories" :key="key" :value="key">{{ name }}</option>
      </select>
      <label v-if="allowPending" class="pending-only">
        <input v-model="filters.pending_only" type="checkbox" @change="load()" />只看待复核
      </label>
      <button type="button" class="secondary-button" :disabled="busy" @click="load(page, true)"><RefreshCw :size="14" :class="{ spin: busy }" />刷新</button>
    </fieldset>
    <p v-if="reviewNotice" class="evidence-green-note" role="alert">{{ reviewNotice }}</p>
    <p v-if="error" class="evidence-empty" role="alert">{{ error }}</p>
    <p v-else-if="busy && !selected" class="evidence-empty" role="status">正在读取违规记录…</p>
    <p v-else-if="!selected" class="evidence-empty" role="status">{{ filters.pending_only ? '当前筛选范围内没有待复核的着装记录' : '暂无符合条件的违规记录' }}</p>
    <div v-else class="evidence-workspace" :aria-busy="busy">
      <section v-if="!single" class="evidence-browser" aria-label="违规记录列表">
        <div :key="page" class="evidence-list">
          <p v-if="filters.pending_only && !records.length" class="evidence-empty" role="status">当前筛选范围内没有待复核的着装记录</p>
          <button v-for="record in records" :key="record.id" type="button" class="evidence-record"
            :aria-pressed="selected.id === record.id" :disabled="busy" @click="selected = record">
            <span v-if="record.photo_status && record.photo_status !== 'saved'">无照片</span>
            <img v-else :src="api.violationImage(baseUrl, record.id)" alt="" loading="lazy" />
            <span>
              <b>{{ record.source_name }}</b><time>{{ time(record) }}</time>
              <small v-if="record.increment_id === ppe" :class="{ pending: record.pending_people, cleared: record.person_reviews?.length && record.person_reviews.every(r => reviewState(r) === 'compliant') }">
                着装 · {{ reviewSummary(record) }}
              </small>
              <small v-else>{{ category(record) }}</small>
            </span>
          </button>
        </div>
        <nav v-if="pages > 1" aria-label="记录翻页">
          <button type="button" class="icon-button" aria-label="上一页" :disabled="busy || page <= 1" @click="load(page - 1)"><ChevronLeft :size="16" /></button>
          {{ page }} / {{ pages }}
          <button type="button" class="icon-button" aria-label="下一页" :disabled="busy || page >= pages" @click="load(page + 1)"><ChevronRight :size="16" /></button>
        </nav>
      </section>
      <section :key="selected.id" class="evidence-detail" aria-label="违规记录详情">
        <header>
          <h3>{{ selected.source_code }} · {{ selected.source_name }}</h3>
          <time>{{ time(selected) }}</time>
          <span>{{ isPPE ? '着装初筛 · ' + reviewSummary(selected) : category(selected) }}</span>
          <strong v-if="selected.increment_id === 'increment_004_vehicle_speed'">{{ selected.passage ? '区间 ' + selected.passage.speed_kmh.toFixed(2) + ' km/h · 限速 ' + selected.passage.limit_kmh + ' · 超 ' + selected.passage.excess_kmh.toFixed(2) + ' km/h' : selected.output.annotations[0]?.label }}</strong>
          <label v-else class="evidence-green-toggle">
            <input v-model="showGreenBoxes" type="checkbox" />
            {{ isPPE ? '显示其他人员绿框' : '未违规人员绿框' }}
          </label>
        </header>
        <p v-if="selected.increment_id !== 'increment_004_vehicle_speed' && showGreenBoxes && !selected.non_violation_boxes?.length" class="evidence-green-note" role="status">
          {{ selected.non_violation_boxes ? '本帧未检测到其他人员' : '这条记录未保存其他人员的位置，无法显示绿框' }}
        </p>
        <p v-if="selected.photo_status && selected.photo_status !== 'saved'" class="evidence-empty">
          {{ selected.photo_status === 'expired' ? '照片已按保留期限清理' : selected.photo_status === 'disabled' ? '本次通行仅记录数据' : '本次通行未取得有效照片' }}
        </p>
        <GatePhotos v-else-if="selected.photos" :key="selected.id" :base-url="baseUrl" :record-id="selected.id" :photos="selected.photos"/>
        <template v-else>
        <div class="evidence-frame">
          <a :href="api.violationImage(baseUrl, selected.id)" target="_blank" rel="noreferrer" aria-label="查看完整违规帧原图"
             :style="{ aspectRatio: selected.width / selected.height, width: 'min(100%, ' + (isPPE ? 34 : 46) * selected.width / selected.height + 'vh)' }">
            <img :src="api.violationImage(baseUrl, selected.id)" alt="违规帧" />
            <template v-if="showGreenBoxes">
              <span v-for="(coords, index) in selected.non_violation_boxes" :key="'green-' + index"
                    class="evidence-box non-violation" :style="boxStyle(coords)" aria-hidden="true"></span>
            </template>
            <span v-if="selected.increment_id !== 'increment_004_vehicle_speed'" v-for="(box, index) in selected.output.annotations" :key="index" class="evidence-box"
                  :class="isPPE ? reviewState(selected.person_reviews?.[index]) : ''" :style="boxStyle(box.coordinates)">
              <b v-if="isPPE || selected.output.annotations.length > 1">{{ index + 1 }}</b>
            </span>
            <Expand class="expand-frame" :size="17" />
          </a>
        </div>
        <h4 v-if="isPPE">着装复核 <span>点击即自动保存。两项违规可同时选择，合规单选。</span></h4>
        <h4 v-else>违规对象截图 <span>{{ selected.output.annotations.length }}</span></h4>
        <div v-if="isPPE && selected.output.annotations.length" class="review-grid">
          <PersonReviewCard v-for="(box, index) in selected.output.annotations" :key="index"
            :index="index" :box="box" :image="api.violationPerson(baseUrl, selected.id, index)"
            :review="selected.person_reviews?.[index]" :busy="loading" :draft="edits.get(index)?.labels"
            :message="reviewErrors[index]" @choose="chooseReview(index, $event)" />
        </div>
        <div v-else-if="selected.output.annotations.length" class="evidence-people">
          <a v-for="(box, index) in selected.output.annotations" :key="box.id"
             :href="api.violationPerson(baseUrl, selected.id, index)" target="_blank" rel="noreferrer">
            <img :src="api.violationPerson(baseUrl, selected.id, index)" :alt="'违规对象截图 ' + (index + 1)" loading="lazy" />
            <b v-if="selected.output.annotations.length > 1">{{ index + 1 }}</b>
          </a>
        </div>
        <p v-else>这条记录没有可用的对象位置。</p>
        </template>
      </section>
    </div>
  </dialog>
</template>

<style scoped>
.evidence-modal { width:min(1380px,96vw); max-width:96vw; height:92vh; max-height:92vh; padding:22px; overflow:auto }
.evidence-modal[open], .evidence-browser { display:flex; flex-direction:column }
.evidence-modal.single { width:min(980px,96vw) }
.modal-heading { flex-wrap:wrap; gap:8px 14px }
.modal-heading h2 { flex-wrap:wrap; row-gap:5px }
.review-shortcuts { display:flex; align-items:center; gap:5px 14px; flex-wrap:wrap; margin-left:auto; color:#745e6b; font-size:12px }
.review-shortcuts span { white-space:nowrap }
.review-shortcuts [role=status] { color:var(--wine) }
.review-shortcuts kbd { display:inline-block; text-align:center; min-width:21px; padding:2px 4px; border:1px solid var(--border); border-radius:4px; font:600 13px/1.2 sans-serif; color:var(--wine); background:#faf7f8 }
@media(max-width:880px) {
  .review-shortcuts { order:1; flex-basis:100% }
  .modal-heading h2 { flex:1 }
}
.modal-heading h2 span, h4 span, time, nav { font-weight:400; font-size:12px; color:#877882 }
.modal-heading h2 .pending-count { color:#955100; background:#fff5e1; border-radius:5px; padding:4px 9px; font-weight:500 }
.pending-only { display:flex; align-items:center; gap:5px; padding:5px; font-size:12px; cursor:pointer }
.pending-only input[type=checkbox] { margin:0; width:14px; height:14px; padding:0; cursor:pointer; accent-color:var(--wine) }
.evidence-filters { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:0 0 15px; border:0; margin:0; min-width:0 }
.evidence-filters select { width:auto; min-width:114px; max-width:min(100%,230px); height:34px; background:white }
.evidence-filters button, nav { display:flex; align-items:center; justify-content:center; gap:7px; height:34px; font-size:12px }
.evidence-filters button { margin-left:auto }
.evidence-empty { margin:auto; padding:40px; text-align:center }
.evidence-empty[role="alert"] { color:var(--wine) }
.evidence-workspace { display:grid; grid-template-columns:clamp(280px,26%,360px) 1fr; gap:18px; flex:1; min-height:0 }
.single .evidence-workspace { grid-template-columns:1fr }
.evidence-browser, .evidence-detail { min-width:0; min-height:0 }
.evidence-detail, .evidence-list { overflow:auto; overscroll-behavior:contain; scrollbar-width:thin; padding-right:5px }
.evidence-list { flex:1 }
.evidence-record { display:flex; align-items:center; gap:10px; width:100%; border:1px solid var(--border); border-radius:7px; padding:8px; margin-bottom:7px; text-align:left; background:#fff }
.evidence-record:hover { background:#fbf8fa }
.evidence-record[aria-pressed="true"] { border-color:var(--wine); background:#fcf4f6 }
.evidence-record img { width:36%; aspect-ratio:16/10; object-fit:contain; background:#201f23; border-radius:4px }
.evidence-record span { display:grid; min-width:0; gap:5px; color:#513640; font-size:13px }
.evidence-record b, .evidence-record small { overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.evidence-record small, .evidence-detail header span { color:var(--wine); font-size:11px }
.evidence-record .pending { color:#975600 }
.evidence-record .cleared { color:#147547 }
.evidence-record time { font-size:11px }
.evidence-detail header { display:flex; align-items:center; flex-wrap:wrap; gap:6px 14px; min-height:24px; margin-bottom:8px }
.evidence-detail h3 { font-size:14px; overflow-wrap:anywhere }
.evidence-detail header span { margin-left:auto }
.evidence-green-toggle { display:inline-flex; align-items:center; gap:6px; min-height:24px; font-size:12px; white-space:nowrap; cursor:pointer }
.evidence-green-toggle input[type="checkbox"] { margin:0; padding:0; width:14px; height:14px; min-height:0; accent-color:#15803d; cursor:pointer }
.evidence-green-note { margin:0 0 8px; color:#786b72; font-size:12px; text-align:right }
.evidence-frame { border-radius:7px; background:#1b2021; display:flex; justify-content:center; overflow:hidden }
.evidence-frame a, .evidence-people a { display:block; position:relative; overflow:hidden }
.evidence-frame img, .evidence-people img { width:100%; height:100%; display:block; object-fit:contain }
.expand-frame { position:absolute; top:10px; right:10px; color:white; filter:drop-shadow(0 0 3px #000) }
.evidence-box { position:absolute; border:2px solid #f43131; pointer-events:none }
.evidence-box.non-violation, .evidence-box.compliant { border-color:#16a34a }
.evidence-box.compliant b { background:#147547 }
.evidence-box.pending { border-color:#ffa800 }
.evidence-box.pending b { background:#995500 }
.evidence-box b, .evidence-people b { position:absolute; top:0; left:0; font-size:11px; color:#fff; padding:2px 5px; background:#b72533; border-bottom-right-radius:4px }
.evidence-detail h4 { display:flex; flex-wrap:wrap; gap:6px 10px; align-items:center; margin:11px 0 8px; font-size:13px }
.review-grid { display:grid; gap:10px; grid-template-columns:repeat(auto-fill,minmax(min(100%,282px),1fr)) }
.evidence-people { display:grid; grid-template-columns:repeat(auto-fill,minmax(109px,1fr)); gap:10px }
.evidence-people a { height:clamp(110px,17vh,195px); border-radius:6px; background:#f3f1f3; border:1px solid var(--border) }
.evidence-people a:hover { border-color:var(--wine) }
@media(max-width:780px) {
  .evidence-modal { padding:14px }
  .evidence-filters { gap:6px; padding-bottom:10px }
  .evidence-filters select { min-width:0; flex:1 1 112px }
  .evidence-workspace { display:flex; flex-direction:column; gap:10px }
  .evidence-browser { flex:none }
  .evidence-list { display:flex; gap:8px; flex:auto; overflow-x:auto; padding:0 }
  .evidence-record { flex:0 0 225px; margin-bottom:1px }
  .evidence-detail { flex:1 }
}
</style>
