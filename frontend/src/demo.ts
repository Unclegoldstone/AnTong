import type { Detection, Increment, Source, TaskState } from './types'

export const demoSources: Source[] = [
  { id: 'CAM-001', name: '一号车间 · 东侧', location: '室内作业区 / 1F', kind: 'camera', online: true },
  { id: 'CAM-002', name: '施工入口 · 北门', location: '出入口 / 北侧', kind: 'camera', online: true },
  { id: 'CAM-003', name: '外围围栏 · 西侧', location: '室外围界 / 西侧', kind: 'camera', online: true },
  { id: 'CAM-004', name: '吊装作业区', location: '室外作业区 / 东侧', kind: 'camera', online: false },
]
export const demoIncrements: Increment[] = [
  { id: 'helmet_detector', name: '安全帽检测', version: 'DEMO 0.1', category: '人员防护', available: true, metricLabel: '未佩戴安全帽', description: '识别人员安全帽佩戴状态。当前为界面演示，未加载模型。' },
  { id: 'vest_detector', name: '反光衣检测', version: 'DEMO 0.1', category: '人员防护', available: true, metricLabel: '未穿反光衣', description: '展示反光衣识别的配置与统计流程，当前为模拟结果。' },
  { id: 'fall_detector', name: '摔倒检测', version: 'DEMO 0.1', category: '人员行为', available: true, metricLabel: '疑似摔倒人员', description: '展示时序行为分析流程，当前为模拟结果。' },
  { id: 'fence_crossing', name: '翻越围栏检测', version: 'DEMO 0.1', category: '区域安全', available: true, requiresRegion: true, metricLabel: '疑似翻越人员', description: '请先绘制围栏检测区域。当前为界面演示，未进行空间或动作判断。' },
  { id: 'fire_detector', name: '明火检测', version: '待接入', category: '环境状态', available: false, metricLabel: '疑似明火区域', description: '模型尚未接入。' },
]

// 确定性演示数据：不读取或分析视频像素，不代表任何实际安全判断。
export function tickDemo(task: TaskState, cameraScene: boolean): void {
  task.elapsed += 1
  const t = task.elapsed
  const active = t % 18 >= 3 && t % 18 < 12 && task.settings.threshold <= .94
  const isHelmet = task.settings.incrementId === 'helmet_detector'
  const isVest = task.settings.incrementId === 'vest_detector'
  const label = isHelmet ? '未戴安全帽' : isVest ? '未穿反光衣' : task.settings.incrementId === 'fall_detector' ? '疑似摔倒' : '疑似翻越'
  const eventStart = 3 + Math.ceil(task.settings.duration)
  task.stats = {
    current: active ? 1 : 0,
    total: null,
    events: (task.stats.events || 0) + (active && t % 18 === eventStart && eventStart < 12 ? 1 : 0),
    frames: task.stats.frames + task.settings.sampleFps,
    latency: 21 + (t % 7),
    updatedAt: new Date().toISOString(),
  }
  const boxes: Detection[] = [
    { id: 'P-017', label: active ? label : (isHelmet ? '已戴安全帽' : '状态正常'), confidence: .94, bbox: [.31, .39, .40, .78], warning: active },
    { id: 'P-023', label: isHelmet ? '已戴安全帽' : '状态正常', confidence: .97, bbox: [.62, .34, .70, .69], warning: false },
  ]
  task.detections = cameraScene ? boxes.filter(o => o.confidence >= task.settings.threshold) : []
  if (active && t % 18 === eventStart && eventStart < 12) {
    task.logs.unshift({ id: `demo-${t}`, time: new Date().toISOString(), name: label + ' · 模拟事件', detail: '仅用于界面演示，不是实际识别结果' })
    task.logs = task.logs.slice(0, 30)
  }
  task.history.push(task.stats.current)
  task.history = task.history.slice(-30)
}
