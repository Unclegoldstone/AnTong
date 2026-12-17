import type { AlarmRecord, Box, Settings, Source, Stats, Metric, TrackerSettings, ConfirmationSettings, FireSmokeSettings, DisplaySettings, DangerAreaSettings } from './types'

export const inspectionDefaults = { personConfidence: .6, inspectionInterval: 60, inspectionWindow: 3, inspectionSamples: 15, vestReview: 'auto' } as const

// 旧快照间隔控制单帧检测。已有输入源也从默认检测周期开始，避免意外高频推理。
export function normalizeSettings(s: Settings): Settings & { personConfidence: number; tracker: TrackerSettings; confirmation: ConfirmationSettings; inspectionInterval: number; inspectionWindow: number; inspectionSamples: number; fireSmoke: FireSmokeSettings; dangerArea: DangerAreaSettings } {
  const { snapshotInterval: _legacy, ...rest } = s
  return { ...rest,
    inspectionInterval: s.inspectionInterval ?? inspectionDefaults.inspectionInterval,
    inspectionWindow: s.inspectionWindow ?? inspectionDefaults.inspectionWindow,
    inspectionSamples: s.inspectionSamples ?? inspectionDefaults.inspectionSamples,
    vestReview: s.vestReview ?? inspectionDefaults.vestReview,
    personConfidence: s.personConfidence ?? inspectionDefaults.personConfidence,
    vehicleSpeed: { length: 42, width: 10, maxSpeed: 30, points: [],
      captureMode: 'all', imageQuality: 90, autoCleanup: false, retentionDays: 30, ...s.vehicleSpeed },
    dangerArea: { model: 'yolo11m', regions: [], confirm: .5, recover: 1, lost: 1, cooldown: 3, ...s.dangerArea }, fireSmoke: { interval: .2, fire_window: 2, fire_ratio: .4, smoke_confidence: .35, fire_fast_confidence: .5, smoke_window: 3, smoke_ratio: .7, end_after: 5, ...s.fireSmoke },
    tracker: { track_high_thresh: .25, track_low_thresh: .1, new_track_thresh: .25, track_buffer: 30, match_thresh: .8, fuse_score: true, ...s.tracker },
    confirmation: { window: 1, min_samples: 3, ratio: .8, min_span: .3, stale: 1.5, lost_timeout: 2, ...s.confirmation },
  }
}

export const emptyStats = (): Stats => ({ current: 0, total: null, events: 0, frames: 0, latency: null, updatedAt: null })
export function primaryCount(metrics: Metric[], incrementId: string): number {
  if (incrementId === 'increment_004_vehicle_speed') return metrics.find(m => m.key === 'overspeed_alarm_events')?.value || 0
  if (incrementId === 'increment_003_danger_area') return metrics.find(m => m.key === 'intrusion_person')?.value || 0
  if (incrementId === 'increment_002_fire_smoke') return metrics.filter(m => ['fire', 'smoke'].includes(m.key)).reduce((sum, m) => sum + m.value, 0)
  return metrics.find(m => m.key === 'improper_attire')?.value || 0
}
export function validateSettings(s: Settings, requiresRegion = false): string | null {
  if (!s.incrementId) return '请选择模型增量'
  if (!Number.isFinite(s.threshold) || s.threshold < 0.1 || s.threshold > 0.99) return '置信度应在 0.10 至 0.99 之间'
  if (!Number.isInteger(s.sampleFps) || s.sampleFps < 1 || s.sampleFps > 25) return '分析频率应为 1 至 25 的整数'
  if (!Number.isFinite(s.duration) || s.duration < 0 || s.duration > 60) return '持续确认时间应在 0 至 60 秒之间'
  const config = normalizeSettings(s)
  const inRange = (v: number, min: number, max: number) => Number.isFinite(v) && v >= min && v <= max
  if (s.incrementId === 'increment_001_ppe') {
    const { inspectionInterval: interval, inspectionWindow: window, inspectionSamples: samples } = config
    if (!inRange(interval, 3, 3600)) return '检测周期应为 3 至 3600 秒'
    if (!inRange(window, 1, 15)) return '采样窗口应为 1 至 15 秒'
    if (interval < window) return '检测周期不能小于采样窗口'
    if (!Number.isInteger(samples) || !inRange(samples, 8, 60)) return '每次采样帧数应为 8 至 60 的整数'
    if (samples > 15 * window) return '采样频率不能超过每秒 15 帧，请减少帧数或延长采样窗口'
    if (!['auto', 'base', 'review'].includes(config.vestReview ?? '')) return '请选择反光背心复核方式'
  }
  if (!inRange(config.personConfidence, .01, .99)) return '人员检测阈值应在 0.01 至 0.99 之间'
  const f = config.fireSmoke
  if (!inRange(f.smoke_confidence, .1, .99) || !inRange(f.fire_fast_confidence, .1, 1)) return '烟雾检测阈值或明火快速告警阈值无效'
  if (!inRange(f.interval, .05, 2) || ![f.fire_window, f.smoke_window].every(v => inRange(v, .2, 60) && v >= f.interval)) return '火烟检测间隔应为 0.05～2 秒，确认窗口应为 0.2～60 秒且不小于检测间隔'
  if (![f.fire_ratio, f.smoke_ratio].every(v => inRange(v, .1, 1)) || !inRange(f.end_after, 1, 300)) return '火烟命中比例应为 0.1～1，事件结束超时应为 1～300 秒'
  const t = config.tracker
  if (![t.track_high_thresh, t.track_low_thresh, t.new_track_thresh, t.match_thresh].every(v => inRange(v, 0, 1))) return 'ByteTrack 阈值应在 0 至 1 之间'
  if (t.track_low_thresh > t.track_high_thresh) return '跟踪低分阈值不能大于高分阈值'
  if (!Number.isInteger(t.track_buffer) || !inRange(t.track_buffer, 1, 1000)) return '轨迹保留帧数应为 1 至 1000 的整数'
  if (typeof t.fuse_score !== 'boolean') return '检测分数融合设置无效'
  const c = config.confirmation
  if (!inRange(c.window, .05, 60)) return '确认窗口应在 0.05 至 60 秒之间'
  if (!Number.isInteger(c.min_samples) || !inRange(c.min_samples, 1, 300)) return '最少有效样本应为 1 至 300 的整数'
  if (!inRange(c.ratio, .51, 1)) return '一致比例应在 0.51 至 1 之间'
  if (!inRange(c.min_span, 0, 60) || c.min_span > c.window) return '最短确认跨度不能大于确认窗口，且不能为负数'
  if (![c.stale, c.lost_timeout].every(v => inRange(v, .1, 300))) return '证据过期和失踪超时应在 0.1 至 300 秒之间'
  if (s.roi && (s.roi.length !== 4 || s.roi.some(v => !Number.isFinite(v) || v < 0 || v > 1) || s.roi[0] >= s.roi[2] || s.roi[1] >= s.roi[3])) return '检测区域坐标无效，请重新绘制'
  if (s.incrementId === 'increment_003_danger_area') {
    if (!config.dangerArea.regions.length) return '请先绘制至少一个危险区'
    const d = config.dangerArea
    if (d.regions.length>20) return '最多支持20个危险区'
    for (const zone of d.regions) { const issue=dangerPolygonIssue(zone.points); if(issue) return issue; if(!zone.name.trim()) return '请填写危险区名称' }
    if (![d.confirm, d.recover, d.cooldown].every(v => Number.isFinite(v) && v >= 0) || !inRange(d.lost, .05, 60)) return '危险区报警时间参数无效'
  }
  if (s.incrementId === 'increment_004_vehicle_speed') {
    const road = config.vehicleSpeed!
    if (!(road.length > 0 && road.length <= 10000 && road.width > 0 && road.width <= 1000)) return '请填写有效的路长和路宽（米）'
    if (!(road.maxSpeed > 0 && road.maxSpeed <= 500) || Math.abs(road.maxSpeed*100 - Math.round(road.maxSpeed*100)) > 1e-6) return '限速应大于 0 且不超过 500 km/h，最多两位小数'
    if (!['all','overspeed','none'].includes(road.captureMode)) return '请选择车辆抓拍模式'
    if (!Number.isInteger(road.imageQuality) || !inRange(road.imageQuality,1,100)) return '图片质量应为 1 至 100 的整数'
    if (!Number.isInteger(road.retentionDays) || !inRange(road.retentionDays,1,3650)) return '照片保留天数应为 1 至 3650 的整数'
    return roadIssue(road.points)
  }
  if (requiresRegion && s.incrementId !== 'increment_003_danger_area' && !s.roi) return '请先在视频画面中绘制检测区域'
  return null
}
export function roadIssue(points: [number, number][]): string | null {
  if (points.length !== 4 || points.some(p => p.some(v => !Number.isFinite(v) || v < 0 || v > 1))) return '请在画面上标定测速区的四个顶点'
  for (const [i, [x,y]] of points.entries()) {
    const [a,b] = points[(i+3)%4], [c,d] = points[(i+1)%4]
    if ((x-a)*(d-y) - (y-b)*(c-x) >= -1e-6) return '请按近左、近右、远右、远左顺序标定凸四边形'
  }
  return null
}
export function dangerPolygonIssue(points: [number,number][]): string | null {
  if (points.length < 3 || points.length > 100 || new Set(points.map(p=>p.join(','))).size !== points.length) return '请选择3～100个不重复的顶点'
  if (points.some(p=>p.some(v=>!Number.isFinite(v) || v<0 || v>1))) return '危险区坐标无效'
  const cross=(a:number[],b:number[],c:number[]) => (b[0]!-a[0]!)*(c[1]!-a[1]!)-(b[1]!-a[1]!)*(c[0]!-a[0]!)
  const on=(a:number[],b:number[],p:number[]) => Math.abs(cross(a,b,p))<1e-10 && p[0]!>=Math.min(a[0]!,b[0]!) && p[0]!<=Math.max(a[0]!,b[0]!) && p[1]!>=Math.min(a[1]!,b[1]!) && p[1]!<=Math.max(a[1]!,b[1]!)
  const n=points.length
  for(let i=0;i<n;i++) for(let j=i+1;j<n;j++) {
    if(j===i+1 || (i===0 && j===n-1)) continue
    const a=points[i]!, b=points[(i+1)%n]!, c=points[j]!, d=points[(j+1)%n]!
    if((cross(a,b,c)*cross(a,b,d)<0 && cross(c,d,a)*cross(c,d,b)<0) || on(a,b,c) || on(a,b,d) || on(c,d,a) || on(c,d,b)) return '危险区边界不能自交'
  }
  const area=Math.abs(points.reduce((sum,p,i)=>sum+p[0]*points[(i+1)%n]![1]-points[(i+1)%n]![0]*p[1],0))/2
  return area<1e-6 ? '危险区面积过小' : null
}
export function normalizedRect(x1: number, y1: number, x2: number, y2: number): Box {
  const c = (v: number) => Math.max(0, Math.min(1, v))
  return [c(Math.min(x1, x2)), c(Math.min(y1, y2)), c(Math.max(x1, x2)), c(Math.max(y1, y2))]
}
export function clock(seconds: number): string {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60].map(v => String(v).padStart(2, '0')).join(':')
}
export function fileSize(bytes: number): string {
  return bytes < 1048576 ? `${(bytes / 1024).toFixed(0)} KB` : `${(bytes / 1048576).toFixed(1)} MB`
}
export function isVideo(file: Pick<File, 'type' | 'name'>): boolean {
  return file.type.startsWith('video/') || /\.(mp4|webm|mov|m4v|avi|mkv|ogg|ogv)$/i.test(file.name)
}
export function csvCell(value: unknown): string {
  let text = String(value ?? '')
  // CSV 可能在表格软件中打开，避免名称被解释为公式。
  if (/^[=+@\-\t\r]/.test(text)) text = `'${text}`
  return `"${text.replaceAll('"', '""')}"`
}
export function statsCsv(source: Source, increment: string, stats: Stats, mode: string, metrics: Metric[] = []): string {
  const inspection = metrics.some(m => m.key === 'improper_attire') && metrics.some(m => m.key === 'total_people')
  const scope = (metric: Metric) => {
    if (inspection) return '本次检测'
    return metric.scope === 'task_total' ? '任务级' : metric.scope === 'cycle_total' ? '本轮' : metric.scope === 'segment_total' ? '本片段' : '当前帧'
  }
  return '\uFEFF' + [
    ['输入源', '模型增量', '模式', inspection ? '本次检测违规人数' : '当前数量', '累计人数', '事件数', '已分析帧', '更新时间', ...metrics.map(m => m.name + '（' + m.unit + ' / ' + scope(m) + '）')],
    [source.name, increment, mode, stats.current, stats.total ?? '未提供', stats.events ?? '未提供', stats.frames, stats.updatedAt ?? '尚无结果', ...metrics.map(m => m.value)],
  ].map(row => row.map(csvCell).join(',')).join('\r\n')
}

export const annotationClasses = [
  { key: 'improper_attire', name: '不规范着装人员' },
  { key: 'compliant_attire', name: '规范着装人员' },
  { key: 'Person', name: '人员', legacy: true }, { key: 'Hardhat', name: '已戴安全帽', legacy: true },
  { key: 'NO-Hardhat', name: '未戴安全帽', legacy: true },
  { key: 'Safety Vest', name: '已穿安全服', legacy: true }, { key: 'NO-Safety Vest', name: '未穿安全服', legacy: true },
  { key: 'speed_zone', name: '测速区' }, { key: 'speed_gate', name: '计时线' },
  { key: 'speed_vehicle', name: '测速车辆' }, { key: 'overspeed_vehicle', name: '超速车辆' },
  { key: 'danger_zone', name: '危险区域' }, { key: 'danger_person', name: '区域检测人员' }, { key: 'intrusion_person', name: '入侵人员' },
  { key: 'fire', name: '明火' }, { key: 'smoke', name: '烟雾' },
]
// 着装检测按人员显示，旧版装备分类仅供历史数据使用。
// Explicit classNames still support immutable historical evidence.
export function annotationOptions(incrementIds?: string[], classNames?: string[]): {key:string;name:string}[] {
  if (classNames) return [...new Set(classNames)].map(key => ({key,name:annotationClasses.find(c => c.key === key)?.name || key}))
  return annotationClasses.filter(item => {
    if (item.legacy) return false
    const id = ['speed_zone','speed_gate','speed_vehicle','overspeed_vehicle'].includes(item.key) ? 'increment_004_vehicle_speed' : ['fire','smoke'].includes(item.key) ? 'increment_002_fire_smoke' : ['danger_zone','danger_person','intrusion_person'].includes(item.key) ? 'increment_003_danger_area' : 'increment_001_ppe'
    return !incrementIds || incrementIds.includes(id)
  })
}
// 补齐旧配置，复制嵌套类别，避免不同输入源互相影响。
export function normalizeDisplaySettings(value?: DisplaySettings): DisplaySettings & {enabled:boolean;confidence:boolean;ids:boolean;fills:boolean;roi:boolean;frameInfo:boolean} {
  const classes: DisplaySettings['classes'] = Object.fromEntries(annotationClasses.map(c=>[c.key,{enabled:true,labels:c.key !== 'compliant_attire',boxes:true}]))
  for(const [key,setting] of Object.entries(value?.classes || {})) classes[key]={enabled:true,...setting}
  return {enabled:true,confidence:true,ids:true,fills:true,roi:true,frameInfo:true,lineWidth:1.5,labels:true,boxes:true,...value,classes}
}
export function defaultDisplaySettings(): DisplaySettings { return normalizeDisplaySettings() }
export function annotationText(label: string, targetId?: string | null): string {
  // 旧增量把ID、置信度前缀拼在label中，拆开后才能独立隐藏。
  const text = targetId ? label.replace(/#([^\s·]+)/g,(whole,id)=>id===targetId ? '' : whole) : label
  return text.replace(/\s*·\s*置信度\s*$/, '').replace(/\s{2,}/g,' ').trim()
}
export function annotationVisible(display: DisplaySettings | undefined, className: string | undefined, part: 'labels' | 'boxes' | 'ids' | 'confidence' | 'fills') {
  if (className === 'compliant_attire' && part !== 'boxes') return false
  if(display?.enabled === false) return false
  const local = className ? display?.classes[className] : undefined
  if(local?.enabled === false || display?.[part] === false) return false
  return (part !== 'labels' && part !== 'boxes') || local?.[part] !== false
}

// 确认时间使用后端提供的媒体时间/带时区日期，不能用前端收到消息的时间替代。
export function alarmTime(record: AlarmRecord): string {
  if (record.source_type === 'file' && record.video_seconds !== null) return `第 ${record.video_seconds.toFixed(2)} 秒`
  if (record.occurred_at) return new Date(record.occurred_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
  return '时间未提供'
}
export function appendAlarms(existing: AlarmRecord[] = [], added: AlarmRecord[] = []): AlarmRecord[] {
  if (!added.length) return existing.length > 500 ? existing.slice(-500) : existing
  const ids = new Set(existing.map(a => a.id))
  return [...existing, ...added.filter(a => { if (ids.has(a.id)) return false; ids.add(a.id); return true })].slice(-500)
}
