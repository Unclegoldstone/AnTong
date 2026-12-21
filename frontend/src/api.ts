import type { HistoryFilters, ReviewMove } from './attireReview'
import type { ServerTask } from './backgroundTasks'
import type { SavedInput } from './inputPersistence'
import type { Increment, Settings, Source, IncrementOutput, DisplaySettings, VideoExportJob, ViolationRecord, ReviewLabel, InspectionPage, PassageFilters, PassagePage, PassageGate } from './types'
import { normalizeSettings } from './lib.ts'
import type { SpeakerCatalog, SpeakerJob, SpeakerSettings } from './types'
import { defaultSpeakerSettings } from './speakers.ts'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

// 后端约定独立收敛在此；API 模式请求失败时不会替换为假结果。
async function request<T>(base: string, path: string, options: RequestInit = {}, timeoutMs = 10000): Promise<T> {
  const response = await fetch(base.replace(/\/$/, '') + path, { ...options, signal: AbortSignal.timeout(timeoutMs) })
  if (!response.ok) {
    const body = await response.text()
    throw new ApiError(response.status, `后端返回 ${response.status}${body ? '：' + body.slice(0, 120) : ''}`)
  }
  return response.json() as Promise<T>
}
// 同一文件被多个输入源引用时共享上传请求，后端视频可重复建立独立任务。
interface UploadedVideo { id: string; duration_s: number; frames: number; width: number; height: number; fps: number }
const uploads = new Map<string, WeakMap<File, Promise<UploadedVideo>>>()
async function prepare(base: string, source: Source): Promise<UploadedVideo> {
  if (!source.file) { if (source.uploadedVideo) return source.uploadedVideo; throw Error('请重新导入此视频文件') }
  if (!uploads.has(base)) uploads.set(base, new WeakMap())
  const cache = uploads.get(base)!
  if (!cache.has(source.file)) {
    const body = new FormData(); body.append('file', source.file)
    cache.set(source.file, request<UploadedVideo>(base, '/api/v1/videos', { method: 'POST', body })
      .catch(error => { cache.delete(source.file!); throw error }))
  }
  const uploaded = await cache.get(source.file)!
  source.uploadedVideo = uploaded
  return uploaded
}
function taskSettings(settings: Settings, algorithms: Settings[]) {
  const upgrade = (config: Settings) => config.incrementId === 'increment_001_ppe' ? normalizeSettings(config) : config
  return { settings: upgrade(settings), algorithms: algorithms.map(upgrade) }
}

export const api = {
  alarmDownload: (base: string, id: string) => base.replace(/\/$/, '') + '/api/v1/tasks/' + encodeURIComponent(id) + '/alarms',
  tasks: (base: string) => request<{items: ServerTask[]}>(base, '/api/v1/tasks?active_only=true'),
  inputConfiguration: (base: string) => request<{ inputs: SavedInput[] }>(base, '/api/v1/configuration/inputs'),
  saveInputConfiguration: (base: string, inputs: SavedInput[]) => request<{ ok: boolean }>(base, '/api/v1/configuration/inputs', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ inputs }) }),
  videoContent: (base: string, id: string) => base.replace(/\/$/, '') + '/api/v1/videos/' + encodeURIComponent(id) + '/content',

  speakers: (base: string) => request<SpeakerCatalog>(base, '/api/v1/speakers'),
  testSpeaker: (base: string, speaker: SpeakerSettings, text: string) => request<SpeakerJob>(base, '/api/v1/speakers/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({speaker, text}) }),
  speakerJob: (base: string, id: string) => request<SpeakerJob>(base, '/api/v1/speakers/jobs/' + encodeURIComponent(id)),
  taskSpeaker: (base: string, id: string) => request<SpeakerJob | null>(base, '/api/v1/speakers/tasks/' + encodeURIComponent(id)),
  prepare,
  inspections: (base: string, filters: HistoryFilters & { page: number }) =>
    request<InspectionPage>(base, '/api/v1/violations/inspections?' + new URLSearchParams({
      source: filters.source, date: filters.date, task_id: filters.task_id, page: String(filters.page), page_size: '30',
    })),
  inspectionNeighbor: (base: string, filters: HistoryFilters, anchor_id: string, move: ReviewMove) =>
    request<ViolationRecord | null>(base, '/api/v1/violations/inspections/neighbor?' +
      new URLSearchParams({ ...filters, anchor_id, move })),
  violationOverview: (base: string, id: string) => base.replace(/\/$/,'')+'/api/v1/violations/'+encodeURIComponent(id)+'/overview',
  violationPerson: (base: string, id: string, index: number) => base.replace(/\/$/,'')+'/api/v1/violations/'+encodeURIComponent(id)+'/people/'+index,
  violations: (base: string, filters: {source: string; date: string; increment: string; category: string; page: number; pending_only?: boolean; anchor_id?: string; move?: ReviewMove}) =>
    request<{ items: ViolationRecord[]; page: number; selected?: ViolationRecord | null; total: number; pending_people: number; pending_records: number }>(
      base, '/api/v1/violations?' + new URLSearchParams(Object.entries(filters).map(([key, value]) => [key, String(value)]))),
  reviewPerson: (base: string, id: string, index: number, labels: ReviewLabel[], revision: number) =>
    request<ViolationRecord>(base, '/api/v1/violations/' + encodeURIComponent(id) + '/people/' + index + '/review', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ labels, revision }),
    }),
  passages: (base: string, filters: PassageFilters, page: number) =>
    request<PassagePage>(base, '/api/v1/vehicle-passages?' + new URLSearchParams({ ...filters, page: String(page) })),
  passageCsv: (base: string, filters: PassageFilters) =>
    base.replace(/\/$/, '') + '/api/v1/vehicle-passages/export.csv?' + new URLSearchParams({ ...filters }),
  passageImage: (base: string, id: string, download = false, gate?: PassageGate) => {
    const query = new URLSearchParams()
    if (gate) query.set('gate',gate)
    if (download) query.set('download','true')
    return base.replace(/\/$/, '') + '/api/v1/vehicle-passages/' + encodeURIComponent(id) + '/image' + (query.size ? '?' + query : '')
  },
  violationOptions: (base: string) => request<{sources:{source_code:string;source_name:string}[];dates:string[];increments:string[]}>(base, '/api/v1/violations/options'),
  violation: (base: string, id: string) => request<ViolationRecord>(base, '/api/v1/violations/'+encodeURIComponent(id)),
  violationImage: (base: string, id: string) => base.replace(/\/$/,'')+'/api/v1/violations/'+encodeURIComponent(id)+'/image',
  sources: (base: string) => request<Source[]>(base, '/api/v1/cameras'),
  increments: (base: string) => request<Increment[]>(base, '/api/v1/increments'),
  async start(base: string, source: Source, settings: Settings, algorithms: Settings[] = [settings], startPosition = 0) {
    let sourceId = source.uploadedVideo?.id || source.contentId || source.id
    if (source.file) {
      sourceId = (await prepare(base, source)).id
    }
    return request<{ id: string; stream_url: string; background: boolean; task?: ServerTask }>(base, '/api/v1/tasks', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stream_url: source.streamUrl || undefined, source_id: sourceId, input_id: source.id, source_type: source.kind,
        speaker: { ...defaultSpeakerSettings(source.speaker), enabled: false }, // 暂停播报，忽略旧输入源的启用状态。
        source_code: source.recordingCode, source_name: source.name, record_violations: source.recordViolations !== false, ocr_roi: source.ocrRoi || [0,0,1,.2],
        collect_training_data: source.collectTrainingData === true && algorithms.some(s => s.incrementId === 'increment_001_ppe'),
        input_roi: source.roi || null, loop: source.kind === 'file' && !!source.loop, start_position_ms: source.kind === 'file' ? startPosition * 1000 : 0, ...taskSettings(settings, algorithms) }),
    })
  },
  async exportVideo(base: string, source: Source, settings: Settings, algorithms: Settings[], display: DisplaySettings, overlay: boolean) {
    const video = await prepare(base, source)
    return request<VideoExportJob>(base, '/api/v1/exports', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_id: video.id, input_id: source.id, source_type: 'file', source_name: source.name, source_code: source.recordingCode, input_roi: source.roi || null, ...taskSettings(settings, algorithms), display, overlay }),
    })
  },
  exportStatus: (base: string, id: string) => request<VideoExportJob>(base, `/api/v1/exports/${encodeURIComponent(id)}`),
  stop: (base: string, id: string) => request<{ ok: boolean } & Pick<ServerTask, 'training_capture'>>(base, `/api/v1/tasks/${encodeURIComponent(id)}/stop`, { method: 'POST' }, 120000),
  result: (base: string, id: string) => request<ServerTask>(base, `/api/v1/tasks/${encodeURIComponent(id)}/result`),
  streamUrl(base: string, id: string) {
    const url = new URL(base.replace(/\/$/, '') + `/api/v1/tasks/${encodeURIComponent(id)}/stream`)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    return url.href
  },
}
