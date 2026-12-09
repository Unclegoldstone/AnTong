import test from 'node:test'
import assert from 'node:assert/strict'
import { clock, csvCell, isVideo, normalizedRect, validateSettings } from '../src/lib.ts'
import { tickDemo } from '../src/demo.ts'
import { emptyStats } from '../src/lib.ts'
import type { TaskState } from '../src/types.ts'

test('参数校验拒绝非数值、越界和缺失的必选区域', () => {
  const settings = { incrementId: 'helmet', threshold: .65, sampleFps: 5, duration: 2 }
  assert.equal(validateSettings(settings), null)
  assert.match(validateSettings({ ...settings, threshold: NaN })!, /置信度/)
  assert.match(validateSettings({ ...settings, sampleFps: 2.5 })!, /整数/)
  assert.match(validateSettings(settings, true)!, /区域/)
})
test('区域支持反向拖动并限制在画面内', () => {
  assert.deepEqual(normalizedRect(.9, .8, .2, .1), [.2, .1, .9, .8])
  assert.deepEqual(normalizedRect(-1, -2, 4, 5), [0, 0, 1, 1])
})
test('仅接受视频，兼容缺失 MIME 的视频文件', () => {
  assert.equal(isVideo({ name: 'test.mp4', type: '' }), true)
  assert.equal(isVideo({ name: 'test.txt', type: 'text/plain' }), false)
})
test('CSV 转义引号和公式前缀', () => {
  assert.equal(csvCell('a"b'), '"a""b"')
  assert.equal(csvCell('=SUM(A1)'), '"\'=SUM(A1)"')
})
test('时长格式保留小时', () => assert.equal(clock(3661), '01:01:01'))

test('模拟事件遵守持续确认时间，且不提供虚假的累计人数', () => {
  const settings = { incrementId: 'helmet_detector', threshold: .65, sampleFps: 5, duration: 2 }
  const task: TaskState = { status: 'running', settings, draft: { ...settings }, elapsed: 0, stats: emptyStats(), detections: [], logs: [], history: [] }
  for (let i = 0; i < 4; i++) tickDemo(task, true)
  assert.equal(task.stats.events, 0)
  tickDemo(task, true)
  assert.equal(task.stats.events, 1)
  assert.equal(task.stats.total, null)
  tickDemo(task, false)
  assert.deepEqual(task.detections, [])
})

test('非法区域坐标被拒绝', () => {
  assert.match(validateSettings({ incrementId: 'helmet', threshold: .65, sampleFps: 5, duration: 2, roi: [0, .1, -1, 1] })!, /坐标/)
})
