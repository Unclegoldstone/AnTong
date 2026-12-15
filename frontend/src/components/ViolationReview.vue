<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronLeft, ChevronRight, FolderOpen, RefreshCw, X } from 'lucide-vue-next'
import { api } from '../api'
import { normalizeDisplaySettings } from '../lib'
import AnnotationSettings from './AnnotationSettings.vue'
import SnapshotImage from './SnapshotImage.vue'
import InspectionHistory from './InspectionHistory.vue'
import type { DisplaySettings, IncrementSnapshot, ViolationRecord } from '../types'
const props=defineProps<{ baseUrl: string; display?: DisplaySettings }>()
const dialog=ref<HTMLDialogElement>()
const showHistory=ref(false)
const historyLoaded=ref(false)
const records=ref<ViolationRecord[]>([]),selected=ref<ViolationRecord>()
const options=ref<{sources:{source_code:string;source_name:string}[];dates:string[];increments:string[]}>({sources:[],dates:[],increments:[]})
const source=ref(''),date=ref(''),increment=ref(''),status=ref(''),category=ref('')
const page=ref(1),total=ref(0),busy=ref(false),saving=ref(false),error=ref(''),message=ref('')
const reviewStatus=ref('pending'),note=ref('')
const display=ref<DisplaySettings>(normalizeDisplaySettings(props.display))
const annotationClasses=computed(()=>selected.value?.output.annotations.map(a=>a.class_name) || [])
const labels:Record<string,string>={pending:'待审阅',confirmed:'确认违规',false_positive:'误报'}
const categories:Record<string,string>={improper_attire:'不规范着装',intrusion:'危险区入侵',no_hardhat:'未戴安全帽（历史记录）',no_safety_vest:'未穿安全服（历史记录）'}
const pages=computed(()=>Math.max(1,Math.ceil(total.value/30)))
const snapshot=computed<IncrementSnapshot|undefined>(()=>selected.value?{
  image:api.violationImage(props.baseUrl,selected.value.id),width:selected.value.width,height:selected.value.height,
  capturedAt:selected.value.saved_at,mediaTime:selected.value.video_seconds||0,cycle:selected.value.cycle_index,output:selected.value.output,
}:undefined)

function time(record:ViolationRecord) {
  if(record.timestamp.value)return record.timestamp.value.replace('T',' ')
  return `日期未识别 · 视频第 ${(record.video_seconds||0).toFixed(2)} 秒`
}
function choose(record:ViolationRecord) {selected.value=record;reviewStatus.value=record.review.status;note.value=record.review.note;message.value=''}
function reviewInspection(record: ViolationRecord) {
  choose(record)
  showHistory.value=false
}
function equipment(helmet: boolean|null, vest: boolean|null) {
  const hat = helmet == null ? '安全帽待确认' : helmet ? '已戴安全帽' : '未戴安全帽'
  const jacket = vest == null ? '背心待确认' : vest ? '已穿背心' : '未穿背心'
  return [hat, jacket].join(' · ')
}
async function load(reset=false) {
  if(reset)page.value=1
  busy.value=true;error.value=''
  try {
    const result=await api.violations(props.baseUrl,{source:source.value,date:date.value,increment:increment.value,status:status.value,category:category.value,page:page.value})
    records.value=result.items;total.value=result.total
    if(reset)selected.value=undefined
  }catch(e){error.value=e instanceof Error?e.message:'读取记录失败'}finally{busy.value=false}
}
async function open() {
  showHistory.value=false
  historyLoaded.value=false
  dialog.value?.showModal();message.value=''
  try{options.value=await api.violationOptions(props.baseUrl)}catch(e){error.value=String(e)}
  await load(true)
}
async function refresh() {
  await load()
  if(selected.value){try{choose(await api.violation(props.baseUrl,selected.value.id))}catch(e){error.value=String(e)}}
}
async function save() {
  if(!selected.value||saving.value)return
  saving.value=true;error.value='';message.value=''
  try{
    const record=await api.reviewViolation(props.baseUrl,selected.value.id,reviewStatus.value,note.value,selected.value.review.revision)
    choose(record);await load();message.value='审阅结果已保存，原图保持不变'
  }catch(e){error.value=e instanceof Error?e.message:'保存失败'}finally{saving.value=false}
}
async function turn(delta:number){page.value+=delta;await load()}
defineExpose({open})
</script>
<template>
  <dialog ref="dialog" class="modal violation-review-modal">
    <div class="modal-heading"><h2><FolderOpen :size="19" />违规记录与审阅</h2><button type="button" class="icon-button" aria-label="关闭违规审阅" @click="dialog?.close()"><X :size="18" /></button></div>
    <div class="review-switch" role="group" aria-label="记录类型">
      <button type="button" :aria-pressed="!showHistory" :class="showHistory ? 'secondary-button' : 'primary-button'" @click="showHistory=false">违规审阅</button>
      <button type="button" :aria-pressed="showHistory" :disabled="saving || busy" :class="showHistory ? 'primary-button' : 'secondary-button'" @click="historyLoaded=true; showHistory=true">增量1巡检历史</button>
    </div>
    <InspectionHistory v-if="historyLoaded" v-show="showHistory" :base-url="baseUrl" @review="reviewInspection" />
    <template v-if="!showHistory">
    <p class="review-intro">增量1每次巡检确认违规后保存一次现场证据。增量3只在新报警确认时保存，同帧多个入侵报警共用一张图片。</p>
    <form class="review-filters" @submit.prevent="load(true)">
      <label>输入源<select v-model="source" aria-label="审阅输入源"><option value="">全部输入源</option><option v-for="s in options.sources" :key="s.source_code" :value="s.source_code">{{s.source_code}} · {{s.source_name}}</option></select></label>
      <label>日期<select v-model="date" aria-label="审阅日期"><option value="">全部日期</option><option v-for="d in options.dates" :key="d" :value="d">{{d==='unknown_date'?'日期未识别':d}}</option></select></label>
      <label>增量<select v-model="increment" aria-label="审阅增量"><option value="">全部增量</option><option value="increment_001_ppe">增量1 · 不规范着装</option><option value="increment_003_danger_area">增量3 · 危险区入侵</option></select></label>
      <label>违规类别<select v-model="category" aria-label="审阅违规类别"><option value="">全部类别</option><option v-for="(name,key) in categories" :key="key" :value="key">{{name}}</option></select></label>
      <label>审阅状态<select v-model="status" aria-label="审阅状态筛选"><option value="">全部状态</option><option v-for="(name,key) in labels" :key="key" :value="key">{{name}}</option></select></label>
      <button type="submit" class="primary-button" :disabled="busy">筛选</button><button type="button" class="secondary-button" :disabled="busy" @click="refresh"><RefreshCw :size="14" />重新加载</button>
    </form>
    <p v-if="error" class="review-error" role="alert">{{error}}</p><p v-if="message" class="review-success" role="status">{{message}}</p>
    <div class="review-workspace">
      <section class="review-browser" aria-label="违规记录列表">
        <div class="review-list-meta"><span>{{busy?'正在读取…':`共 ${total} 条记录`}}</span><span>原图 + 检测数据</span></div>
        <div class="review-grid"><button v-for="record in records" :key="record.id" type="button" class="review-record" :class="{selected:selected?.id===record.id}" :aria-label="'查看记录 '+record.id" @click="choose(record)">
          <img :src="api.violationImage(baseUrl,record.id)" alt="违规原始快照缩略图" loading="lazy" :draggable="false" />
          <div><b>{{record.source_code}} · {{record.source_name}}</b><time>{{time(record)}}</time><span>{{record.categories.map(c=>categories[c]||c).join('、')}}</span><span class="review-record-foot"><small>[{{record.tag}}]</small><i :class="record.review.status">{{labels[record.review.status]}}</i></span></div>
        </button></div>
        <p v-if="!busy&&!records.length" class="review-empty">暂无符合条件的记录。启用记录后，增量1违规快照和增量3新增确认报警自动保存。</p>
        <div class="review-pagination"><button type="button" class="secondary-button" :disabled="busy||page<=1" @click="turn(-1)"><ChevronLeft :size="14" />上一页</button><span>{{page}} / {{pages}}</span><button type="button" class="secondary-button" :disabled="busy||page>=pages" @click="turn(1)">下一页<ChevronRight :size="14" /></button></div>
      </section>
      <section class="review-detail" aria-label="违规记录详情">
        <template v-if="selected&&snapshot">
          <div class="review-detail-heading"><h3>{{selected.source_code}} · {{selected.increment_id === 'increment_003_danger_area' ? '增量3' : '增量1'}}</h3><label><input v-model="display.enabled" type="checkbox" />显示检测标记</label></div>
          <details class="review-annotation-settings"><summary>画面标记设置</summary><AnnotationSettings v-model="display" :class-names="annotationClasses" /><p class="modal-hint">仅调整审阅画面的显示，不影响输入源配置、原图与违规记录。</p></details>
          <SnapshotImage :snapshot="snapshot" :display="display" />
          <div class="review-detail-meta"><time>{{time(selected)}}</time><span :class="{unreliable:selected.timestamp.source!=='ocr'}">{{selected.timestamp.source==='ocr'?'画面OCR时间':selected.timestamp.source==='system_fallback'?'OCR失败 · 使用系统采集时间':'OCR失败 · 日期未识别'}}</span><span v-if="selected.video_seconds!==null">视频第 {{selected.video_seconds.toFixed(2)}} 秒 · 第 {{selected.cycle_index}} 轮</span><span>系统保存于 {{selected.saved_at.replace('T',' ')}}</span></div>
          <div class="snapshot-metrics"><div v-for="metric in selected.output.statistics.filter(m=>m.display!==false)" :key="metric.key"><span>{{metric.name}}</span><b>{{metric.value}}<small>{{metric.unit}}</small></b></div></div>
          <div v-if="selected.increment_id==='increment_003_danger_area'" class="review-ocr"><p v-for="alarm in selected.output.alarms || []" :key="alarm.id">{{alarm.region_name}} · 人员ID {{alarm.target_id}} · {{selected.source_type==='file' ? '视频第 '+(alarm.video_seconds ?? selected.video_seconds ?? 0).toFixed(2)+' 秒' : alarm.occurred_at?.replace('T',' ')}}</p></div>
          <details class="review-ocr"><summary>时间识别详情</summary><p>OCR原文：{{selected.timestamp.ocr_text||'未识别到文字'}}</p><p v-if="selected.timestamp.error">{{selected.timestamp.error}}</p><p>原始视频：{{selected.source_file||'本机摄像头'}} · 模型版本 {{selected.model_version||'未提供'}}</p></details>
          <div class="review-downloads"><a :href="api.violationImage(baseUrl,selected.id)" target="_blank" rel="noreferrer">查看完整原图</a><a v-if="selected.overview_path" :href="api.violationOverview(baseUrl,selected.id)" target="_blank" rel="noreferrer">查看标注全景</a><a :href="api.violationMetadata(baseUrl,selected.id)">下载JSON</a></div>
          <div v-if="selected.person_images?.length" class="person-images" aria-label="违规人员证据">
            <a v-for="(person,index) in selected.person_images" :key="person.annotation_id" :href="api.violationPerson(baseUrl,selected.id,index)" target="_blank" rel="noreferrer">
              <img :src="api.violationPerson(baseUrl,selected.id,index)" loading="lazy" :alt="'违规人员局部图 ' + (index+1)" />
              <span>#{{ index+1 }} <template v-if="person.target_id">· 人员 {{ person.target_id }}</template></span>
              <span>{{ equipment(person.helmet,person.vest) }}</span>
            </a>
          </div>
          <form class="review-form" @submit.prevent="save"><label>审阅结论<select v-model="reviewStatus" aria-label="审阅结论"><option v-for="(name,key) in labels" :key="key" :value="key">{{name}}</option></select></label><label>备注<textarea v-model="note" maxlength="2000" rows="3" aria-label="审阅备注" placeholder="填写误报原因或审阅说明"></textarea></label><button class="primary-button" :disabled="saving"><Check :size="15" />{{saving?'正在保存…':'保存审阅结果'}}</button></form>
          <details v-if="selected.review.history.length" class="review-ocr"><summary>审阅历史（{{selected.review.history.length}}）</summary><p v-for="(entry,i) in selected.review.history" :key="i">{{entry.at}} · {{labels[entry.to]}} · {{entry.note||'无备注'}}</p></details>
        </template>
        <p v-else class="review-empty">点击左侧记录，查看原图、检测标记并审阅。</p>
      </section>
    </div>
    </template>
  </dialog>
</template>

<style scoped>
.review-switch { display:flex; flex-wrap:wrap; gap:10px }
.review-switch button { min-height:34px; font-size:12px }
.person-images { display:grid; grid-template-columns:repeat(auto-fill,minmax(142px,1fr)); gap:8px; margin-bottom:12px }
.person-images a { display:grid; gap:4px; font-size:11px; color:var(--wine); text-decoration:none; overflow-wrap:anywhere }
.person-images img { width:100%; height:132px; object-fit:contain; background:#f7f1f3; border-radius:5px }
</style>
