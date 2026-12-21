export type Mode = 'mock' | 'api'
export interface SpeakerSettings {
  enabled: boolean
  device_id: string | null
  volume: number
  helmet_text: string
  vest_text: string
  fire_text: string
  intrusion_text?: string
  smoke_text: string
}
export interface SpeakerDevice { id: string; name: string }
export interface SpeakerCatalog {
  supported: boolean
  devices: SpeakerDevice[]
  voices: { id: string; name: string; language: string }[]
}
export interface SpeakerJob {
  id: string | null
  status: 'queued' | 'speaking' | 'completed' | 'failed' | 'cancelled'
  device_id?: string
  text?: string
  error: string | null
}
export type Box = [number, number, number, number]
export interface Source {
  speaker?: SpeakerSettings
  recordingCode?: string
  recordViolations?: boolean
  collectTrainingData?: boolean
  ocrRoi?: Box
  roi?: Box
  id: string
  name: string
  location: string
  kind: 'camera' | 'file'
  online: boolean
  url?: string
  file?: File
  size?: number
  contentId?: string
  loop?: boolean
  incrementIds?: string[]
  uploadedVideo?: { id: string; duration_s: number; frames: number; width: number; height: number; fps: number }
  streamUrl?: string
  deviceId?: string  // 浏览器本机摄像头，与服务端配置摄像头区分。
}
export interface Increment {
  id: string
  name: string
  version: string
  description: string
  category: string
  available: boolean
  metricLabel: string
  requiresRegion?: boolean
  supportsEvents?: boolean
  streamProtocol?: string
}
export interface DangerAreaSettings {
  model: 'yolo11m' | 'yolov8n'
  regions: {name: string; points: [number, number][]}[]
  confirm: number
  recover: number
  lost: number
  cooldown: number
}
export interface Settings {
  vehicleSpeed?: {
    points: [number, number][]; length: number; width: number; maxSpeed: number
    captureMode: 'all' | 'overspeed' | 'none'
    imageQuality: number; autoCleanup: boolean; retentionDays: number
  }
  dangerArea?: DangerAreaSettings
  incrementId: string
  /** 旧版单帧快照字段。升级为定期检测配置后不再提交此字段。 */
  snapshotInterval?: number
  inspectionInterval?: number
  inspectionWindow?: number
  inspectionSamples?: number
  vestReview?: 'auto' | 'base' | 'review'
  threshold: number
  sampleFps: number
  duration: number
  roi?: Box
  fireSmoke?: FireSmokeSettings
  personConfidence?: number
  tracker?: TrackerSettings
  confirmation?: ConfirmationSettings
}
export interface FireSmokeSettings {
  interval: number
  smoke_confidence: number
  fire_fast_confidence: number
  fire_window: number
  fire_ratio: number
  smoke_window: number
  smoke_ratio: number
  end_after: number
}
export interface TrackerSettings {
  track_high_thresh: number
  track_low_thresh: number
  new_track_thresh: number
  track_buffer: number
  match_thresh: number
  fuse_score: boolean
}
export interface ConfirmationSettings {
  window: number
  min_samples: number
  ratio: number
  min_span: number
  stale: number
  lost_timeout: number
}
export interface Stats {
  current: number
  total: number | null
  events: number | null
  frames: number
  latency: number | null
  updatedAt: string | null
}
export interface Detection {
  points?: [number, number][] | null
  type?: 'bbox' | 'polygon'
  id: string
  label: string
  confidence: number
  bbox: Box
  warning: boolean
  className?: string
  targetId?: string | null
  color?: string | null
  level?: 'normal' | 'warning' | 'info'
}
export interface LogEntry {
  id: string
  time: string
  name: string
  detail: string
}
export interface DisplaySettings {
  enabled?: boolean
  confidence?: boolean
  ids?: boolean
  fills?: boolean
  roi?: boolean
  frameInfo?: boolean
  lineWidth: number  // 当前输入源全部检测框的线宽，单位 px。
  labels: boolean
  boxes: boolean
  classes: Record<string, { enabled?: boolean; labels: boolean; boxes: boolean }>
}
export interface VideoExportJob {
  id: string
  status: 'preparing' | 'queued' | 'running' | 'finalizing' | 'completed' | 'error' | 'cancelled'
  processed_frames: number
  total_frames: number
  progress: number
  output_path: string
  file_name: string
  error?: string | null
}
export interface IncrementSnapshot {
  image: string
  width: number
  height: number
  capturedAt: string
  mediaTime: number
  cycle: number
  output: IncrementOutput
}
export interface TrainingCapture {
  enabled: boolean
  stopped: boolean
  saved: number
  pending: number
  dropped: number
  bytes: number
  error: string | null
}
export interface TaskState {
  background?: boolean
  streamConnected?: boolean
  reconnectAttempt?: number
  taskRetry?: { attempt: number; delaySeconds: number; error: string }
  speakerStatus?: SpeakerJob | null
  violationRecords?: number
  recordingError?: string | null
  trainingCapture?: TrainingCapture
  snapshots?: Record<string, IncrementSnapshot>
  videoExport?: VideoExportJob
  alarmRecords?: AlarmRecord[]
  startPosition?: number
  seekSerial?: number
  seeking?: boolean
  awaitingResume?: boolean
  preparing?: boolean
  hasSeek?: boolean
  segmentIndex?: number
  segmentFrames?: number
  segmentStart?: number
  mediaFrameIndex?: number
  algorithmDrafts?: Record<string, Settings>
  outputs?: Record<string, IncrementOutput>
  cycleIndex?: number
  cycleFrames?: number
  display?: DisplaySettings
  status: 'idle' | 'running' | 'finished' | 'error' | 'starting' | 'stopping'
  settings: Settings
  draft: Settings
  elapsed: number
  taskId?: string
  error?: string
  stats: Stats
  detections: Detection[]
  logs: LogEntry[]
  history: number[]
  resultMediaTime?: number
  frameImage?: string
  frameWidth?: number
  frameHeight?: number
  totalFrames?: number
  videoDuration?: number
  output?: IncrementOutput
  playbackPaused?: boolean
  completionReason?: string
}

// 每个增量的核心输出：统计量 + 视频标记；外层元数据用于帧对齐。
export interface Metric {
  key: string
  name: string
  value: number
  unit: string
  scope: 'current_frame' | 'task_total' | 'cycle_total' | 'segment_total'
  display?: boolean
}
export interface Annotation {
  type: 'bbox' | 'polygon'
  points?: [number, number][] | null
  id: string
  coordinates: Box
  label: string
  class_name: string
  color?: string | null
  confidence: number
  level: 'normal' | 'warning' | 'info'
  target_id: string | null
  attributes?: Record<string, boolean | null>
}
export interface AlarmRecord {
  id: string
  kind: 'fire' | 'smoke' | 'intrusion' | 'overspeed'
  section_speed_kmh?: number
  speed_limit_kmh?: number
  excess_kmh?: number
  section_distance_m?: number
  section_time_s?: number
  region_name?: string | null
  target_id?: string | null
  event_id: number
  task_id: string
  camera_id: string
  increment_id: string
  frame_id: number
  timestamp_ms: number
  first_detected_ms: number
  source_type: 'file' | 'camera' | null
  video_seconds: number | null
  occurred_at: string | null
  cycle_index: number
  segment_index: number
}
export interface IncrementOutput {
  inspection?: {
    status: 'collecting' | 'waiting' | 'completed' | 'incomplete' | 'snapshot'
    collected: number
    expected: number
    next_ms?: number | null
    window_start_ms?: number | null
  } | null
  sampled?: boolean
  sample_timestamp_ms?: number | null
  sample_media_timestamp_ms?: number | null
  sampled_at?: string | null
  alarms?: AlarmRecord[]
  cycle_index?: number
  media_timestamp_ms?: number
  task_id: string
  camera_id: string
  increment_id: string
  frame_id: number
  timestamp_ms: number
  status: 'success'
  statistics: Metric[]
  annotations: Annotation[]
}
export interface FramePacket {
  inspection_snapshot?: { output: IncrementOutput; width: number; height: number; image_base64: string }
  speaker_status?: SpeakerJob | null
  violation_records?: number
  recording_error?: string | null
  training_capture?: TrainingCapture
  seek_seq?: number
  segment_index?: number
  segment_frames?: number
  segment_start_ms?: number
  media_frame_index?: number
  outputs?: IncrementOutput[]
  cycle_index?: number
  cycle_frames?: number
  media_timestamp_ms?: number
  type: 'frame'
  task_id: string
  frame_id: number
  timestamp_ms: number
  processed_frames: number
  total_frames: number
  duration_s: number
  width: number
  height: number
  processing_ms: number
  updated_at: string
  image_mime: string
  image_base64: string
  output: IncrementOutput
}

export type ReviewLabel = 'no_helmet' | 'no_vest' | 'compliant'
export interface PersonReview {
  labels: ReviewLabel[]
  revision: number
  reviewed_at: string
}
export interface InspectionCounts {
  pending_people: number
  total_people: number
  compliant: number
  improper_attire: number
  no_helmet: number
  no_vest: number
  both_missing: number
}
export interface InspectionPage {
  items: {
    id: string
    task_id: string
    source_code: string
    source_name: string
    saved_at: string
    date: string
    cycle_index: number
    segment_index: number
    video_seconds: number | null
    statistics: InspectionCounts | null
    inspection: NonNullable<IncrementOutput['inspection']>
    violation_id: string | null
  }[]
  total: number
  page: number
  page_size: number
  totals: InspectionCounts & { pending_records: number; completed: number; incomplete: number; violating_inspections: number }
}
export interface PassageFilters {
  source: string; start: string; end: string; status: string; direction: string
}
export type PassageGate = 'entry' | 'exit'
export interface GatePhoto {
  status: 'saved' | 'disabled' | 'expired' | 'missing' | 'failed'
  timestamp?: { value?: string | null } | null
  frame_id?: number | null
  timestamp_ms?: number | null
  video_seconds?: number | null
}
export type PassagePhotos = Record<PassageGate, GatePhoto>
export interface PassageRow {
  photos?: PassagePhotos
  id: string; source_code: string; source_name: string; record_no: number
  passed_at: string; time_source: 'ocr' | 'system'; confirmation_seconds: number | null
  video_seconds: number | null; direction: 'near_to_far' | 'far_to_near'
  distance_m: number; elapsed_s: number; speed_kmh: number; limit_kmh: number
  overspeed: boolean; excess_kmh: number
  photo_status: GatePhoto['status']
}
export interface PassagePage {
  items: PassageRow[]; page: number; page_size: number
  sources: { source_code: string; source_name: string }[]
  totals: { total: number; normal: number; overspeed: number; average: number | null; maximum: number | null; rate: number }
}
export interface ViolationRecord {
  person_reviews?: (PersonReview | null)[]
  pending_people?: number
  photos?: PassagePhotos
  passage?: Pick<PassageRow, 'record_no' | 'passed_at' | 'speed_kmh' | 'limit_kmh' | 'excess_kmh'>
  photo_status?: PassageRow['photo_status']
  // Full-frame overlay only. The indexed person crops refer to output.annotations.
  non_violation_boxes?: Box[]
  overview_path?: string | null
  person_images?: {
    image_path: string
    annotation_id: string
    target_id: string | null
    helmet: boolean | null
    vest: boolean | null
  }[]
  id: string
  record_type: 'violation_snapshot' | 'vehicle_passage'
  source_code: string
  source_name: string
  source_type: 'file' | 'camera'
  source_file: string | null
  increment_id: string
  date: string
  saved_at: string
  video_seconds: number | null
  cycle_index: number
  width: number
  height: number
  tag: string
  categories: string[]
  model_version: string | null
  timestamp: { value: string | null; source: 'ocr' | 'system_fallback' | 'unrecognized'; ocr_text: string; confidence: number | null; error: string | null }
  output: IncrementOutput
}
