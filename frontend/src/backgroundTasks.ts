import type { IncrementOutput, Settings, Source, TaskState, TrainingCapture } from './types'
import { normalizeSettings, primaryCount } from './lib.ts'

export interface ServerTask {
  id: string
  input_id: string | null
  source_type: 'file' | 'camera'
  source_id: string
  background: boolean
  paused: boolean
  stop_requested?: boolean
  reconnect_attempt?: number
  task_retry_attempt?: number
  task_retry_delay_s?: number
  task_retry_error?: string | null
  status: 'running' | 'finished' | 'error'
  settings: Settings
  algorithms: Settings[]
  outputs: IncrementOutput[]
  last_output: IncrementOutput | null
  processed_frames: number
  total_frames: number
  duration_s: number
  elapsed: number
  seek_seq: number
  media_timestamp_ms: number
  media_frame_index: number
  segment_index: number
  segment_frames: number
  segment_start_ms: number
  cycle_index: number
  cycle_frames: number
  loop: boolean
  error?: string | null
  reason?: string | null
  violation_records?: number
  recording_error?: string | null
  training_capture?: TrainingCapture
  alarm_records?: import('./types').AlarmRecord[]
}

// 轮询和画面解码异步返回。延迟到达的旧帧不能撤回已保存的计数或自动停止提示。
export function updateTrainingCapture(task: TaskState, incoming?: TrainingCapture) {
  if (!incoming) return
  const last = task.trainingCapture
  if (last && (last.saved > incoming.saved || last.dropped > incoming.dropped ||
      (last.stopped && !incoming.stopped) ||
      last.saved + last.dropped + last.pending > incoming.saved + incoming.dropped + incoming.pending)) return
  task.trainingCapture = incoming
}

// Restore the backend's actual task, never create a replacement on page reload.
export function restoreServerTask(task: TaskState, source: Source, snapshot: ServerTask, restoreConfiguration = false) {
  const changed = task.taskId !== snapshot.id
  // Recovery keeps the same task ID. Clear the interrupted frame and boxes,
  // retaining the dated inspection snapshot, history and display settings.
  const resetFrame = snapshot.status === 'running' && (
    snapshot.task_retry_attempt || snapshot.reconnect_attempt || task.segmentIndex !== snapshot.segment_index
    || (snapshot.source_type === 'camera' && task.streamConnected === false)
  )
  if (changed || resetFrame) {
    task.frameImage = undefined
    task.detections = []
  }
  if (changed) {
    task.snapshots = {}
    task.trainingCapture = undefined
    task.history = []
    task.streamConnected = false
  }
  task.taskId = snapshot.id
  task.background = snapshot.background
  if (changed || restoreConfiguration) {
    task.settings = normalizeSettings(snapshot.settings)
    task.algorithmDrafts = Object.fromEntries(snapshot.algorithms.map(settings => [settings.incrementId, normalizeSettings(settings)]))
    const draftId = snapshot.algorithms.some(s => s.incrementId === task.draft.incrementId) ? task.draft.incrementId : snapshot.settings.incrementId
    task.draft = normalizeSettings(task.algorithmDrafts[draftId] || snapshot.settings)
    source.incrementIds = snapshot.algorithms.map(s => s.incrementId)
    source.loop = snapshot.loop
    source.roi = snapshot.settings.roi
  }
  task.status = snapshot.status === 'running' && snapshot.stop_requested ? 'stopping' : snapshot.status
  task.reconnectAttempt = task.status === 'running' ? snapshot.reconnect_attempt || 0 : 0
  task.taskRetry = task.status === 'running' && snapshot.task_retry_attempt
    ? { attempt: snapshot.task_retry_attempt, delaySeconds: snapshot.task_retry_delay_s || 0, error: snapshot.task_retry_error || '' }
    : undefined
  task.error = snapshot.error || undefined
  task.completionReason = snapshot.reason || undefined
  task.seekSerial = snapshot.seek_seq
  if (source.kind === 'file') task.playbackPaused = snapshot.paused
  task.elapsed = snapshot.elapsed
  task.totalFrames = snapshot.total_frames
  task.videoDuration = snapshot.duration_s
  task.resultMediaTime = snapshot.media_timestamp_ms / 1000
  task.mediaFrameIndex = snapshot.media_frame_index
  task.segmentIndex = snapshot.segment_index
  task.segmentFrames = snapshot.segment_frames
  task.segmentStart = snapshot.segment_start_ms / 1000
  task.cycleIndex = snapshot.cycle_index
  task.cycleFrames = snapshot.cycle_frames
  task.hasSeek = snapshot.seek_seq > 0
  task.violationRecords = snapshot.violation_records || 0
  task.recordingError = snapshot.recording_error || null
  updateTrainingCapture(task, snapshot.training_capture)
  task.alarmRecords = (snapshot.alarm_records || []).slice(-500)
  task.outputs = Object.fromEntries(snapshot.outputs.map(output => [output.increment_id, output]))
  task.output = task.outputs[task.draft.incrementId] || snapshot.last_output || undefined
  task.stats = { ...task.stats, frames: snapshot.processed_frames,
    current: task.output ? primaryCount(task.output.statistics, task.output.increment_id) : task.stats.current }
}

export function staleAnalysisFrame(task: TaskState, segmentIndex?: number) {
  // A retry or segment change can arrive while the browser decodes a frame.
  return !!task.taskRetry || !!task.reconnectAttempt || task.streamConnected === false
    || (segmentIndex ?? 1) < (task.segmentIndex ?? 1)
}

const recoveryLabels = { results: '结果重连中', camera: '摄像头重连中', task: '任务重试中' }

export function taskRecovery(task?: TaskState): keyof typeof recoveryLabels | undefined {
  if (task?.status !== 'running') return
  if (task.background && task.streamConnected === false) return 'results'
  if (task.reconnectAttempt) return 'camera'
  if (task.taskRetry) return 'task'
}

const taskLabels = { idle: '待启动', starting: '正在启动', running: '分析中', stopping: '正在停止', finished: '已停止', error: '任务异常' }

export function taskStatusLabel(task?: TaskState): string {
  if (!task) return taskLabels.idle
  const recovery = taskRecovery(task)
  if (recovery) return recoveryLabels[recovery]
  return task.completionReason === 'eof' ? '已完成' : taskLabels[task.status]
}
