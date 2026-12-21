<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { Activity, ArrowDownToLine, ArrowLeft, ArrowRight, Cctv, Check, ChevronDown, CircleStop, Clock3, Expand, Eye, FileVideo, FolderOpen, Info, Layers3, Link2, LoaderCircle, MapPin, Maximize2, Pause, Play, Plus, RefreshCw, ScanEye, Search, Settings, Settings2, SlidersHorizontal, SquareDashed, Trash2, Unplug, Video, Volume2, VolumeX, X } from 'lucide-vue-next'
import GlobalSettings from './components/GlobalSettings.vue'
import TrainingCaptureStatus from './components/TrainingCaptureStatus.vue'
import ViolationRecords from './components/ViolationRecords.vue'
import VehiclePassages from './components/VehiclePassages.vue'
import { CarFront } from 'lucide-vue-next'
import InspectionHistory from './components/InspectionHistory.vue'
import { openCameraPreview } from './cameraPreview'
import { taskRecovery, taskStatusLabel } from './backgroundTasks'
import DetectionOverlay from './components/DetectionOverlay.vue'
import AnnotationSettings from './components/AnnotationSettings.vue'
import SnapshotPanel from './components/SnapshotPanel.vue'
import IndustrialScene from './components/IndustrialScene.vue'
import { api } from './api'
import { useWorkbench } from './composables/useWorkbench'
import { clock, fileSize, normalizedRect, statsCsv, alarmTime, roadIssue, dangerPolygonIssue, validateSettings, inspectionDefaults } from './lib'
import type { Box, Mode, Source, Detection } from './types'

// 暂时隐藏C栏分析统计，恢复时设为true；统计数据仍照常更新。
const showAnalysisStatistics = false
const networkPreview = ref('')
const networkPreviewPaused = ref(false)
let preview: ReturnType<typeof openCameraPreview> | undefined
const networkPreviewError = ref('')


const w = useWorkbench()
const { batchBusy, startableCount, previewStream, cameraMessage, detectingCamera, mode, baseUrl, inputs, cameras, files, increments, selectedId, source, current, tasks, loading, connectionError, toast, runningCount, model, activeModel, locked } = w
const inspectionIssue = computed(() => {
  const draft = current.value?.draft
  return draft?.incrementId === 'increment_001_ppe' ? validateSettings(draft) : null
})
const trackerFields = [
  {key:'track_high_thresh',label:'高分阈值',max:1,step:.01},
  {key:'track_low_thresh',label:'低分阈值',max:1,step:.01},
  {key:'new_track_thresh',label:'新轨迹阈值',max:1,step:.01},
  {key:'match_thresh',label:'关联阈值',max:1,step:.01},
  {key:'track_buffer',label:'轨迹保留帧数',max:1000,step:1},
] as const
const search = ref('')
const visibleInputs = computed(() => inputs.value.filter(s => (s.name + s.location).toLowerCase().includes(search.value.toLowerCase())))
const sourceDialog = ref<HTMLDialogElement>()
const globalSettings = ref<InstanceType<typeof GlobalSettings>>()
const incrementDialog = ref<HTMLDialogElement>()
const returnToIncrementDialog = ref(false)
let incrementDialogSource = ''
function openIncrementSettings(id: string) {
  if (!current.value || locked.value) return
  incrementDialogSource = selectedId.value
  w.selectIncrement(id)
  changeModel()
  incrementDialog.value?.showModal()
}
function closeIncrementSettings() {
  if (returnToIncrementDialog.value || selectedId.value !== incrementDialogSource || !current.value) return
  const task = current.value
  task.algorithmDrafts ||= {}
  task.algorithmDrafts[task.draft.incrementId] = JSON.parse(JSON.stringify(task.draft))
  // 查看未勾选增量的参数，不改变实际启用的增量列表。
  if (!source.value?.incrementIds?.includes(task.draft.incrementId) && source.value?.incrementIds?.length) w.selectIncrement(source.value.incrementIds[0]!)
}
function saveIncrementSettings() {
  if (!current.value || locked.value) return
  const issue = validateSettings(current.value.draft, model.value?.requiresRegion)
  if (issue) return w.notify(issue)
  if (source.value?.incrementIds?.includes(current.value.draft.incrementId)) w.saveSettings()
  else w.notify('参数已保存，勾选该增量后生效')
  incrementDialog.value?.close()
}
function drawIncrementRegion(kind: 'roi' | 'zone') {
  returnToIncrementDialog.value = true
  if (kind === 'zone') beginZone()
  else void beginRoi()
  incrementDialog.value?.close()
}
function finishIncrementRegion() {
  drawing.value = false; drawingZone.value = false; zonePoints.value = []
  cancelDraw()
}

const editorFileInput = ref<HTMLInputElement>()
const editorFileName = ref('')
const editorId = ref('')
const editorName = ref('')
const editorCode = ref('')
const editorRecording = ref(true)
const editorTraining = ref(false)
const sourceEditorOpen = ref(false)
const savingSource = ref(false)
const violationRecords = ref<InstanceType<typeof ViolationRecords>>()
const passageDialog = ref<HTMLDialogElement>()
const showingPassages = ref(false)
const inspectionDialog = ref<HTMLDialogElement>()
const showingInspections = ref(false)
const inspectionHistory = ref<InstanceType<typeof InspectionHistory>>()

watch(() => [source.value?.id, source.value?.streamUrl, current.value?.status, baseUrl.value, mode.value], (_, __, onCleanup) => {
  const input = source.value
  const task = current.value
  // One preview for the selected camera only. The task owns the reader while
  // running, and a manual stop must cancel all retries for that camera.
  if (mode.value !== 'api' || !input?.streamUrl || !task || task.status !== 'idle') return
  preview = openCameraPreview(baseUrl.value, input.streamUrl, {
    onImage(url, width, height) {
      networkPreview.value = url
      networkPreviewError.value = ''
      task.frameWidth = width
      task.frameHeight = height
      mediaRatio.value = width / height
    },
    onRetry(attempt) {
      if (networkPreviewPaused.value) return
      networkPreview.value = ''
      networkPreviewError.value = '摄像头预览中断，正在进行第 ' + attempt + ' 次重连'
    },
    onFailure(message) { networkPreviewError.value = message },
  })
  onCleanup(() => {
    preview?.close()
    preview = undefined
    networkPreview.value = ''
    networkPreviewError.value = ''
    networkPreviewPaused.value = false
  })
})
const editorKind = ref<'file' | 'camera'>('file')
const editorContent = ref('')
const editorCameraMode = ref<'url' | 'list'>('url')
const editorStreamUrl = ref('')
const editorLoop = ref(false)
const editorAssets = computed(() => {
  if (editorKind.value === 'file') return files.value
  // 页面重载后，编辑已保存的本机摄像头设置不应要求重新检测设备。
  const input = inputs.value.find(s => s.id === editorId.value)
  if (input?.deviceId && input.contentId && !cameras.value.some(c => c.id === input.contentId)) {
    return [...cameras.value, { ...input, id: input.contentId }]
  }
  return cameras.value
})
function openSourceEditor(input?: Source, kind: 'file' | 'camera' = 'file') {
  editorCameraMode.value = input && !input.streamUrl ? 'list' : 'url'
  editorStreamUrl.value = input?.streamUrl || ''
  sourceEditorOpen.value = true
  editorFileName.value = input?.kind === 'file' ? input.file?.name || input.name : ''
  editorId.value = input?.id || ''
  editorCode.value = input?.recordingCode || ''
  editorRecording.value = input?.recordViolations !== false
  editorTraining.value = input?.collectTrainingData === true
  editorName.value = input?.name || `输入源 ${inputs.value.length + 1}`
  editorKind.value = input?.kind || kind
  editorContent.value = input?.contentId || (editorKind.value === 'camera' ? editorAssets.value[0]?.id || '' : '')
  editorLoop.value = !!input?.loop
  sourceDialog.value?.showModal()
}
function changeEditorKind() {
  editorContent.value = editorKind.value === 'camera' ? editorAssets.value[0]?.id || '' : ''
  editorFileName.value = ''; editorLoop.value = false
}
async function refreshEditorCameras() {
  await w.refresh()
  if (!editorAssets.value.some(asset => asset.id === editorContent.value)) editorContent.value = editorAssets.value[0]?.id || ''
}
async function detectEditorCameras() {
  await w.detectLocalCameras(false)
  if (!editorAssets.value.some(asset => asset.id === editorContent.value)) editorContent.value = editorAssets.value[0]?.id || ''
}
function chooseEditorVideo() {
  const input = editorFileInput.value
  if (!input) return
  // 必须在用户点击中同步唤起；控件留在弹窗内，避免被模态层设为不可交互。
  try {
    if (typeof input.showPicker === 'function') input.showPicker()
    else input.click()
  } catch {
    input.click()
  }
}
function importEditorFile(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files?.length) {
    const asset = w.addFiles(input.files, false)[0]
    if (asset) { editorContent.value = asset.id; editorFileName.value = asset.name }
  }
  input.value = ''
}
async function saveSource() {
  if (savingSource.value) return
  if (editorId.value && ['running', 'starting', 'stopping'].includes(tasks[editorId.value]?.status || '')) return w.notify('请先停止该输入源的分析')
  let content = editorAssets.value.find(s => s.id === editorContent.value)
  if (editorKind.value === 'camera' && editorCameraMode.value === 'url') {
    const url = editorStreamUrl.value.trim()
    try { const parsed = new URL(url); if (parsed.protocol !== 'rtsp:' || !parsed.hostname) throw Error() }
    catch { return w.notify('请粘贴完整的 RTSP URL 地址') }
    content = { id: editorId.value ? inputs.value.find(s => s.id === editorId.value)?.contentId || `network-${crypto.randomUUID()}` : `network-${crypto.randomUUID()}`, name: editorName.value, kind: 'camera', online: true, location: '网络摄像头', streamUrl: url } as Source
  }
  if (editorCode.value && !/^[A-Za-z0-9_-]{1,64}$/.test(editorCode.value)) return w.notify('源编号仅支持1～64位字母、数字、下划线或短横线')
  if (editorCode.value && inputs.value.some(s => s.id !== editorId.value && s.recordingCode === editorCode.value)) return w.notify('源编号已被其他输入源使用')
  if (!editorName.value.trim()) return w.notify('请输入输入源名称')
  if (!content) return w.notify('请为输入源选择视频文件或摄像头')
  if (editorId.value) w.configureInput(editorId.value, editorName.value, content, editorLoop.value)
  else { const input = w.addInput(editorName.value, content); input.loop = content.kind === 'file' && editorLoop.value }
  const configured = editorId.value ? inputs.value.find(s => s.id === editorId.value) : source.value
  if (configured) {
    if (editorCode.value) configured.recordingCode = editorCode.value
    configured.recordViolations = editorRecording.value
    configured.collectTrainingData = editorTraining.value
    // Keep the new source's ID so a failed save retries the same source.
    editorId.value = configured.id
    editorCode.value = configured.recordingCode || ''
  }
  savingSource.value = true
  try {
    if (await w.persistNow()) sourceDialog.value?.close()
  } finally { savingSource.value = false }
}
const video = ref<HTMLVideoElement>()
const frame = ref<HTMLElement>()
const playerContainer = ref<HTMLElement>()
const connectionDialog = ref<HTMLDialogElement>()
const connectionMode = ref<Mode>('mock')
const connectionUrl = ref('')
const showOverlay = computed({
  get: () => current.value?.display?.enabled !== false,
  set: value => { if(current.value?.display) current.value.display.enabled=value },
})
const drawing = ref(false)
const drawingZone = ref(false)
const zonePoints = ref<[number, number][]>([])
watch([drawing, drawingZone], async ([roi, zone]) => {
  if (roi || zone || !returnToIncrementDialog.value) return
  returnToIncrementDialog.value = false
  await nextTick()
  if (selectedId.value === incrementDialogSource) incrementDialog.value?.showModal()
})
function beginZone() {
  if (locked.value || !current.value) return
  drawing.value = false
  drawingZone.value = !drawingZone.value
  zonePoints.value = []
  video.value?.pause()
}
const isSpeed = computed(() => current.value?.draft.incrementId === 'increment_004_vehicle_speed')
function loadRoadTest() {
  if (!current.value || locked.value) return
  current.value.draft.vehicleSpeed = {
    ...current.value.draft.vehicleSpeed!,
    length: 42, width: 10, maxSpeed: 30,
    points: [[310/1920,859/1080],[1596/1920,595/1080],[430/1920,241/1080],[158/1920,274/1080]],
  }
}
function saveZone() {
  if (isSpeed.value && current.value?.draft.vehicleSpeed) {
    const issue = roadIssue(zonePoints.value)
    if (issue) return w.notify(issue)
    current.value.draft.vehicleSpeed.points = zonePoints.value
    zonePoints.value = []
    drawingZone.value = false
    return w.notify('测速区已标定，请保存配置')
  }
  if (!current.value || zonePoints.value.length < 3) return w.notify('至少选择三个顶点')
  const issue = dangerPolygonIssue(zonePoints.value)
  if (issue) return w.notify(issue)
  const config = current.value.draft.dangerArea!
  if (config.regions.length >= 20) return w.notify('最多支持20个危险区')
  config.regions.push({name: `危险区 ${config.regions.length + 1}`, points: zonePoints.value.map(p => [...p]) as [number,number][]})
  zonePoints.value = []; drawingZone.value = false
  w.notify('危险区已添加；保存配置后开始分析')
}
watch(locked, value => { if(value) { drawing.value=false; drawingZone.value=false; zonePoints.value=[] } })
const zonePreview = computed(() => {
  if (locked.value) return []
  const road = current.value?.draft.vehicleSpeed
  if (isSpeed.value && road?.points.length === 4) return [{name: '测速区 · 限速 ' + road.maxSpeed + ' km/h', points: road.points}]
  return current.value?.draft.incrementId === 'increment_003_danger_area' ? current.value.draft.dangerArea?.regions || [] : []
})
const zonePreviewDetections = computed<Detection[]>(()=>zonePreview.value.map((zone,i)=>{
  const xs=zone.points.map(p=>p[0]), ys=zone.points.map(p=>p[1])
  return {id:'preview-zone-'+i,type:'polygon',points:zone.points,bbox:[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)],label:zone.name,className:isSpeed.value?'speed_zone':'danger_zone',confidence:1,warning:false,color:'#eab308'}
}))
const drawStart = ref<[number, number]>()
const drawPointer = ref<number>()
const drawRect = ref<Box>()
const mediaTime = ref(0)
const draggingProgress = ref(false)
const dragPosition = ref(0)
const displayedTime = computed(() => draggingProgress.value ? dragPosition.value : mediaTime.value)
function previewVideoSeek(event: Event) {
  draggingProgress.value = true
  dragPosition.value = Number((event.target as HTMLInputElement).value)
}
function commitVideoSeek(event: Event) {
  const position = Number((event.target as HTMLInputElement).value)
  w.seekVideo(position)
  mediaTime.value = current.value?.resultMediaTime ?? position
  if (current.value?.status !== 'running' && video.value?.readyState) video.value.currentTime = mediaTime.value
  draggingProgress.value = false
}
const mediaDuration = ref(0)
const mediaRatio = ref(16 / 9)
const mediaError = ref('')
const playing = ref(false)
const muted = ref(true)
const localNow = ref(new Date())
const timeTimer = setInterval(() => { localNow.value = new Date() }, 1000)
onUnmounted(() => clearInterval(timeTimer))
const dateText = computed(() => localNow.value.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).replaceAll('/', '.'))
const timeText = computed(() => localNow.value.toLocaleTimeString('zh-CN', { hour12: false }))
const modelChanged = computed(() => current.value && JSON.stringify(current.value.draft) !== JSON.stringify(current.value.settings))
const isProcessed = computed(() => mode.value === 'api' && !!current.value?.frameImage)
const processingPending = computed(() => mode.value === 'api' && !!current.value && ['running', 'starting'].includes(current.value.status) && !current.value.frameImage && !current.value.playbackPaused)
const hasPlayableUrl = computed(() => !!previewStream.value || (!!source.value?.url && !/^rtsp:/i.test(source.value.url)))
const detections = computed(() => {
  if (!showOverlay.value || !current.value) return []
  if (mode.value === 'mock') return source.value?.kind === 'camera' ? current.value.detections : []
  if (isProcessed.value) return current.value.detections
  // 后端必须返回可对齐的媒体时间；无时间戳或已过期时不把检测框画在错误帧上。
  const t = current.value.resultMediaTime
  if (t === undefined || Math.abs(t - mediaTime.value) > .5) return []
  return current.value.detections
})
const displayedRoi = computed(() => drawRect.value || source.value?.roi)
const chartPoints = computed(() => {
  const history = current.value?.history || []
  const max = Math.max(2, ...history)
  return history.map((value, i) => `${10 + (i / 29) * 290},${67 - (value / max) * 50}`).join(' ')
})
const taskStatus = computed(() => current.value ? taskStatusLabel(current.value) : '未选择')
const recovery = computed(() => taskRecovery(current.value))
const reconnecting = computed(() => !!recovery.value)
const cameraPlaybackLabel = computed(() => {
  if (recovery.value === 'task') return taskStatus.value
  if (reconnecting.value || networkPreviewError.value) return '重连中'
  if (networkPreviewPaused.value || current.value?.playbackPaused) return '画面已暂停'
  if (current.value?.status === 'finished') return '已停止'
  if (current.value?.status === 'error') return '任务异常'
  if (processingPending.value) return '等待画面'
  return '实时画面'
})

function changeModel() {
  drawingZone.value = false; zonePoints.value = []
  drawing.value = false
}
watch(selectedId, async () => {
  draggingProgress.value = false
  drawing.value = false
  drawingZone.value = false; zonePoints.value = []
  drawRect.value = undefined
  drawStart.value = undefined
  mediaTime.value = 0
  mediaDuration.value = 0
  mediaRatio.value = 16 / 9
  playing.value = false
  mediaError.value = ''
  await nextTick()
  if (!source.value?.deviceId) video.value?.load()
})
watch([video, previewStream], async () => {
  if (!video.value || !source.value?.deviceId || !previewStream.value) return
  video.value.srcObject = previewStream.value
  try { await video.value.play() } catch { /* 用户可点击播放重试。 */ }
}, { flush: 'post' })
watch(() => [selectedId.value, current.value?.frameImage, current.value?.playbackPaused, current.value?.status, current.value?.videoDuration, current.value?.resultMediaTime, current.value?.seeking], () => {
  if (!current.value) return
  mediaTime.value = current.value.resultMediaTime ?? current.value.startPosition ?? 0
  mediaDuration.value = current.value.videoDuration || 0
  if (current.value.frameWidth && current.value.frameHeight) mediaRatio.value = current.value.frameWidth / current.value.frameHeight
  if (isProcessed.value || current.value.status === 'running') mediaError.value = ''
  if (isProcessed.value || ['running', 'finished', 'error'].includes(current.value.status)) playing.value = current.value.status === 'running' && !current.value.playbackPaused && !current.value.seeking
})
function metadata() {
  if (!video.value) return
  mediaDuration.value = Number.isFinite(video.value.duration) ? video.value.duration : current.value?.videoDuration || 0
  mediaRatio.value = video.value.videoWidth / video.value.videoHeight || 16 / 9
}
async function togglePlayback() {
  if (networkPreview.value && current.value?.status !== 'running') {
    networkPreviewPaused.value = !networkPreviewPaused.value
    preview?.setPaused(networkPreviewPaused.value)
    return
  }
  if (mode.value === 'api' && current.value?.status === 'running') { w.toggleProcessingPlayback(); return }
  if (!video.value) return
  if (!video.value.paused) video.value.pause()
  else {
    try { await video.value.play() }
    catch { w.notify('视频无法播放，请检查文件格式或流地址') }
  }
}
async function fullScreen() {
  try { await playerContainer.value?.requestFullscreen() }
  catch { w.notify('浏览器当前不允许进入全屏') }
}
async function beginRoi(input?: Source) {
  if (input && ['running','starting','stopping'].includes(tasks[input.id]?.status || '')) return w.notify('请先停止该输入源，再选择ROI')
  if (input && input.id !== source.value?.id) { w.select(input); await nextTick() }
  if (locked.value) return w.notify('请先停止当前输入源，再选择ROI')
  drawingZone.value = false; zonePoints.value = []
  drawing.value = !drawing.value
  drawStart.value = undefined; drawRect.value = undefined
  if (drawing.value) w.notify('在图像中按住并拖动选择ROI；清除ROI可恢复全帧')
}
function point(event: PointerEvent): [number, number] {
  const bounds = frame.value!.getBoundingClientRect()
  return [Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)), Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height))]
}
function cancelDraw() {
  const pointer = drawPointer.value
  drawPointer.value = undefined
  drawStart.value = undefined
  drawRect.value = undefined
  if (pointer !== undefined && frame.value?.hasPointerCapture(pointer)) frame.value.releasePointerCapture(pointer)
}
function drawDown(event: PointerEvent) {
  if (drawingZone.value && !locked.value && event.button === 0) {
    event.preventDefault(); event.stopPropagation()
    if (zonePoints.value.length < (isSpeed.value ? 4 : 100)) zonePoints.value.push(point(event))
    return
  }
  if (!drawing.value || locked.value || !event.isPrimary || event.button !== 0) return
  // 阻止浏览器拖拽图片、选择文字或触发触屏平移。
  event.preventDefault()
  event.stopPropagation()
  cancelDraw()
  drawPointer.value = event.pointerId
  drawStart.value = point(event)
  frame.value?.setPointerCapture(event.pointerId)
}
function drawMove(event: PointerEvent) {
  if (!drawStart.value || event.pointerId !== drawPointer.value) return
  event.preventDefault()
  event.stopPropagation()
  drawRect.value = normalizedRect(...drawStart.value, ...point(event))
}
function drawUp(event: PointerEvent) {
  if (!drawStart.value || !current.value || event.pointerId !== drawPointer.value) return
  event.preventDefault()
  event.stopPropagation()
  const rect = normalizedRect(...drawStart.value, ...point(event))
  if (rect[2] - rect[0] > .02 && rect[3] - rect[1] > .02) {
    w.setInputRoi(rect)
    drawing.value = false
  } else w.notify('区域过小，请重新拖动绘制')
  cancelDraw()
}
function boxStyle(box: Box) {
  return { left: box[0] * 100 + '%', top: box[1] * 100 + '%', width: (box[2] - box[0]) * 100 + '%', height: (box[3] - box[1]) * 100 + '%' }
}
function exportAlarms() {
  if (!current.value?.alarmRecords?.length) return
  if (mode.value === 'api' && current.value.taskId) {
    const anchor = document.createElement('a')
    anchor.href = api.alarmDownload(baseUrl.value, current.value.taskId)
    anchor.download = `AnTong-alarms-${current.value.taskId}.jsonl`
    anchor.click()
    return
  }
  const data = { task_id: current.value.taskId, source_name: source.value?.name, alarms: current.value.alarmRecords }
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url; a.download = `AnTong-alarms-${current.value.taskId}.json`; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function exportStats() {
  if (!source.value || !current.value) return
  const csv = statsCsv(source.value, activeModel.value?.name || '', current.value.stats, mode.value === 'mock' ? '模拟数据' : '后端结果', current.value.output?.statistics)
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `AnTong-${source.value.id}-统计.csv`
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  w.notify('当前输入源的统计已导出')
}
function openConnection() {
  connectionMode.value = mode.value
  connectionUrl.value = baseUrl.value
  connectionDialog.value?.showModal()
}
async function applyConnection() {
  if (runningCount.value) return w.notify('请先停止所有分析任务')
  await w.connect(connectionMode.value, connectionUrl.value)
  connectionDialog.value?.close()
}
async function runAllTasks() {
  if (drawing.value || drawingZone.value || returnToIncrementDialog.value) return w.notify('请先完成区域绘制并保存参数设置')
  await w.startAll()
}
async function runTask() {
  if (drawing.value || drawingZone.value || returnToIncrementDialog.value) return w.notify('请先完成区域绘制并保存参数设置')
  await w.start()
}
function onMediaError() {
  mediaError.value = source.value?.kind === 'file' ? '浏览器无法解码此视频。请尝试 H.264 编码的 MP4 或 WebM 文件。' : '视频暂时无法播放，请检查后端提供的浏览器播放地址。'
}
</script>

<template>
  <div class="application">
    <GlobalSettings ref="globalSettings" :base-url="baseUrl" :real="mode === 'api'" :running-count="runningCount" />
    <header class="app-header">
      <a class="brand" href="#" aria-label="安瞳工作台" @click.prevent>
        <span class="brand-icon"><ScanEye :size="27" :stroke-width="1.8" /></span>
        <span class="brand-name">安瞳<span class="brand-en">ANTONG</span></span>
        <span class="brand-divider"></span><span class="brand-sub">安全生产视频分析平台</span>
      </a>
      <div class="header-right">
        <span class="header-clock">{{ dateText }} <b>{{ timeText }}</b></span>
        <span class="header-divider"></span>
        <button type="button" class="connection-button history-button" aria-label="着装检测记录" :disabled="mode !== 'api'" @click="showingInspections = true; inspectionDialog?.showModal()"><Clock3 :size="15" /><span>着装检测记录</span></button>
        <button type="button" class="connection-button history-button" aria-label="车辆通行记录" title="车辆通行记录" :disabled="mode !== 'api'" @click="showingPassages = true; passageDialog?.showModal()"><CarFront :size="16" /><span>车辆通行记录</span></button>
        <button type="button" class="connection-button records-button" :disabled="mode !== 'api'" @click="violationRecords?.open()"><FolderOpen :size="15" />违规记录</button>
        <button class="connection-button" @click="openConnection"><span class="status-dot" :class="mode === 'mock' ? 'amber' : connectionError ? 'red' : 'green'"></span>{{ mode === 'mock' ? '演示模式' : connectionError ? '连接异常' : '后端已连接' }}<ChevronDown :size="14" /></button>
        <button type="button" class="icon-button global-settings-button" aria-label="全局设置" title="全局设置" @click="globalSettings?.open()"><Settings :size="21" /></button>
      </div>
    </header>

    <section class="page-heading">
      <div class="heading-title"><span class="page-icon"><Video :size="20" /></span><h1>视频分析工作台</h1><span class="heading-sub">让每一处风险，都被看见</span></div>
      <div class="workspace-info">
        <span><span class="status-dot" :class="runningCount ? 'green' : 'gray'"></span>{{ runningCount }} 个分析任务运行中</span>
        <div class="batch-controls" role="group" aria-label="全部输入源分析控制" :aria-busy="!!batchBusy">
          <button type="button" class="primary-button" :disabled="loading || !!batchBusy || !startableCount" title="使用每个输入源各自的增量和参数开始分析，跳过已运行的任务" @click="runAllTasks"><LoaderCircle v-if="batchBusy === 'start'" :size="14" class="spin" /><Play v-else :size="14" fill="currentColor" />{{ batchBusy === 'start' ? '正在批量启动' : '一键开始分析' }}</button>
          <button type="button" class="stop-button" :disabled="loading || !!batchBusy || !runningCount" title="结束所有输入源的分析，保留已有统计和违规记录" @click="w.stopAll()"><LoaderCircle v-if="batchBusy === 'stop'" :size="14" class="spin" /><CircleStop v-else :size="15" />{{ batchBusy === 'stop' ? '正在批量结束' : '一键结束分析' }}</button>
        </div>
      </div>
    </section>

    <main class="workspace">
      <!-- A 栏：后端摄像头清单与用户主动选择的本地视频。 -->
      <aside class="sources-panel panel">
        <div class="panel-heading"><h2>输入源</h2><button class="icon-button" aria-label="刷新摄像头" :disabled="loading" @click="w.refresh"><RefreshCw :size="15" :class="{ spin: loading }" /></button></div>
        <div class="source-search"><Search :size="15" /><input v-model="search" placeholder="搜索输入源" aria-label="搜索输入源" /></div>
        <div class="sources-scroll" role="region" aria-label="输入源列表" tabindex="0">
          <div class="group-label"><span>独立输入源 <span class="count-pill">{{ inputs.length }}</span></span><button class="text-button" @click="openSourceEditor()"><Plus :size="13" />添加输入源</button></div>
          <div v-if="mode === 'api' && (previewStream || cameraMessage)" class="local-camera-tools"><button v-if="previewStream" class="text-button" :disabled="!!locked" @click="w.closeCamera">关闭当前摄像头预览</button><p v-if="cameraMessage" role="status">{{ cameraMessage }}</p></div>
          <div v-if="connectionError" class="source-error"><p>{{ connectionError }}</p><button class="text-button" @click="w.refresh">重新连接</button></div>
          <div v-if="!visibleInputs.length" class="files-empty"><Video :size="25" /><span>{{ search ? '没有匹配的输入源' : '还没有输入源' }}</span><button class="text-button" @click="openSourceEditor()">添加并配置输入源</button></div>
          <div v-for="input in visibleInputs" :key="input.id" class="input-instance" :class="{ selected: selectedId === input.id }">
            <button class="input-select" @click="w.select(input)"><Cctv v-if="input.kind === 'camera'" :size="19" /><FileVideo v-else :size="19" /><span><b>{{ input.name }}</b><small>{{ input.kind === 'camera' ? '摄像头' : input.file?.name }}{{ input.loop ? ' · 循环' : '' }}</small><small>{{ taskStatusLabel(tasks[input.id]) }} · {{ input.incrementIds?.length || 0 }} 个增量<span v-if="tasks[input.id]?.cycleIndex && input.loop"> · 第 {{ tasks[input.id]?.cycleIndex }} 轮</span></small></span></button>
            <div class="input-actions"><button class="icon-button" :aria-label="'编辑 ' + input.name" :disabled="['running', 'starting', 'stopping'].includes(tasks[input.id]?.status || '')" @click="openSourceEditor(input)"><Settings2 :size="14" /></button><button class="icon-button" :aria-label="'删除 ' + input.name" :disabled="['running', 'starting', 'stopping'].includes(tasks[input.id]?.status || '')" @click="w.removeInput(input.id)"><X :size="14" /></button></div>
          </div>
        </div>
        <div class="source-bottom"><button type="button" class="folder-button" @click="openSourceEditor(undefined, 'file')"><FileVideo :size="18" />添加视频文件<Plus :size="16" /></button><button type="button" class="text-button single-file" @click="openSourceEditor(undefined, 'camera')"><Cctv :size="14" />添加摄像头</button><p>每个输入源选择一个视频文件或摄像头</p></div>
      </aside>

      <!-- B 栏：显示当前选中源；切换画面不停止其他输入源的任务。 -->
      <section class="center-panel" aria-label="视频与分析结果" tabindex="0">
        <div class="video-card panel">
          <div class="video-heading"><div><span class="live-dot" :class="{ active: current?.status === 'running' && !reconnecting, reconnecting }"></span><h2>{{ source?.name || '请选择输入源' }}</h2><span v-if="source" class="source-type">{{ source.kind === 'camera' ? '摄像头' : '本地视频' }}</span></div><button class="icon-button" aria-label="全屏播放" :disabled="!source" @click="fullScreen"><Expand :size="17" /></button></div>
          <div ref="playerContainer" class="player-container">
            <div class="video-mat">
              <div ref="frame" class="video-frame" :class="{ drawing: drawing || drawingZone }" :style="{ aspectRatio: mediaRatio, '--media-ratio': mediaRatio }" @pointerdown="drawDown" @pointermove="drawMove" @pointerup="drawUp" @pointercancel="cancelDraw" @lostpointercapture="cancelDraw" @dragstart.prevent>
                <div v-if="reconnecting" class="video-placeholder recovery-message" role="status">
                  <LoaderCircle class="spin" :size="35" />
                  <h3 v-if="recovery === 'results'">正在连接分析结果</h3>
                  <template v-else-if="recovery === 'camera'"><h3>摄像头连接中断</h3><p>第 {{ current?.reconnectAttempt }} 次自动重连，画面恢复后将继续分析</p></template>
                  <template v-else-if="current?.taskRetry">
                    <h3>{{ current.taskRetry.error || '分析任务异常' }}</h3>
                    <p>第 {{ current.taskRetry.attempt }} 次自动重试<span v-if="current.taskRetry.delaySeconds"> · 本次间隔 {{ current.taskRetry.delaySeconds }} 秒</span>
                      <template v-if="source?.kind === 'file' && current.playbackPaused"><br />视频已暂停，点击播放继续分析</template>
                    </p>
                  </template>
                </div>
                <img v-else-if="isProcessed" class="processed-frame" :draggable="false" :src="current?.frameImage" alt="真实模型已处理的视频帧" />
                <img v-else-if="networkPreview" class="processed-frame" :src="networkPreview" alt="网络摄像头实时预览" /><div v-else-if="networkPreviewError" class="video-placeholder" role="status"><h3>{{ networkPreviewError }}</h3></div>
                <div v-else-if="source?.streamUrl && current?.status === 'finished'" class="video-placeholder"><h3>分析已停止</h3></div>
                <div v-else-if="source?.streamUrl && current?.status === 'error'" class="video-placeholder"><h3>分析异常</h3></div>
                <div v-else-if="processingPending" class="video-placeholder"><LoaderCircle class="spin" :size="38" /><h3>{{ current?.seeking ? '正在定位推理位置' : '正在准备真实推理' }}</h3><p>处理完成后显示对应帧与标记</p></div>
                <div v-else-if="mode === 'api' && current?.status === 'running' && current.playbackPaused && !current.frameImage" class="video-placeholder"><Pause :size="38" /><template v-if="source?.kind === 'camera'"><h3>画面已暂停</h3><p>后台分析仍在运行，点击播放查看最新画面</p></template><template v-else><h3>分析已暂停</h3><p>已定位至 {{ displayedTime.toFixed(1) }} 秒，点击播放后从此处推理</p></template></div>
                <IndustrialScene v-else-if="source?.kind === 'camera' && mode === 'mock' && source.online" />
                <video :draggable="false" v-else-if="source && hasPlayableUrl" ref="video" :key="source.id" :src="source.deviceId ? undefined : source.url" :loop="!!source.loop" :muted="muted" playsinline preload="metadata" @loadedmetadata="metadata" @timeupdate="mediaTime = video?.currentTime || 0" @play="playing = true" @pause="playing = false" @error="onMediaError" @ended="playing = false"></video>
                <div v-else class="video-placeholder"><Unplug v-if="source && !source.online" :size="42" :stroke-width="1.2" /><Video v-else :size="42" :stroke-width="1.2" /><h3>{{ !source ? '等待视频输入' : !source.online ? '摄像头已离线' : '等待可播放的视频流' }}</h3><p>{{ !source ? '从左侧选择摄像头，或导入本地视频' : !source.online ? '请检查设备连接，或选择其他输入源' : source.streamUrl ? '正在连接网络摄像头，请稍候' : '请选择摄像头或填写 RTSP URL 地址' }}</p></div>
                <div v-if="mediaError && !isProcessed && !processingPending" class="media-error"><Info :size="22" /><span>{{ mediaError }}</span></div>
                <div v-if="showOverlay && current?.display?.frameInfo !== false && source?.kind === 'camera' && mode === 'mock' && source.online" class="scene-top"><span><span class="status-dot green"></span>模拟场景 / 非真实摄像头</span><time>{{ dateText }} {{ timeText }}</time></div>
                <div v-if="showOverlay && current?.display?.frameInfo !== false && source?.kind === 'camera' && mode === 'mock' && source.online" class="scene-location"><MapPin :size="13" />{{ source.location }}<span>{{ source.id }}</span></div>
                <div v-if="!reconnecting && displayedRoi && (drawing || (showOverlay && current?.display?.roi !== false))" class="roi-box" :style="boxStyle(displayedRoi)"><span>检测区域</span></div>
                <svg v-if="drawingZone" class="danger-polygon-overlay" viewBox="0 0 100 100" preserveAspectRatio="none">
                  <polygon v-for="(zone,i) in zonePreview" :key="i" :points="zone.points.map(p=>p.map(v=>v*100).join(',')).join(' ')" fill="#eab308" fill-opacity=".12" stroke="#eab308" stroke-width="2" vector-effect="non-scaling-stroke" />
                  <polyline :points="zonePoints.map(p=>p.map(v=>v*100).join(',')).join(' ')" fill="none" stroke="#dc2626" stroke-width="2" vector-effect="non-scaling-stroke" />
                  <circle v-for="(p,i) in zonePoints" :key="i" :cx="p[0]*100" :cy="p[1]*100" r=".5" fill="#dc2626" />
                </svg>
                <DetectionOverlay v-if="!reconnecting && !isProcessed && !drawingZone" :detections="zonePreviewDetections" :display="current?.display" />
                <DetectionOverlay v-if="!reconnecting" :detections="detections" :display="current?.display" />
                <div v-if="!reconnecting && isProcessed && showOverlay && current?.display?.frameInfo !== false" class="scene-top"><span><span class="status-dot green"></span>真实模型推理</span><time>{{ source?.loop ? '第 ' + (current?.cycleIndex || 1) + ' 轮 · ' : '' }}帧 {{ source?.kind === 'file' && current?.mediaFrameIndex !== undefined ? current.mediaFrameIndex + 1 : current?.stats.frames }}{{ source?.deviceId ? '' : ' / ' + current?.totalFrames }} · {{ clock(mediaTime) }}</time></div>
                <div v-if="drawing" class="draw-instruction">在画面上按住并拖动，绘制矩形检测区域</div>
              </div>
            </div>
            <div class="playback-bar"><button class="icon-button" :disabled="networkPreview ? false : current?.seeking || (mode === 'api' && current?.status === 'running' ? false : isProcessed ? true : !hasPlayableUrl || !!mediaError || processingPending)" :aria-label="(networkPreview ? !networkPreviewPaused : playing) ? '暂停视频' : '播放视频'" @click="togglePlayback"><Pause v-if="networkPreview ? !networkPreviewPaused : playing" :size="17" fill="currentColor" /><Play v-else :size="17" fill="currentColor" /></button><span class="playback-time">{{ hasPlayableUrl ? clock(displayedTime) : 'LIVE' }}</span><input v-if="source?.kind === 'file'" aria-label="视频进度" class="seek-bar" type="range" min="0" :max="mediaDuration || 1" step="0.1" :value="displayedTime" :disabled="!mediaDuration || current?.preparing || ['starting', 'stopping'].includes(current?.status || '')" @input="previewVideoSeek" @change="commitVideoSeek" @pointercancel="draggingProgress = false" /><span v-else class="live-track"><i></i></span><span class="duration">{{ source?.kind === 'file' ? clock(mediaDuration) : cameraPlaybackLabel }}</span><button class="icon-button" :disabled="!hasPlayableUrl || isProcessed" :aria-label="muted ? '开启声音' : '静音'" @click="muted = !muted"><VolumeX v-if="muted" :size="17" /><Volume2 v-else :size="17" /></button><button class="icon-button" aria-label="视频全屏" :disabled="!source" @click="fullScreen"><Maximize2 :size="16" /></button></div>
          </div>
          <div v-if="drawingZone" class="zone-edit-toolbar"><span>{{ isSpeed ? '依次点击近左 → 近右 → 远右 → 远左' : '逐点点击画面绘制多边形' }}（{{zonePoints.length}}点）</span><button @click="zonePoints.pop()">撤销顶点</button><button :disabled="zonePoints.length<(isSpeed ? 4 : 3)" @click="saveZone">{{ isSpeed ? '确认标定' : '闭合并添加' }}</button><button @click="drawingZone=false;zonePoints=[]">取消</button></div>
          <div v-if="returnToIncrementDialog" class="zone-edit-toolbar"><span>在视频画面中完成区域设置后返回参数弹窗</span><button type="button" @click="finishIncrementRegion">返回参数设置</button></div>
          <div class="analysis-toolbar"><span class="analysis-badge" :class="reconnecting ? 'reconnecting' : current?.status"><span class="status-dot" :class="reconnecting ? 'amber' : current?.status === 'running' ? 'green' : current?.status === 'error' ? 'red' : 'gray'"></span>{{ taskStatus }}</span><span class="active-model"><Layers3 :size="13" />{{ activeModel?.name || '未配置增量' }}</span><span class="toolbar-spacer"></span><button :class="['toolbar-button', { toggled: showOverlay }]" :aria-pressed="showOverlay" @click="showOverlay = !showOverlay"><Eye :size="14" />结果叠加</button><button class="toolbar-button" :class="{ toggled: drawing }" :disabled="!source || locked || !!mediaError" :aria-pressed="drawing" @click="beginRoi()"><SquareDashed :size="14" />{{ drawing ? '取消选择ROI' : '选择ROI' }}</button></div>
          <div v-if="current?.error" class="error-banner"><Info :size="15" /><span>{{ current.error }}</span></div>
        </div>

      </section>

      <!-- C 栏：设置与统计绑定当前输入源，运行期间固定配置。 -->
      <aside class="inspector-panel" aria-label="分析设置与统计" tabindex="0">
        <section class="settings-card panel"><div class="panel-heading"><h2><SlidersHorizontal :size="17" />分析设置</h2><span class="section-number">01</span></div><div class="settings-body">
          <div v-if="source" class="increment-service-list"><p>选择需要启用的增量</p><div v-for="increment in increments" :key="increment.id" class="increment-service-row"><label><input type="checkbox" :checked="source.incrementIds?.includes(increment.id)" :disabled="locked || !increment.available" @change="w.toggleIncrement(increment.id)" /><span>{{increment.name}}<small v-if="!increment.available">待接入</small></span></label><button type="button" class="increment-settings-button" :aria-label="increment.name + '参数设置'" :disabled="locked || !increment.available" @click="openIncrementSettings(increment.id)"><Settings2 :size="13" />参数设置</button></div></div><p v-else class="model-description">请先添加输入源，再选择增量。</p>
          <template v-if="current">
            <details v-if="current.display" class="settings-section overlay-settings">
              <summary><Eye :size="15" /><span>画面标记设置</span><ChevronDown :size="15" class="section-chevron" /></summary>
              <div class="settings-section-body">
              <AnnotationSettings v-model="current.display" :increment-ids="source?.incrementIds" scene-options />
              <p class="algorithm-note">设置即时作用于当前输入源的B栏、D栏和放大快照，并用于结果视频导出；不影响识别、统计及违规保存。</p>
              </div>
            </details>
          </template>
        </div><div class="run-controls"><button v-if="current?.status !== 'running'" class="primary-button" :disabled="!current || locked || !!batchBusy || !source?.online || !model?.available" @click="runTask"><LoaderCircle v-if="current?.status === 'starting' || current?.status === 'stopping'" class="spin" :size="16" /><Play v-else :size="16" fill="currentColor" />{{ current?.status === 'starting' ? '正在启动' : current?.status === 'stopping' ? '正在停止' : mode === 'mock' ? '开始演示分析' : '开始分析' }}</button><button v-else class="stop-button" :disabled="!!batchBusy" @click="w.stop()"><CircleStop :size="17" />停止分析</button><button type="button" class="export-video-button" :disabled="!current || source?.kind !== 'file' || mode !== 'api' || w.exportBusy(current) || !source.incrementIds?.length || !model?.available" @click="w.exportVideo(showOverlay)"><LoaderCircle v-if="w.exportBusy(current)" class="spin" :size="15" /><ArrowDownToLine v-else :size="15" />按照当前配置导出视频</button>
          <div v-if="current?.videoExport" class="video-export-status" role="status">
            <template v-if="w.exportBusy(current)"><span>{{ current.videoExport.status === 'preparing' ? '正在准备视频…' : current.videoExport.status === 'finalizing' ? '正在完成视频编码…' : '正在导出：' + current.videoExport.processed_frames + ' / ' + current.videoExport.total_frames + ' 帧' }}</span><progress :value="current.videoExport.progress" max="100"></progress></template>
            <template v-else-if="current.videoExport.status === 'completed'"><b>视频导出完成</b><span class="export-path">{{ current.videoExport.output_path }}</span></template>
            <span v-else class="export-error">{{ current.videoExport.error || '导出未完成' }}</span>
          </div>
          <p v-if="mode === 'api' && source?.incrementIds?.some(id=>['increment_001_ppe','increment_003_danger_area','increment_004_vehicle_speed'].includes(id)) && source.recordViolations !== false" class="recording-status">自动保存已开启 · 违规证据 {{ current?.violationRecords || 0 }} 条</p>
          <p v-if="current?.recordingError" class="export-error" role="alert">{{current.recordingError}}</p>
          <TrainingCaptureStatus v-if="mode === 'api' && source && current" :source="source" :task="current" />
          <p class="export-video-note">导出完整视频并保留原音轨。增量 1 沿用着装检测的采样设置。结果保存至 outputs，成功后替换同名文件。</p>
          <p><span class="status-dot" :class="reconnecting ? 'amber' : current?.status === 'running' ? 'green' : 'gray'"></span>{{ locked ? '运行期间配置已锁定，停止后可修改' : '设置仅应用于当前选中的输入源' }}</p></div></section>

        <!-- 只展示当前增量返回的计数，避免引入累计、趋势或运行指标。 -->
        <section v-if="showAnalysisStatistics" class="statistics-card panel">
          <div class="panel-heading"><h2><Activity :size="17" />分析统计</h2><span class="small-tag">{{ mode === 'mock' ? '模拟数据' : '检测计数' }}</span></div>
          <div v-if="mode === 'api' && current?.output?.increment_id === 'increment_002_fire_smoke'" class="fire-statistics">
            <h3>实时检测</h3><p class="count-caption">当前检测区域，包含疑似；短暂丢失最多保留 2 秒。</p>
            <div class="simple-counts"><div v-for="metric in current.output.statistics.filter(m => m.scope === 'current_frame' && m.display !== false)" :key="metric.key" class="count-row"><span>{{ metric.name }}</span><strong>{{ metric.value }}<small>{{ metric.unit }}</small></strong></div></div>
            <h3>累计告警</h3><p class="count-caption">本次任务内各类别首次确认次数，持续告警不重复计数。</p>
            <div class="simple-counts"><div v-for="metric in current.output.statistics.filter(m => ['fire_alarm_events', 'smoke_alarm_events'].includes(m.key))" :key="metric.key" class="count-row"><span>{{ metric.name }}</span><strong>{{ metric.value }}<small>{{ metric.unit }}</small></strong></div></div>
          </div>
          <p v-else-if="mode === 'api' && current?.output?.increment_id === 'increment_001_ppe'" class="snapshot-stat-caption">最近一次着装检测结果 · {{ source?.kind === 'file' ? '视频第 ' + ((current.output.sample_media_timestamp_ms || 0) / 1000).toFixed(2) + ' 秒' : current.output.sampled_at ? new Date(current.output.sampled_at).toLocaleTimeString('zh-CN', { hour12: false }) : '等待采样' }}</p>
          <div v-if="mode === 'api' && current?.output?.increment_id !== 'increment_002_fire_smoke' && current?.output?.statistics.length" class="simple-counts">
            <div v-for="metric in current.output.statistics.filter(m => m.display !== false)" :key="metric.key" class="count-row">
              <span>{{ metric.name }}</span><strong>{{ metric.value }}<small>{{ metric.unit }}</small></strong>
            </div>
          </div>
          <div v-else-if="mode === 'mock' && current?.stats.frames" class="simple-counts">
            <div class="count-row"><span>{{ activeModel?.metricLabel || '当前目标' }}</span><strong>{{ current.stats.current }}<small>{{ activeModel?.id === 'fire_detector' ? '处' : '人' }}</small></strong></div>
          </div>
          <div v-else-if="!current?.output?.statistics.length && !(mode === 'mock' && current?.stats.frames)" class="statistics-empty">开始分析后，显示当前增量的统计个数</div>
          <div v-if="mode === 'api' && ['increment_002_fire_smoke','increment_003_danger_area','increment_004_vehicle_speed'].includes(current?.draft.incrementId || '')" class="alarm-history">
            <div class="alarm-history-heading"><h3>确认告警记录（最近500条）</h3><button type="button" class="text-button" :disabled="!current.alarmRecords?.length" @click="exportAlarms">导出记录</button></div>
            <p class="count-caption">视频显示确认时所在秒数；摄像头显示北京时间。</p>
            <ol v-if="current.alarmRecords?.length"><li v-for="alarm in [...current.alarmRecords].filter(a=>a.increment_id===current.draft.incrementId).reverse()" :key="alarm.id"><div><b>{{ alarm.kind === 'overspeed' ? '车辆超速 · ' + alarm.section_speed_kmh + ' km/h' : alarm.kind === 'intrusion' ? '危险区入侵报警' : alarm.kind === 'fire' ? '明火报警' : '烟雾报警' }}</b><time>{{ alarmTime(alarm) }}</time></div><small>{{alarm.kind === 'overspeed' ? '限速 ' + alarm.speed_limit_kmh + ' · 超 ' + alarm.excess_kmh + ' km/h' : alarm.region_name || '区域 #' + alarm.event_id}} · 第 {{ alarm.cycle_index }} 轮 · 片段 {{ alarm.segment_index }}</small></li></ol>
            <p v-else class="alarm-history-empty">暂无已确认告警</p>
          </div>
        </section>
      </aside>
      <SnapshotPanel :source="source" :increments="increments" :snapshots="current?.snapshots" :outputs="current?.outputs" :status="current?.status" :display="current?.display" />
    </main>

    <div v-if="toast" class="toast" role="status"><Info :size="17" />{{ toast }}<button class="icon-button" aria-label="关闭提示" @click="toast = ''"><X :size="14" /></button></div>
    <dialog ref="incrementDialog" class="modal increment-settings-modal" @close="closeIncrementSettings"><template v-if="current"><div class="modal-heading"><h2>{{model?.name}} · 参数设置</h2><button type="button" class="icon-button" aria-label="关闭增量参数设置" @click="incrementDialog?.close()"><X :size="18" /></button></div><div class="model-meta"><span>{{model?.category}}</span><code>{{model?.version}}</code></div><p class="model-description">{{model?.description}}</p>
            <details class="settings-section model-parameters" open>
              <summary><SlidersHorizontal :size="15" /><span>模型参数设置</span><ChevronDown :size="15" class="section-chevron" /></summary>
              <div class="settings-section-body">
            <template v-if="isSpeed && current.draft.vehicleSpeed">
              <div class="parameter-row">
                <div><label for="road-length">路长（米）</label><input id="road-length" v-model.number="current.draft.vehicleSpeed.length" type="number" min="0.01" step="0.01" :disabled="locked" /></div>
                <div><label for="road-width">路宽（米）</label><input id="road-width" v-model.number="current.draft.vehicleSpeed.width" type="number" min="0.01" step="0.01" :disabled="locked" /></div>
              </div>
              <div class="parameter-row">
                <div><label for="road-limit">限速（km/h）</label><input id="road-limit" v-model.number="current.draft.vehicleSpeed.maxSpeed" type="number" min="0.01" max="500" step="0.01" :disabled="locked" /></div>
                <div><label>计时线间距</label><div class="static-parameter">{{ (current.draft.vehicleSpeed.length * 0.7).toFixed(2) }} 米</div></div>
              </div>
              <div class="danger-zone-setup">
                <button type="button" class="primary-button danger-zone-draw-button" :disabled="locked || !source" @click="drawIncrementRegion('zone')"><SquareDashed :size="20" />{{current.draft.vehicleSpeed.points.length ? '重新标定测速区' : '标定测速区'}}</button>
                <button type="button" class="text-button" :disabled="locked" @click="loadRoadTest">载入 Road_test 同机位标定（42 × 10 米，限速 30）</button>
                <p class="algorithm-note">按近左、近右、远右、远左点选路面四角。两条蓝线自动生成。完整通过后才按区间均速判定超速，绿框估速仅供参考。请确保输入源 ROI 覆盖整个测速区。</p>
                <div class="algorithm-grid">
                  <label class="algorithm-field">抓拍模式
                    <select v-model="current.draft.vehicleSpeed.captureMode" :disabled="locked">
                      <option value="all">全部车辆抓拍（入口、出口）</option>
                      <option value="overspeed">仅超速车辆抓拍（入口、出口）</option>
                      <option value="none">仅记录数据</option>
                    </select>
                  </label>
                  <label class="algorithm-field">图片质量（%）
                    <input type="number" min="1" max="100" step="1" v-model.number="current.draft.vehicleSpeed.imageQuality" :disabled="locked || current.draft.vehicleSpeed.captureMode === 'none'" />
                  </label>
                </div>
                <label class="loop-option"><input type="checkbox" v-model="current.draft.vehicleSpeed.autoCleanup" :disabled="locked" />自动清理本输入源的过期车辆照片</label>
                <template v-if="current.draft.vehicleSpeed.autoCleanup">
                  <label class="algorithm-field">照片保留天数<input type="number" min="1" max="3650" step="1" v-model.number="current.draft.vehicleSpeed.retentionDays" :disabled="locked" /></label>
                  <p class="algorithm-note">按保存时间清理，包括超速证据照片。通行和告警数据保留，照片删除后无法恢复。</p>
                </template>
                <p v-if="source?.recordViolations === false" class="algorithm-note">当前输入源已关闭自动保存，不保存车辆通行记录或照片。</p>
              </div>
            </template>
            <template v-if="current.draft.incrementId === 'increment_003_danger_area' && current.draft.dangerArea">
              <h4 class="danger-zone-step">1. ROI 检测范围</h4>
            <div class="region-status"><SquareDashed :size="14" /><span>{{ source?.roi ? 'ROI：仅选定区域参与推理' : 'ROI：默认全帧检测' }}</span><button type="button" class="text-button" :disabled="locked" @click="drawIncrementRegion('roi')">选择ROI</button><button v-if="source?.roi" type="button" class="icon-button" aria-label="清除ROI，恢复全帧" :disabled="locked" @click="w.setInputRoi(undefined)"><X :size="13" /></button></div>
              <div class="danger-zone-setup">
                <div class="danger-zone-setup-heading"><strong>2. 划分危险区</strong><span>{{current.draft.dangerArea.regions.length ? '已设置 ' + current.draft.dangerArea.regions.length + ' 个区域' : '尚未设置区域'}}</span></div>
                <button type="button" class="primary-button danger-zone-draw-button" :disabled="locked || !source" @click="drawIncrementRegion('zone')"><SquareDashed :size="21" />{{current.draft.dangerArea.regions.length ? '继续添加危险区域' : '点击划分危险区域'}}</button>
                <p>点击后在视频画面中逐点选择边界，至少选择3个点，再点击“闭合并添加”；完成后自动返回此处。</p>
              </div>
              <div v-for="(zone,i) in current.draft.dangerArea.regions" :key="i" class="zone-edit-toolbar"><input v-model="zone.name" maxlength="80" :disabled="locked" aria-label="危险区名称" /><button :disabled="locked" @click="current.draft.dangerArea.regions.splice(i,1)">删除</button></div>
              <h4 class="danger-zone-step">3. 检测阈值</h4>
            </template>
            <div class="field-top threshold-label"><label for="threshold">{{ mode === 'api' && current.draft.incrementId === 'increment_001_ppe' ? '安全帽 / 背心检测阈值' : current.draft.incrementId === 'increment_002_fire_smoke' ? '明火检测阈值' : '置信度阈值' }}</label><output for="threshold">{{ current.draft.threshold.toFixed(2) }}</output></div><input id="threshold" v-model.number="current.draft.threshold" class="threshold-slider" type="range" min="0.1" max="0.99" step="0.01" :disabled="locked" /><div class="range-labels"><span>更高召回</span><span>更高置信度</span></div>
            <div class="parameter-row"><div><label for="fps">{{ mode === 'api' ? '播放上限' : '分析频率' }} <span>帧/秒</span></label><input id="fps" v-model.number="current.draft.sampleFps" type="number" min="1" max="25" step="1" :disabled="locked" /></div><div v-if="mode === 'mock'"><label for="duration">持续确认 <span>秒</span></label><input id="duration" v-model.number="current.draft.duration" type="number" min="0" max="60" step="0.5" :disabled="locked" /></div><div v-else><label>处理方式</label><div class="static-parameter">{{ current.draft.incrementId === 'increment_002_fire_smoke' ? '采样检测 + 时间确认' : current.draft.incrementId === 'increment_003_danger_area' ? '逐帧跟踪 + 入区确认' : isSpeed ? '逐帧跟踪 + 区间测速' : '定期抽帧检测' }}</div></div></div>
            <label v-if="source?.kind === 'file'" class="loop-option"><input v-model="source.loop" type="checkbox" :disabled="locked" />视频循环分析<small>每轮重新分析，直到手动停止。</small></label>
            <div v-if="mode === 'api' && current.draft.incrementId === 'increment_001_ppe'" class="algorithm-settings">
              <label class="algorithm-field" for="person-confidence">人员检测阈值（默认 {{ inspectionDefaults.personConfidence.toFixed(2) }}）<input id="person-confidence" v-model.number="current.draft.personConfidence" type="number" min="0.01" max="0.99" step="0.01" :disabled="locked" /></label>
              <div class="algorithm-grid">
                <label class="algorithm-field" for="inspection-interval">检测周期（秒）<input id="inspection-interval" v-model.number="current.draft.inspectionInterval" type="number" min="3" max="3600" step="any" :disabled="locked" /></label>
                <label class="algorithm-field" for="inspection-window">采样窗口（秒）<input id="inspection-window" v-model.number="current.draft.inspectionWindow" type="number" min="1" max="15" step="any" :disabled="locked" /></label>
                <label class="algorithm-field" for="inspection-samples">每次采样（帧）<input id="inspection-samples" v-model.number="current.draft.inspectionSamples" type="number" min="8" max="60" step="1" :disabled="locked" /></label>
                <label class="algorithm-field" for="vest-review">背心复核<select id="vest-review" v-model="current.draft.vestReview" :disabled="locked">
                  <option value="auto">自动（ZA_3）</option><option value="base">关闭</option><option value="review">强制启用</option>
                </select></label>
              </div>
              <p class="count-caption">默认每 60 秒检测一次着装，在周期开始的 3 秒内等间隔抽取 15 帧。至少采到 8 帧，且最后一个采样时段有画面，才计入汇总。背心复核仅适用于 ZA_3 同机位。</p>
              <p v-if="inspectionIssue" class="review-error" role="alert">{{ inspectionIssue }}</p>
              <button class="text-button" :disabled="locked" @click="w.resetAlgorithmSettings">恢复算法默认值</button>
              <p class="algorithm-note">每轮根据最后一张采样图统计检测区域内的人数，结合多帧判断着装。确认未戴安全帽或未穿反光背心即计违规，每人只计一次。其余人员（含证据不足者）按合规统计。播放和导出时，仅在每轮检测完成的那一帧用红框标记违规人员、绿框标记合规人员。单图仅供预览。</p>
            </div>
            <div v-if="current.draft.incrementId === 'increment_003_danger_area' && current.draft.dangerArea" class="algorithm-settings">
              <h4>其他参数</h4>
              <label class="algorithm-field">人员模型<select v-model="current.draft.dangerArea.model" :disabled="locked"><option value="yolo11m">YOLO11m（默认）</option><option value="yolov8n">YOLOv8n（轻量）</option></select></label>
              <div class="algorithm-grid">
                <label class="algorithm-field">入侵确认（秒）<input v-model.number="current.draft.dangerArea.confirm" type="number" min="0" max="60" step="0.1" :disabled="locked" /></label>
                <label class="algorithm-field">离开恢复（秒）<input v-model.number="current.draft.dangerArea.recover" type="number" min="0" max="60" step="0.1" :disabled="locked" /></label>
                <label class="algorithm-field">漏检宽限（秒）<input v-model.number="current.draft.dangerArea.lost" type="number" min="0.05" max="60" step="0.1" :disabled="locked" /></label>
                <label class="algorithm-field">同区报警间隔（秒）<input v-model.number="current.draft.dangerArea.cooldown" type="number" min="0" max="3600" step="0.5" :disabled="locked" /></label>
              </div>
              <details v-if="current.draft.tracker"><summary>ByteTrack 跟踪参数</summary><div class="algorithm-grid"><label v-for="field in trackerFields" :key="field.key" class="algorithm-field">{{field.label}}<input v-model.number="current.draft.tracker[field.key]" type="number" :min="field.key==='track_buffer'?1:0" :max="field.max" :step="field.step" :disabled="locked" /></label></div><label><input v-model="current.draft.tracker.fuse_score" type="checkbox" :disabled="locked" />融合检测分数</label></details>
              <p class="count-caption">逐帧跟踪，以脚下点判断是否入区；危险区坐标基于全画面，检测仍受输入源ROI限制。持续入侵不逐帧重复记录。</p>
            </div>
            <div v-if="mode === 'api' && current.draft.incrementId === 'increment_002_fire_smoke' && current.draft.fireSmoke" class="algorithm-settings">
              <div class="algorithm-grid">
                <label class="algorithm-field" for="smoke-confidence">烟雾检测阈值<input id="smoke-confidence" v-model.number="current.draft.fireSmoke.smoke_confidence" type="number" min="0.1" max="0.99" step="0.01" :disabled="locked" /></label>
                <label class="algorithm-field" for="fire-fast-confidence">明火立即告警阈值<input id="fire-fast-confidence" v-model.number="current.draft.fireSmoke.fire_fast_confidence" type="number" min="0.1" max="1" step="0.01" :disabled="locked" /></label>
                <label class="algorithm-field" for="fire-interval">检测间隔（秒）<input id="fire-interval" v-model.number="current.draft.fireSmoke.interval" type="number" min="0.05" max="2" step="0.05" :disabled="locked" /></label>
                <label class="algorithm-field" for="fire-window">明火确认窗口（秒）<input id="fire-window" v-model.number="current.draft.fireSmoke.fire_window" type="number" min="0.2" max="60" step="0.1" :disabled="locked" /></label>
                <label class="algorithm-field" for="fire-ratio">明火命中比例<input id="fire-ratio" v-model.number="current.draft.fireSmoke.fire_ratio" type="number" min="0.1" max="1" step="0.05" :disabled="locked" /></label>
                <label class="algorithm-field" for="smoke-window">烟雾确认窗口（秒）<input id="smoke-window" v-model.number="current.draft.fireSmoke.smoke_window" type="number" min="0.2" max="60" step="0.1" :disabled="locked" /></label>
                <label class="algorithm-field" for="smoke-ratio">烟雾命中比例<input id="smoke-ratio" v-model.number="current.draft.fireSmoke.smoke_ratio" type="number" min="0.1" max="1" step="0.05" :disabled="locked" /></label>
                <label class="algorithm-field" for="fire-end">未检出结束超时（秒）<input id="fire-end" v-model.number="current.draft.fireSmoke.end_after" type="number" min="1" max="300" step="0.5" :disabled="locked" /></label>
              </div>
              <button class="text-button" :disabled="locked" @click="w.resetAlgorithmSettings">恢复算法默认值</button>
              <p class="algorithm-note">参数应用于当前输入源，启动下一次分析时生效。明火达到立即告警阈值时直接确认，其余按视频时间窗口确认。明火框红色；烟雾疑似灰色、确认后黄色。同一区域的明火、烟雾分别确认并累计，超时结束后再次发生重新计数。区域框最多保留 2 秒。</p>
            </div>
            <div v-if="current.draft.incrementId !== 'increment_003_danger_area'" class="region-status"><SquareDashed :size="14" /><span>{{ source?.roi ? 'ROI：仅选定区域参与推理' : 'ROI：默认全帧检测' }}</span><button type="button" class="text-button" :disabled="locked" @click="drawIncrementRegion('roi')">选择ROI</button><button v-if="source?.roi" type="button" class="icon-button" aria-label="清除ROI，恢复全帧" :disabled="locked" @click="w.setInputRoi(undefined)"><X :size="13" /></button></div>

              </div>
            </details>
<div class="modal-footer"><button type="button" class="secondary-button" @click="incrementDialog?.close()">关闭</button><button type="button" class="primary-button" :disabled="locked" @click="saveIncrementSettings"><Check :size="15" />保存设置</button></div></template></dialog>
    <dialog ref="inspectionDialog" class="modal inspection-history-modal" aria-labelledby="inspection-title" @close="showingInspections = false">
      <div class="modal-heading">
        <h2 id="inspection-title"><Clock3 :size="19" />增量 1 着装检测记录</h2>
        <button type="button" class="icon-button" aria-label="关闭着装检测记录" @click="inspectionDialog?.close()"><X :size="18" /></button>
      </div>
      <InspectionHistory v-if="showingInspections" ref="inspectionHistory" :base-url="baseUrl" @evidence="(record, filters) => violationRecords?.open(record, filters)" />
    </dialog>
    <dialog ref="passageDialog" class="modal inspection-history-modal" aria-labelledby="passage-title" @close="showingPassages = false">
      <div class="modal-heading">
        <h2 id="passage-title"><CarFront :size="20" />车辆通行记录</h2>
        <button type="button" class="icon-button" aria-label="关闭车辆通行记录" @click="passageDialog?.close()"><X :size="18" /></button>
      </div>
      <VehiclePassages v-if="showingPassages" :base-url="baseUrl" />
    </dialog>
    <ViolationRecords ref="violationRecords" :base-url="baseUrl" @reviewed="inspectionHistory?.refresh()" />
    <dialog ref="sourceDialog" class="modal source-config-modal" @close="sourceEditorOpen = false"><form @submit.prevent="saveSource"><div class="modal-heading"><h2>{{ editorId ? '编辑输入源' : '添加输入源' }}</h2><button type="button" class="icon-button" aria-label="关闭输入源设置" @click="sourceDialog?.close()"><X :size="18" /></button></div>
      <label class="modal-label" for="input-name">输入源名称</label><input id="input-name" v-model="editorName" maxlength="80" required />
      <label class="modal-label" for="source-code">源编号（保存目录）</label><input id="source-code" v-model="editorCode" maxlength="64" placeholder="留空自动生成，例如 source_001" /><label class="loop-option"><input v-model="editorRecording" type="checkbox" />自动保存增量1着装检测、增量3入侵和增量4车辆通行记录</label><p class="modal-hint">增量1每轮着装检测保存统计结果，确认违规时另存图片。增量4默认在每辆车完成区间测速后保存入口和出口各一张照片。关闭后不保存着装检测、车辆通行记录和违规证据。增量2暂不记录。OCR 读取完整画面顶部 20% 区域。</p>
      <template v-if="mode === 'api'">
        <label class="loop-option"><input id="collect-training-data" v-model="editorTraining" type="checkbox" aria-describedby="training-data-hint" />开启模型训练数据采集</label>
        <p id="training-data-hint" class="modal-hint">保存增量 1 每张实际推理帧的完整原图和预测文件。原图包含 ROI 以外的画面，无检测框。无人或未发现违规时也保存。目录可在全局设置中修改。</p>
      </template>
      <label class="modal-label" for="input-kind">输入类型</label><select id="input-kind" v-model="editorKind" @change="changeEditorKind"><option value="file">视频文件</option><option value="camera">摄像头</option></select>
      <template v-if="editorKind === 'camera'"><label class="modal-label">接入方式</label><select v-model="editorCameraMode"><option value="url">粘贴 RTSP URL 地址</option><option value="list">选择已配置或本机摄像头</option></select><template v-if="editorCameraMode === 'url'"><label class="modal-label" for="stream-url">RTSP URL 视频地址</label><input id="stream-url" v-model="editorStreamUrl" type="url" autocomplete="off" placeholder="rtsp://用户名:密码@录像机IP:554/Streaming/Channels/102" /><p class="modal-hint">填写包含设备IP、端口和通道路径的完整RTSP URL；需要认证时包含账号密码，特殊字符需URL编码。由后端通过TCP取流，保存后可预览并开始分析。</p></template><template v-else><label class="modal-label" for="input-content">选择摄像头</label><select id="input-content" v-model="editorContent"><option value="" disabled>请选择摄像头</option><option v-for="asset in editorAssets" :key="asset.id" :value="asset.id">{{asset.name}}</option></select><button type="button" class="text-button" :disabled="loading || mode !== 'api'" @click="refreshEditorCameras">刷新网络摄像头</button><button type="button" class="text-button" :disabled="detectingCamera || mode !== 'api'" @click="detectEditorCameras">{{detectingCamera ? '正在检测…' : '检测本机摄像头'}}</button><p v-if="cameraMessage" class="modal-hint" role="status">{{cameraMessage}}</p><p class="modal-hint">网络摄像头从后端配置加载；本机摄像头需单独检测。请先连接真实后端，再刷新网络摄像头。</p></template></template>
      <div v-if="editorKind === 'file'" class="editor-upload"><span>视频文件</span><div class="editor-file-picker"><button type="button" class="secondary-button" @click="chooseEditorVideo">选择文件</button><span class="editor-file-name" aria-live="polite">{{ editorFileName || '未选择文件' }}</span></div><input ref="editorFileInput" hidden tabindex="-1" type="file" accept="video/*,.mkv,.avi,.mov" aria-label="导入输入源视频" @change="importEditorFile" /></div>
      <label v-if="editorKind === 'file'" class="loop-option"><input v-model="editorLoop" type="checkbox" />循环分析此视频</label><p class="modal-hint">同一个文件或设备可以用于多个输入源；各输入源独立选择增量、参数和运行状态。</p>
      <p class="modal-hint" role="status">{{ w.persistenceStatus.value }}</p><div class="modal-footer"><button type="button" class="secondary-button" @click="sourceDialog?.close()">取消</button><button class="primary-button" type="submit" :disabled="savingSource">{{ savingSource ? '正在保存…' : editorId ? '保存输入源' : '添加输入源' }}</button></div></form></dialog>
    <dialog ref="connectionDialog" class="modal"><form @submit.prevent="applyConnection"><div class="modal-heading"><h2><Link2 :size="19" />服务连接</h2><button type="button" class="icon-button" aria-label="关闭连接设置" @click="connectionDialog?.close()"><X :size="18" /></button></div><p>演示模式不连接设备、不加载模型。真实模式只显示后端返回的数据。</p><label class="modal-label" for="connection-mode">数据模式</label><select id="connection-mode" v-model="connectionMode"><option value="mock">前端演示模式</option><option value="api">连接真实后端</option></select><label class="modal-label" for="backend-url">后端服务地址</label><input id="backend-url" v-model="connectionUrl" type="url" :disabled="connectionMode === 'mock'" placeholder="http://127.0.0.1:8000" /><p class="modal-hint">摄像头可在输入源设置中直接粘贴 RTSP URL 地址。</p><div class="modal-footer"><button type="button" class="secondary-button" @click="connectionDialog?.close()">取消</button><button type="submit" class="primary-button" :disabled="loading">{{ loading ? '正在连接…' : '应用连接' }}</button></div></form></dialog>
  </div>
</template>


