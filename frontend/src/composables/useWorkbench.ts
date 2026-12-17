import { readBackendConnection, connectionStorageKey } from '../backendConnection'
import { restoreServerTask, staleAnalysisFrame, updateTrainingCapture } from '../backgroundTasks'
import { runAnalysisBatch } from '../batchAnalysis'
import type { AnalysisActionResult } from '../batchAnalysis'
import { serializeInputs } from '../inputPersistence'
import { refreshSnapshots } from '../snapshots'
import { computed, nextTick, onUnmounted, reactive, ref, shallowRef, watch } from 'vue'
import type { Box, FramePacket, Increment, Mode, Settings, Source, TaskState } from '../types'
import { api, ApiError } from '../api'
import { defaultSpeakerSettings } from '../speakers'
import { LocalCapture, localDevices, cameraError } from '../localCamera'
import { demoIncrements, demoSources, tickDemo } from '../demo'
import { emptyStats, isVideo, validateSettings, normalizeSettings, inspectionDefaults, normalizeDisplaySettings, defaultDisplaySettings, primaryCount, appendAlarms } from '../lib'

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value))

export function useWorkbench() {
  let connection: ReturnType<typeof readBackendConnection> = null
  try { connection = readBackendConnection(localStorage) } catch { /* 浏览器存储不可用时沿用部署配置。 */ }
  const mode = ref<Mode>(connection?.mode || (import.meta.env.VITE_DATA_MODE === 'mock' ? 'mock' : 'api'))
  const baseUrl = ref(connection?.baseUrl || import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000')
  const cameras = ref<Source[]>([])  // 可用设备目录，不等同于输入源实例。
  const inputs = ref<Source[]>([])
  const previewEnabled = ref(true)
  const cameraMessage = ref('')
  const detectingCamera = ref(false)
  const previewStream = shallowRef<MediaStream | null>(null)
  const captures = new Map<string, LocalCapture>()
  const opening = new Map<string, Promise<LocalCapture>>()
  let disposed = false
  let selectionEpoch = 0

  async function captureFor(s: Source): Promise<LocalCapture> {
    const key = s.deviceId!
    const existing = captures.get(key)
    if (existing && existing.stream.getVideoTracks().some(t => t.readyState === 'live')) return existing
    existing?.close()
    if (!opening.has(key)) opening.set(key, LocalCapture.open(s.deviceId).then(capture => {
      if (disposed) { capture.close(); throw Error('页面已关闭') }
      captures.set(key, capture)
      capture.stream.getVideoTracks().forEach(track => track.addEventListener('ended', () => {
        cameraMessage.value = '摄像头连接已断开，请重新检测'
        for (const input of inputs.value.filter(i => i.deviceId === key)) {
          if (['running', 'starting'].includes(tasks[input.id]?.status || '')) sockets.get(input.id)?.close()
        }
        void syncDevices().catch(() => {})
      }))
      return capture
    }).finally(() => opening.delete(key)))
    return opening.get(key)!
  }

  async function syncDevices() {
    const list = await localDevices()
    cameras.value = [...cameras.value.filter(c => !c.deviceId), ...list]
    for (const input of inputs.value.filter(i => i.deviceId)) input.online = list.some(d => d.deviceId === input.deviceId)
    return list
  }

  async function detectLocalCameras(addDefaultInput = true) {
    if (detectingCamera.value) return
    detectingCamera.value = true
    cameraMessage.value = ''
    let probe: LocalCapture | undefined
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Error('请使用 localhost 或 HTTPS 访问页面以启用摄像头')
      // 一次授权后才能读到完整设备名称；已有采集时无需重复打开设备。
      if (!captures.size) probe = await LocalCapture.open()
      const list = await syncDevices()
      probe?.close(); probe = undefined
      if (disposed) return
      if (!list.length) throw Error('没有检测到本机摄像头，请检查设备连接')
      if (!addDefaultInput) { notify(`检测到 ${list.length} 个可用摄像头`); return }
      const device = list[0]!
      const existing = inputs.value.find(i => i.deviceId === device.deviceId)
      if (existing) select(existing)
      else addInput(device.name, device)
      notify(`检测到 ${list.length} 个本机摄像头`)
    } catch (error) { cameraMessage.value = cameraError(error) }
    finally { probe?.close(); detectingCamera.value = false }
  }

  function releaseUnused() {
    for (const [key, capture] of captures) {
      const needed = inputs.value.some(input => input.deviceId === key &&
        ((input.id === selectedId.value && previewEnabled.value) || ['running', 'starting', 'stopping'].includes(tasks[input.id]?.status || '')))
      if (!needed) { capture.close(); captures.delete(key) }
    }
  }

  function closeCamera() {
    if (source.value?.deviceId && locked.value) return notify('请先停止分析，再关闭摄像头')
    previewEnabled.value = false
    selectionEpoch++
    previewStream.value = null
    releaseUnused()
    cameraMessage.value = '当前预览已关闭，点击输入源可重新打开'
  }
  const files = ref<Source[]>([])
  const persistenceStatus = ref('正在加载输入源配置')
  let configurationLoaded = false
  let persistenceTimer: ReturnType<typeof setTimeout> | undefined
  let persistenceQueue: Promise<boolean> = Promise.resolve(true)
  let persistedPayload = ''
  function inputPayload() { return JSON.stringify(serializeInputs(inputs.value, tasks)) }
  function queuePersistence(payload: string): Promise<boolean> {
    if (mode.value !== 'api') return Promise.resolve(true)
    if (!configurationLoaded) {
      persistenceStatus.value = '输入源配置尚未加载成功，请先重新连接后端再保存'
      notify(persistenceStatus.value)
      return Promise.resolve(false)
    }
    const backend = baseUrl.value
    const epoch = generation
    persistenceStatus.value = '正在保存输入源配置'
    persistenceQueue = persistenceQueue.then(async () => {
      if (epoch !== generation) return false
      // Compare after preceding writes finish, so reverting an edit also saves.
      if (payload === persistedPayload) {
        persistenceStatus.value = '输入源配置已保存'
        return true
      }
      try {
        await api.saveInputConfiguration(backend, JSON.parse(payload))
        if (epoch !== generation) return false
        persistedPayload = payload
        persistenceStatus.value = '输入源配置已保存'
        return true
      } catch {
        if (epoch === generation) {
          persistenceStatus.value = '输入源配置保存失败，请检查后端连接与目录权限，点击保存重试'
          notify(persistenceStatus.value)
        }
        return false
      }
    })
    return persistenceQueue
  }
  function persistNow(): Promise<boolean> {
    clearTimeout(persistenceTimer)
    return queuePersistence(inputPayload())
  }


  const increments = ref<Increment[]>([])
  const selectedId = ref('')
  const tasks = reactive<Record<string, TaskState>>({})
  const loading = ref(false)
  const batchBusy = ref<'start' | 'stop' | null>(null)
  const pendingStarts = new Map<string, Promise<AnalysisActionResult>>()
  const startableCount = computed(() => inputs.value.filter(s => !['running', 'starting', 'stopping'].includes(tasks[s.id]?.status || '')).length)
  const connectionError = ref('')
  const toast = ref('')
  let toastTimer: ReturnType<typeof setTimeout>
  let generation = 0
  const sockets = new Map<string, WebSocket>()
  const pendingAcks = new Map<string, () => void>()
  const reconnectTimers = new Map<string, ReturnType<typeof setTimeout>>()
  let synchronizingTasks = false
  let lastTaskSync = 0

  function clearReconnect(id: string) {
    clearTimeout(reconnectTimers.get(id))
    reconnectTimers.delete(id)
  }

  function missingBackendTask(task: TaskState) {
    task.taskRetry = undefined
    task.status = 'error'
    task.error = '后端中已无此任务，可能服务已重启，请重新开始分析'
    task.streamConnected = false
    task.playbackPaused = false
  }

  function reconnectStream(id: string, task: TaskState) {
    if (disposed || reconnectTimers.has(id) || !task.background || task.status !== 'running') return
    const epoch = generation
    const taskId = task.taskId!
    reconnectTimers.set(id, setTimeout(async () => {
      reconnectTimers.delete(id)
      try {
        const snapshot = await api.result(baseUrl.value, taskId)
        if (disposed || epoch !== generation || task.taskId !== taskId || task.status !== 'running' || sockets.has(id)) return
        const input = inputs.value.find(s => s.id === id)
        if (!input) return
        restoreServerTask(task, input, snapshot)
        if (task.status === 'running') attachStream(id, task)
      } catch (error) {
        if (disposed || epoch !== generation || task.taskId !== taskId || task.status !== 'running' || sockets.has(id)) return
        if (error instanceof ApiError && error.status === 404) missingBackendTask(task)
        else { task.error = '结果连接中断，正在重连；后台任务状态待确认'; reconnectStream(id, task) }
      }
    }, 1500))
  }

  async function syncServerTasks() {
    if (synchronizingTasks || mode.value !== 'api' || !configurationLoaded || disposed) return
    synchronizingTasks = true
    const epoch = generation
    try {
      const { items } = await api.tasks(baseUrl.value)
      if (disposed || epoch !== generation) return
      const running = new Set(items.map(item => item.id))
      for (const snapshot of items) {
        const input = inputs.value.find(s => s.id === snapshot.input_id)
        if (!input) continue
        ensureTask(input)
        const task = tasks[input.id]!
        // A list requested before Stop must not revive an already stopped task.
        if (task.status === 'starting' || (task.taskId === snapshot.id && task.status === 'finished')) continue
        // 暂停播放后写入队列仍在处理，借已有的任务轮询更新数量与存储告警。
        if (task.taskId === snapshot.id) updateTrainingCapture(task, snapshot.training_capture)
        if (!snapshot.background) continue
        const socket = sockets.get(input.id)
        if (task.taskId !== snapshot.id || !socket || socket.readyState === WebSocket.CLOSED) {
          restoreServerTask(task, input, snapshot)
          attachStream(input.id, task)
        } else if (task.status === 'stopping') {
          restoreServerTask(task, input, snapshot)
        }
      }
      for (const input of inputs.value) {
        const task = tasks[input.id]
        if (!task?.background || !task.taskId || !['running', 'stopping'].includes(task.status) || running.has(task.taskId)) continue
        const requestedId = task.taskId
        try {
          const snapshot = await api.result(baseUrl.value, requestedId)
          if (disposed || epoch !== generation) return
          if (task.taskId !== snapshot.id || task.status === 'starting') continue
          restoreServerTask(task, input, snapshot)
          if (task.status !== 'running') { clearReconnect(input.id); sockets.get(input.id)?.close() }
        } catch (error) {
          if (task.taskId === requestedId && task.status !== 'starting' && error instanceof ApiError && error.status === 404) missingBackendTask(task)
        }
      }
    } finally { synchronizingTasks = false }
  }
  const source = computed(() => inputs.value.find(s => s.id === selectedId.value))
  const current = computed(() => tasks[selectedId.value])
  const runningCount = computed(() => Object.values(tasks).filter(t => ['running', 'starting', 'stopping'].includes(t.status)).length)
  const model = computed(() => increments.value.find(m => m.id === current.value?.draft.incrementId))
  const activeModel = computed(() => increments.value.find(m => m.id === current.value?.settings.incrementId))
  const locked = computed(() => current.value && ['running', 'starting', 'stopping'].includes(current.value.status))
  watch(inputPayload, payload => {
    if (!configurationLoaded || mode.value !== 'api') return
    persistenceStatus.value = '输入源配置有更改，正在保存'
    clearTimeout(persistenceTimer)
    persistenceTimer = setTimeout(() => queuePersistence(payload), 400)
  })


  function notify(message: string) {
    toast.value = message
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { toast.value = '' }, 4500)
  }

  function ensureTask(s: Source) {
    if (tasks[s.id]) return
    let settings: Settings = normalizeSettings({ incrementId: increments.value.find(m => m.available)?.id || increments.value[0]?.id || 'increment_001_ppe', threshold: mode.value === 'api' ? .25 : .65, sampleFps: mode.value === 'api' ? 25 : 5, duration: 0 })
    if (s.kind === 'camera') {
      try {
        const saved = JSON.parse(localStorage.getItem(`antong:${mode.value}:${s.id}`) || 'null')
        if (saved && !validateSettings(saved) && increments.value.some(m => m.id === saved.incrementId && m.available)) settings = normalizeSettings(saved)
      } catch { /* 无法读取持久化配置时使用默认值。 */ }
    }
    s.roi = s.roi || settings.roi
    settings.roi = s.roi
    tasks[s.id] = { algorithmDrafts: {}, outputs: {}, display: defaultDisplaySettings(), status: 'idle', settings: clone(settings), draft: clone(settings), elapsed: 0, stats: emptyStats(), detections: [], logs: [], history: [] }
  }

  function select(s: Source) {
    ensureTask(s)
    selectedId.value = s.id
    previewStream.value = null
    previewEnabled.value = true
    const epoch = ++selectionEpoch
    releaseUnused()
    if (s.kind === 'file' && mode.value === 'api') {
      const task = tasks[s.id]!
      const file = s.file
      task.preparing = true
      void api.prepare(baseUrl.value, s).then(info => {
        if (tasks[s.id] !== task || s.file !== file) return
        task.totalFrames = info.frames; task.videoDuration = info.duration_s
        if (!task.frameImage) { task.frameWidth = info.width; task.frameHeight = info.height }
      }).catch(error => { if (tasks[s.id] === task) task.error = error instanceof Error ? error.message : '视频信息读取失败' })
        .finally(() => { if (tasks[s.id] === task) task.preparing = false })
    }
    if (s.deviceId && mode.value === 'api') {
      if (!['running', 'starting', 'stopping'].includes(tasks[s.id]!.status)) {
        tasks[s.id]!.frameImage = undefined
        tasks[s.id]!.detections = []
        tasks[s.id]!.output = undefined
        tasks[s.id]!.outputs = {}
        tasks[s.id]!.stats = emptyStats()
      }
      cameraMessage.value = ''
      void captureFor(s).then(capture => {
        if (epoch === selectionEpoch) previewStream.value = capture.stream
        releaseUnused()
      }).catch(error => { if (epoch === selectionEpoch) cameraMessage.value = cameraError(error) })
    }
  }

  async function refresh() {
    if (loading.value) return
    loading.value = true
    connectionError.value = ''
    try {
      if (mode.value === 'mock') {
        cameras.value = clone(demoSources)
        if (!inputs.value.length) cameras.value.forEach(c => addInput(c.name, c))
        increments.value = clone(demoIncrements)
      } else {
        const [cameraList, modelList] = await Promise.all([api.sources(baseUrl.value), api.increments(baseUrl.value)])
        cameras.value = [...cameraList.map(c => ({ ...c, kind: 'camera' as const })), ...cameras.value.filter(c => c.deviceId)]
        increments.value = modelList
        if (!configurationLoaded) {
          const configuration = await api.inputConfiguration(baseUrl.value)
          for (const saved of configuration.inputs) {
            const { taskDraft, algorithmDrafts, display, ...content } = saved
            const input: Source = { ...content, collectTrainingData: content.collectTrainingData === true }
            if (input.kind === 'file') {
              input.online = !!input.uploadedVideo
              if (input.uploadedVideo) input.url = api.videoContent(baseUrl.value, input.uploadedVideo.id)
              // 编辑已上传视频的采集开关时仍能找到原视频，且配置操作不会删掉上传 ID。
              input.contentId ||= input.uploadedVideo?.id || input.id
              files.value.push({ id: input.contentId, kind: 'file', name: input.name, location: input.location,
                online: input.online, uploadedVideo: input.uploadedVideo, url: input.url })
            }
            inputs.value.push(input)
            ensureTask(input)
            const task = tasks[input.id]!
            task.draft = normalizeSettings(taskDraft); task.settings = clone(task.draft)
            task.algorithmDrafts = Object.fromEntries(Object.entries(algorithmDrafts || {}).map(([id, draft]) => [id, normalizeSettings(draft)]))
            task.display = normalizeDisplaySettings(display)
          }
          // Let the restore-triggered watch run before enabling writes.
          await nextTick()
          persistedPayload = inputPayload()
          configurationLoaded = true
          persistenceStatus.value = '输入源配置已加载'
        }
      }
      for (const s of inputs.value) {
        ensureTask(s)
        if (!tasks[s.id]!.draft.incrementId && increments.value.some(m => m.available)) { const id = increments.value.find(m => m.available)!.id; tasks[s.id]!.draft.incrementId = id; tasks[s.id]!.settings.incrementId = id; s.incrementIds = [id] }
      }
      if (mode.value === 'api') await syncServerTasks()
      if (!source.value) {
        const first = inputs.value[0]
        if (first) select(first)
        else selectedId.value = ''
      }
    } catch (error) {
      if (!configurationLoaded) persistenceStatus.value = '输入源配置加载失败，请重新连接后端'
      connectionError.value = error instanceof Error ? error.message : '无法连接后端'
      notify('连接失败，请检查服务地址和后端跨域配置')
    } finally { loading.value = false }
  }

  async function connect(nextMode: Mode, url: string) {
    if (batchBusy.value) return notify('请等待批量操作完成，再切换连接模式')
    if (runningCount.value) return notify('请先停止所有分析任务，再切换连接模式')
    if (nextMode === 'api') {
      try { const parsed = new URL(url); if (!['http:', 'https:'].includes(parsed.protocol)) throw Error() }
      catch { return notify('请输入有效的 HTTP 或 HTTPS 后端地址') }
    }
    await persistNow()
    configurationLoaded = false
    persistedPayload = ''
    generation++
    selectionEpoch++
    mode.value = nextMode
    baseUrl.value = url.trim()
    captures.forEach(c => c.close()); captures.clear(); previewStream.value = null
    cameras.value = []
    inputs.value = []
    increments.value = []
    for (const key of Object.keys(tasks)) delete tasks[key]
    selectedId.value = ''
    await refresh()
    // Keep the explicitly selected endpoint even while its service is offline.
    try { localStorage.setItem(connectionStorageKey, JSON.stringify({ mode: mode.value, baseUrl: baseUrl.value })) } catch { /* 无存储时当前页面仍可使用。 */ }
  }

  function addFiles(fileList: FileList | File[], createInputs = true): Source[] {
    const videos = Array.from(fileList).filter(isVideo)
    if (!videos.length) { notify('没有找到视频文件，请选择有效视频'); return [] }
    const assets: Source[] = []
    for (const file of videos) {
      let asset = files.value.find(s => s.file?.name === file.name && s.file?.size === file.size && s.file?.lastModified === file.lastModified)
      if (!asset) {
        asset = { id: `file-${crypto.randomUUID()}`, name: file.name, location: file.webkitRelativePath || '本地视频', kind: 'file', online: true, url: URL.createObjectURL(file), file, size: file.size }
        files.value.push(asset)
      }
      assets.push(asset)
      if (createInputs) addInput(asset.name, asset)
    }
    notify(createInputs ? `已添加 ${assets.length} 个输入源` : `已导入 ${assets.length} 个视频，可用于不同输入源`)
    return assets
  }

  function addInput(name: string, content: Source) {
    let sequence = Date.now()
    try { sequence = Number(localStorage.getItem('antong:source-sequence') || 0) + 1; localStorage.setItem('antong:source-sequence', String(sequence)) } catch { /* 存储不可用时用时间编号避免重复。 */ }
    while (inputs.value.some(input => input.recordingCode === `source_${String(sequence).padStart(3,'0')}`)) sequence++
    const input: Source = { ...content, speaker: defaultSpeakerSettings(), recordingCode: `source_${String(sequence).padStart(3,'0')}`, recordViolations: true, collectTrainingData: false, id: `input-${crypto.randomUUID()}`, contentId: content.id,
      name: name.trim() || `输入源 ${inputs.value.length + 1}`, loop: false,
      incrementIds: [increments.value.find(m => m.available)?.id || ''].filter(Boolean) }
    inputs.value.push(input)
    ensureTask(input)
    select(input)
    return input
  }

  function configureInput(id: string, name: string, content: Source, loop: boolean) {
    const input = inputs.value.find(s => s.id === id)
    const task = tasks[id]
    if (!input || !task || ['running', 'starting', 'stopping'].includes(task.status)) return notify('请先停止该输入源的分析')
    const contentChanged = input.contentId !== content.id
    if (contentChanged) {
      // 换内容后旧危险区不可直接套用到另一机位或录像。
      for(const config of [task.draft, task.settings, ...Object.values(task.algorithmDrafts || {})]) {
        if(config.dangerArea) config.dangerArea.regions=[]
        if(config.vehicleSpeed) config.vehicleSpeed.points=[]
      }
    }
    const incrementIds = input.incrementIds
    delete input.file; delete input.url; delete input.size; delete input.deviceId; delete input.streamUrl
    if (contentChanged || content.kind !== 'file') delete input.uploadedVideo
    Object.assign(input, content, { id, contentId: content.id, name: name.trim() || input.name, loop: content.kind === 'file' && loop, incrementIds })
    task.trainingCapture = undefined
    task.snapshots = {}
    task.frameImage = undefined; task.output = undefined; task.outputs = {}; task.detections = []; task.stats = emptyStats(); task.status = 'idle'; task.error = undefined; task.completionReason = undefined; task.cycleIndex = undefined; task.cycleFrames = undefined; task.startPosition = 0; task.resultMediaTime = undefined; task.hasSeek = false; task.mediaFrameIndex = undefined
    select(input)
  }

  function removeInput(id: string) {
    if (['running', 'starting', 'stopping'].includes(tasks[id]?.status || '')) return notify('请先停止该输入源的分析')
    inputs.value = inputs.value.filter(s => s.id !== id)
    delete tasks[id]
    if (selectedId.value === id) {
      const next = inputs.value[0]
      if (next) select(next)
      else { selectedId.value = ''; previewStream.value = null }
    }
    releaseUnused()
  }

  function selectIncrement(id: string) {
    const task = current.value
    if (!task) return
    task.algorithmDrafts ||= {}
    task.algorithmDrafts[task.draft.incrementId] = clone(task.draft)
    task.draft = clone(task.algorithmDrafts[id] || normalizeSettings({ incrementId: id, threshold: id === 'increment_004_vehicle_speed' ? .1 : id === 'increment_003_danger_area' ? .2 : .25, sampleFps: 25, duration: 0 }))
    task.draft.roi = source.value?.roi
    if (task.outputs?.[id]) {
      task.output = task.outputs[id]
      task.stats.current = primaryCount(task.output!.statistics, id)
    }
  }

  function toggleIncrement(id: string) {
    if (!source.value || locked.value) return
    const ids = source.value.incrementIds ||= [current.value!.draft.incrementId]
    if (ids.includes(id)) source.value.incrementIds = ids.filter(key => key !== id)
    else { ids.push(id); selectIncrement(id) }
    if (source.value.incrementIds.length && !source.value.incrementIds.includes(current.value!.draft.incrementId)) selectIncrement(source.value.incrementIds[0]!)
  }

  function setInputRoi(roi?: Box) {
    const input = source.value; const task = current.value
    if (!input || !task || locked.value) return
    input.roi = roi ? [...roi] as Box : undefined
    task.draft.roi = input.roi; task.settings.roi = input.roi
    for (const config of Object.values(task.algorithmDrafts || {})) config.roi = input.roi
    task.snapshots = {}
    task.output = undefined; task.outputs = {}; task.detections = []; task.stats = emptyStats()
    notify(roi ? 'ROI已设置，当前输入源的全部增量只在此区域推理' : '已恢复全帧检测')
  }

  function resetAlgorithmSettings() {
    if (!current.value || locked.value) return
    current.value.draft = normalizeSettings({ ...current.value.draft, threshold: current.value.draft.incrementId === 'increment_002_fire_smoke' ? .25 : current.value.draft.threshold, ...inspectionDefaults, tracker: undefined, confirmation: undefined, fireSmoke: undefined })
  }

  function saveSettings() {
    const task = current.value
    if (!task || locked.value) return
    const error = validateSettings(task.draft, model.value?.requiresRegion)
    if (error) return notify(error)
    task.draft.roi = source.value?.roi
    task.snapshots = {}
    task.settings = clone(task.draft)
    // 旧任务的统计不能被重新标记成新模型的统计。
    task.stats = emptyStats()
    task.elapsed = 0
    task.logs = []
    task.history = []
    task.detections = []
    task.frameImage = undefined
    task.output = undefined
    task.outputs = {}
    task.cycleIndex = undefined
    task.cycleFrames = undefined
    task.status = 'idle'
    if (source.value?.kind === 'camera') {
      try { localStorage.setItem(`antong:${mode.value}:${source.value.id}`, JSON.stringify(task.settings)) }
      catch { notify('配置已应用，本地保存不可用'); return }
    }
    notify('配置已应用于当前输入源')
  }

  function exportBusy(task: TaskState | undefined) {
    return !!task?.videoExport && ['preparing', 'queued', 'running', 'finalizing'].includes(task.videoExport.status)
  }

  async function exportVideo(overlay = true) {
    const selected = source.value
    const task = current.value
    if (!selected || !task || exportBusy(task)) return
    if (mode.value !== 'api' || selected.kind !== 'file' || (!selected.file && !selected.uploadedVideo)) return notify('请选择本地视频并连接真实后端后导出')
    if (!selected.incrementIds?.length) return notify('请至少选择一个增量')
    // 点击时冻结所有已选增量和显示参数，后续编辑不影响正在导出的文件。
    const sourceSnapshot = { ...selected }
    const drafts = { ...task.algorithmDrafts, [task.draft.incrementId]: task.draft }
    const algorithms = clone(selected.incrementIds.map(id => ({ ...(drafts[id] || normalizeSettings({ incrementId: id, threshold: id === 'increment_004_vehicle_speed' ? .1 : id === 'increment_003_danger_area' ? .2 : .25, sampleFps: 25, duration: 0 })), roi: selected.roi })))
    for (const config of algorithms) {
      const issue = validateSettings(config, increments.value.find(m => m.id === config.incrementId)?.requiresRegion)
      if (issue) return notify(issue)
    }
    const settings = clone(task.draft)
    const display = clone(task.display || defaultDisplaySettings())
    task.videoExport = { id: '', status: 'preparing', processed_frames: 0, total_frames: task.totalFrames || 0, progress: 0, output_path: '', file_name: selected.file?.name || selected.name }
    try {
      task.videoExport = await api.exportVideo(baseUrl.value, sourceSnapshot, settings, algorithms, display, overlay)
      notify('视频导出已开始，将保存到项目 outputs 文件夹')
    } catch (error) {
      task.videoExport.status = 'error'
      task.videoExport.error = error instanceof Error ? error.message : '导出失败'
    }
  }

  function start(id = selectedId.value, quiet = false): Promise<AnalysisActionResult> {
    if ((!quiet && batchBusy.value) || pendingStarts.has(id)) return Promise.resolve({ status: 'skipped' })
    const operation = startInput(id, quiet)
    pendingStarts.set(id, operation)
    void operation.finally(() => { if (pendingStarts.get(id) === operation) pendingStarts.delete(id) })
    return operation
  }

  async function startInput(id: string, quiet: boolean): Promise<AnalysisActionResult> {
    const s = inputs.value.find(input => input.id === id)
    const task = tasks[id]
    if (!s || !task || ['running', 'starting', 'stopping'].includes(task.status)) return { status: 'skipped' }
    const fail = (message: string): AnalysisActionResult => {
      task.error = message
      if (!quiet) notify(message)
      return { status: 'failed', message }
    }
    if (!s.online) return fail('输入源离线，无法启动分析')
    if (!s.incrementIds?.length) return fail('请至少选择一个增量')
    task.algorithmDrafts ||= {}
    task.algorithmDrafts[task.draft.incrementId] = clone(task.draft)
    const algorithms = s.incrementIds.map(incrementId => ({
      ...(task.algorithmDrafts?.[incrementId] || normalizeSettings({ ...task.draft, incrementId })), roi: s.roi,
    }))
    for (const config of algorithms) {
      const increment = increments.value.find(item => item.id === config.incrementId)
      if (!increment?.available) return fail('已启用的增量不可用，请检查模型配置')
      const issue = validateSettings(config, increment.requiresRegion)
      if (issue) return fail(issue)
    }
    task.draft.roi = s.roi
    task.snapshots = {}
    task.settings = clone(algorithms.find(config => config.incrementId === task.draft.incrementId) || algorithms[0]!)
    task.stats = emptyStats()
    task.elapsed = 0
    task.history = []
    task.logs = []
    task.detections = []
    task.error = undefined
    task.frameImage = undefined
    task.output = undefined
    task.outputs = {}
    task.cycleIndex = undefined
    task.cycleFrames = undefined
    task.violationRecords = 0; task.recordingError = null
    task.trainingCapture = undefined
    task.speakerStatus = null
    task.alarmRecords = []
    task.playbackPaused = false
    task.seekSerial = 0
    task.seeking = false
    task.awaitingResume = false
    task.hasSeek = false
    task.segmentIndex = 1
    task.segmentFrames = 0
    task.segmentStart = task.startPosition || 0
    task.completionReason = undefined
    task.resultMediaTime = undefined
    task.reconnectAttempt = 0
    task.taskRetry = undefined
    task.status = 'starting'
    try {
      if (mode.value === 'api') {
        if (!(await persistNow())) throw Error('输入源尚未保存，任务未启动，请检查后端连接后重试')
        if (s.deviceId) await captureFor(s)
        task.background = !s.deviceId
        task.streamConnected = false
        const submitted = await api.start(baseUrl.value, s, task.settings, algorithms, task.startPosition || 0)
        task.background = submitted.background ?? !s.deviceId
        if (submitted.task) restoreServerTask(task, s, submitted.task, true)
        else { task.taskId = submitted.id; task.trainingCapture = undefined }
        if (submitted.task?.status === 'error') throw new Error(submitted.task.error || '任务启动失败')
        attachStream(s.id, task)
      }
      if (task.status === 'starting') task.status = 'running'
      if (!quiet) notify(mode.value === 'mock' ? '演示任务已启动：统计为模拟数据，不分析视频内容' : '分析任务已提交')
      return { status: 'done' }
    } catch (error) {
      task.status = 'error'
      task.error = error instanceof Error ? error.message : '任务启动失败'
      return { status: 'failed', message: task.error }
    }
  }

  function attachStream(sourceId: string, task: TaskState) {
    if (disposed || !task.taskId) return
    const existing = sockets.get(sourceId)
    if (existing && (existing.readyState === WebSocket.CONNECTING || existing.readyState === WebSocket.OPEN)) return
    clearReconnect(sourceId)
    const socket = new WebSocket(api.streamUrl(baseUrl.value, task.taskId!))
    sockets.set(sourceId, socket)
    const source = inputs.value.find(s => s.id === sourceId)
    const local = source?.deviceId ? source : undefined
    const networkCamera = source?.kind === 'camera' && task.background
    const started = performance.now()
    let nextFrame = 0
    let sending = false
    const sendCameraFrame = async () => {
      if (!local || sending || sockets.get(sourceId) !== socket || task.status !== 'running' || socket.readyState !== WebSocket.OPEN) return
      sending = true
      try {
        // 保持连续画面；增量1的推理间隔在后端独立控制。
        const delay = nextFrame === 0 ? 0 : 1000 / task.settings.sampleFps
        await new Promise(resolve => setTimeout(resolve, delay))
        if (sockets.get(sourceId) !== socket || task.status !== 'running' || socket.readyState !== WebSocket.OPEN) return
        if (task.playbackPaused) { pendingAcks.set(sourceId, () => { void sendCameraFrame() }); return }
        const capture = await captureFor(local)
        socket.send(JSON.stringify({ type: 'camera_frame', frame_id: nextFrame++, timestamp_ms: performance.now() - started, image_base64: capture.frame() }))
      } catch (error) {
        task.status = 'error'; task.error = cameraError(error); socket.close()
      } finally { sending = false }
    }
    socket.onopen = () => {
      if (sockets.get(sourceId) !== socket) return
      task.streamConnected = true
      task.error = undefined
      if (local) void sendCameraFrame()
    }
    socket.onmessage = async event => {
      if (sockets.get(sourceId) !== socket) return
      try {
        const packet = JSON.parse(event.data)
        if (packet.type === 'task') {
          const input = inputs.value.find(s => s.id === sourceId)
          // Retry notifications never start another task or request a second
          // local-camera frame. The server is still processing the original.
          if (input && packet.task?.id === task.taskId && task.status === 'running'
              && (packet.task.seek_seq ?? 0) >= (task.seekSerial ?? 0)) {
            restoreServerTask(task, input, packet.task)
          }
          return
        }
        if (packet.type === 'viewer_error') {
          task.error = packet.error || '结果连接异常，正在重连'
          socket.close()
          return
        }
        if (packet.type === 'seeked') {
          if (packet.task_id !== task.taskId || packet.seek_seq < (task.seekSerial || 0)) return
          task.seekSerial = packet.seek_seq
          if (packet.alarm_records) task.alarmRecords = packet.alarm_records
          task.seeking = false
          task.awaitingResume = !!packet.paused
          task.segmentIndex = packet.segment_index
          task.segmentFrames = 0
          task.segmentStart = packet.media_timestamp_ms / 1000
          task.mediaFrameIndex = packet.media_frame_index
          task.resultMediaTime = packet.media_timestamp_ms / 1000
          task.videoDuration = packet.duration_s
          return
        }
        if (packet.type !== 'frame') {
          if (packet.id && packet.id !== task.taskId) return
          const input = inputs.value.find(s => s.id === sourceId)
          if (packet.background && input && packet.settings) restoreServerTask(task, input, packet)
          updateTrainingCapture(task, packet.training_capture)
          if (packet.alarm_records) task.alarmRecords = packet.alarm_records
          if (packet.outputs) task.outputs = Object.fromEntries(packet.outputs.map((o: import('../types').IncrementOutput) => [o.increment_id, o]))
          task.status = packet.type === 'error' ? 'error' : 'finished'
          task.taskRetry = undefined
          task.error = packet.error || undefined
          task.completionReason = packet.reason
          if (packet.last_output) task.output = task.outputs?.[task.draft.incrementId] || packet.last_output
          task.playbackPaused = false
          task.seeking = false
          task.awaitingResume = false
          pendingAcks.delete(sourceId)
          releaseUnused()
          if (packet.reason === 'eof' && task.outputs?.increment_001_ppe) {
            const status = task.outputs.increment_001_ppe.inspection?.status
            notify(status === 'incomplete' || status === 'collecting' ? '播放结束，最后一轮着装检测未完成' : '视频已播放完成')
          }
          else if (packet.reason === 'eof') notify(task.hasSeek || task.startPosition ? '已分析至视频末尾，跳过的部分未计入分析' : '视频已完整分析，全部帧处理完成')
          return
        }
        const data = packet as FramePacket
        if (data.task_id !== task.taskId || (data.seek_seq || 0) < (task.seekSerial || 0)) return
        task.seekSerial = data.seek_seq || 0
        if (data.output.frame_id !== data.frame_id) throw Error('推理帧编号不匹配')
        const imageUrl = `data:${data.image_mime};base64,${data.image_base64}`
        // 先解码，再原子更新画面、标记和统计；最后才确认下一帧。
        const image = new Image()
        await new Promise<void>((resolve, reject) => {
          image.onload = () => resolve()
          image.onerror = () => reject(Error('处理帧解码失败'))
          image.src = imageUrl
        })
        if (sockets.get(sourceId) !== socket || data.task_id !== task.taskId || (data.seek_seq || 0) !== (task.seekSerial || 0)) return
        const finishFrame = () => {
          const acknowledge = () => {
            if (sockets.get(sourceId) !== socket || (data.seek_seq || 0) !== (task.seekSerial || 0) || task.seeking) return
            if (local) void sendCameraFrame()
            else if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'ack', frame_id: data.frame_id, seek_seq: data.seek_seq || 0 }))
          }
          if (task.playbackPaused) pendingAcks.set(sourceId, acknowledge)
          else acknowledge()
        }
        // Background viewers must ACK discarded frames to unblock the producer.
        // A local camera sends its next image only after a valid result.
        if (staleAnalysisFrame(task, data.segment_index)) {
          if (!local) finishFrame()
          return
        }
        task.snapshots = refreshSnapshots(task.snapshots, data, imageUrl)
        task.violationRecords = data.violation_records || 0
        task.recordingError = data.recording_error || null
        updateTrainingCapture(task, data.training_capture)
        task.speakerStatus = data.speaker_status || null
        task.frameImage = imageUrl
        task.seeking = false
        task.awaitingResume = false
        task.segmentIndex = data.segment_index || 1
        task.segmentFrames = data.segment_frames || data.processed_frames
        task.segmentStart = (data.segment_start_ms || 0) / 1000
        task.mediaFrameIndex = data.media_frame_index
        task.frameWidth = data.width
        task.frameHeight = data.height
        task.totalFrames = data.total_frames
        task.videoDuration = data.duration_s
        task.cycleIndex = data.cycle_index || 1
        task.cycleFrames = data.cycle_frames || data.processed_frames
        task.resultMediaTime = (data.media_timestamp_ms ?? data.timestamp_ms) / 1000
        task.elapsed = data.timestamp_ms / 1000
        const outputs = data.outputs || [data.output]
        task.alarmRecords = appendAlarms(task.alarmRecords, outputs.flatMap(o => o.alarms || []))
        task.outputs = Object.fromEntries(outputs.map(o => [o.increment_id, o]))
        task.output = task.outputs[task.draft.incrementId] || data.output
        task.detections = outputs.flatMap(o => o.annotations.map(a => ({ ...a, id: o.increment_id + ':' + a.id }))).map(a => ({ id: a.id, className: a.class_name, targetId: a.target_id, level: a.level, color: a.color, points: a.points, type: a.type, label: a.label, confidence: a.confidence, bbox: a.coordinates, warning: a.level === 'warning' }))
        task.stats = { current: primaryCount(task.output.statistics, task.output.increment_id), total: null, events: null, frames: data.processed_frames, latency: data.processing_ms, updatedAt: data.updated_at }
        task.history = [...task.history, task.stats.current].slice(-30)
        task.error = undefined
        await nextTick()
        await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
        finishFrame()
      } catch (error) {
        task.error = error instanceof Error ? error.message : '处理帧失败'
        if (!task.background) task.status = 'error'
        socket.close()
      }
    }
    socket.onerror = () => { if (sockets.get(sourceId) === socket) { task.streamConnected = false; task.error = task.background ? '结果连接中断，正在重连；后台任务状态待确认' : '推理结果流连接失败，请检查后端服务' } }
    socket.onclose = () => {
      if (sockets.get(sourceId) !== socket) return
      sockets.delete(sourceId)
      pendingAcks.delete(sourceId)
      task.streamConnected = false
      if (task.status === 'running') {
        if (task.background) {
          if (networkCamera) {
            task.frameImage = undefined
            task.detections = []
          }
          task.error = '结果连接中断，正在重连；后台任务状态待确认'
          reconnectStream(sourceId, task)
        } else {
          task.status = 'error'
          task.taskRetry = undefined
          task.error = task.error || '本机摄像头连接已断开，请重新启动任务'
        }
      }
      releaseUnused()
    }
  }

  function seekVideo(position: number) {
    const s = source.value, task = current.value
    if (!s || s.kind !== 'file' || !task || !Number.isFinite(position)) return
    const target = Math.max(0, Math.min(position, task.videoDuration || position))
    if (['starting', 'stopping'].includes(task.status)) return
    if (task.status === 'running' && mode.value === 'api') {
      const socket = sockets.get(s.id)
      if (socket?.readyState !== WebSocket.OPEN) return notify('结果流尚未连接，请稍后再定位')
      task.seekSerial = (task.seekSerial || 0) + 1
      task.seeking = true
      task.hasSeek = true
      task.awaitingResume = false
      pendingAcks.delete(s.id)
      task.snapshots = {}
      task.frameImage = undefined; task.output = undefined; task.outputs = {}; task.detections = []
      task.stats = { ...emptyStats(), frames: task.stats.frames }
      task.resultMediaTime = target
      socket.send(JSON.stringify({ type: 'seek', position_ms: target * 1000, seek_seq: task.seekSerial, paused: !!task.playbackPaused }))
    } else {
      task.startPosition = target
      task.resultMediaTime = target
      task.snapshots = {}
      task.frameImage = undefined; task.output = undefined; task.outputs = {}; task.detections = []
      task.stats = emptyStats(); task.status = 'idle'; task.error = undefined; task.completionReason = undefined
      notify(`已设置分析起点 ${target.toFixed(1)} 秒`)
    }
  }

  function toggleProcessingPlayback() {
    const task = current.value
    if (!task || task.status !== 'running' || task.seeking) return
    const input = source.value
    if (mode.value === 'api' && input?.kind === 'file') {
      const socket = sockets.get(input.id)
      if (socket?.readyState !== WebSocket.OPEN) return notify('结果连接尚未恢复，请稍后再操作')
      socket.send(JSON.stringify({ type: task.playbackPaused ? 'resume' : 'pause', seek_seq: task.seekSerial || 0 }))
    }
    task.playbackPaused = !task.playbackPaused
    if (!task.playbackPaused) {
      const acknowledge = pendingAcks.get(selectedId.value)
      if (acknowledge) acknowledge()
      else if (task.awaitingResume) {
        const socket = sockets.get(selectedId.value)
        if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'resume', seek_seq: task.seekSerial || 0 }))
      }
      task.awaitingResume = false
      pendingAcks.delete(selectedId.value)
    }
  }

  async function stop(id = selectedId.value, quiet = false): Promise<AnalysisActionResult> {
    if (!quiet && batchBusy.value) return { status: 'skipped' }
    // A global stop also covers an individual start whose HTTP request is pending.
    if (pendingStarts.has(id)) await pendingStarts.get(id)
    const task = tasks[id]
    if (!task || !['running', 'stopping'].includes(task.status)) return { status: 'skipped' }
    task.status = 'stopping'
    clearReconnect(id)
    try {
      if (mode.value === 'api' && task.taskId) {
        const socket = sockets.get(id)
        try { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'stop' })) } catch { /* HTTP停止请求仍须发送。 */ }
        const result = await api.stop(baseUrl.value, task.taskId)
        if (!result.ok) throw new Error('后端未确认停止，请重试')
        updateTrainingCapture(task, result.training_capture)
      }
      task.status = 'finished'
      task.reconnectAttempt = 0
      task.taskRetry = undefined
      sockets.get(id)?.close()
      task.playbackPaused = false
      task.seeking = false
      task.awaitingResume = false
      pendingAcks.delete(id)
      releaseUnused()
      if (!quiet) notify('分析已停止，统计结果已保留')
      return { status: 'done' }
    } catch (error) {
      task.status = task.background ? 'stopping' : 'running'
      const message = task.background ? '停止状态尚未确认，正在查询后端；请勿重复启动任务' : error instanceof Error ? error.message : '停止失败，请重试'
      if (!quiet) notify(message)
      return { status: 'failed', message }
    }
  }

  async function controlAll(action: 'start' | 'stop') {
    if (batchBusy.value || loading.value) return
    batchBusy.value = action
    try {
      const ids = inputs.value.map(input => input.id)
      const result = await runAnalysisBatch(ids, id => action === 'start' ? start(id, true) : stop(id, true), action === 'stop')
      const verb = action === 'start' ? '启动' : '结束'
      const summary = `已${verb} ${result.done.length} 路，跳过 ${result.skipped.length} 路`
      const failure = result.failed[0]
      const name = failure && (inputs.value.find(input => input.id === failure.id)?.name || failure.id)
      notify(failure ? `${summary}，${result.failed.length} 路未成功（${name}：${failure.message || '请检查任务状态'}）` : summary + (mode.value === 'mock' ? '（演示模式）' : ''))
    } finally { batchBusy.value = null }
  }

  let polling = false
  const timer = setInterval(async () => {
    if (polling) return
    polling = true
    const epoch = generation
    try {
      if (mode.value === 'api' && Date.now() - lastTaskSync >= 3000) {
        lastTaskSync = Date.now()
        try { await syncServerTasks() } catch { /* 断线期间保留已知任务，下次同步重试。 */ }
      }
      await Promise.all(Object.entries(tasks).map(async ([id, task]) => {
        if (task.videoExport?.id && exportBusy(task)) {
          try {
            task.videoExport = await api.exportStatus(baseUrl.value, task.videoExport.id)
            if (task.videoExport.status === 'completed') notify(`视频已导出：${task.videoExport.output_path}`)
          } catch { /* 暂时断线时保留任务状态，下次轮询重试。 */ }
        }
        if (task.status !== 'running') return
        if (mode.value === 'mock') tickDemo(task, inputs.value.find(input => input.id === id)?.kind === 'camera')
        // 后台推理独立运行；WebSocket只订阅最新结果，轮询负责发现和恢复任务。
      }))
    } finally { polling = false }
  }, 1000)

  const deviceChanged = () => { if (mode.value === 'api') void syncDevices().catch(() => {}) }
  navigator.mediaDevices?.addEventListener('devicechange', deviceChanged)
  onUnmounted(() => {
    disposed = true
    navigator.mediaDevices?.removeEventListener('devicechange', deviceChanged)
    captures.forEach(c => c.close()); captures.clear()
    clearTimeout(persistenceTimer)
    void persistNow()
    clearInterval(timer)
    clearTimeout(toastTimer)
    for (const timer of reconnectTimers.values()) clearTimeout(timer)
    reconnectTimers.clear()
    for (const socket of sockets.values()) socket.close()
    for (const file of files.value) if (file.url) URL.revokeObjectURL(file.url)
  })
  void refresh()
  return { batchBusy, startableCount, startAll: () => controlAll('start'), stopAll: () => controlAll('stop'), persistenceStatus, persistNow, setInputRoi, exportVideo, exportBusy, inputs, addInput, configureInput, removeInput, selectIncrement, toggleIncrement, resetAlgorithmSettings, previewStream, cameraMessage, detectingCamera, detectLocalCameras, closeCamera, mode, baseUrl, cameras, files, increments, selectedId, source, current, tasks, loading, connectionError, toast, runningCount, model, activeModel, locked, notify, refresh, connect, select, addFiles, saveSettings, start, stop, seekVideo, toggleProcessingPlayback }
}


