import type { IncrementOutput, Settings, Source, TaskState } from './types'
import { normalizeSettings, primaryCount } from './lib.ts'

export interface ServerTask {
  id: string
  input_id: string | null
  source_type: 'file' | 'camera'
  source_id: string
  background: boolean
  paused: boolean
  stop_requested?: boolean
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
  alarm_records?: import('./types').AlarmRecord[]
}

// Restore the backend's actual task, never create a replacement on page reload.
export function restoreServerTask(task: TaskState, source: Source, snapshot: ServerTask, restoreConfiguration = false) {
  const changed = task.taskId !== snapshot.id
  if (changed) {
    task.frameImage = undefined
    task.snapshots = {}
    task.detections = []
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
  task.hasSeek = snapshot.segment_index > 1
  task.violationRecords = snapshot.violation_records || 0
  task.recordingError = snapshot.recording_error || null
  task.alarmRecords = (snapshot.alarm_records || []).slice(-500)
  task.outputs = Object.fromEntries(snapshot.outputs.map(output => [output.increment_id, output]))
  task.output = task.outputs[task.draft.incrementId] || snapshot.last_output || undefined
  task.stats = { ...task.stats, frames: snapshot.processed_frames,
    current: task.output ? primaryCount(task.output.statistics, task.output.increment_id) : task.stats.current }
}

