import test from 'node:test'
import assert from 'node:assert/strict'
import { annotationOptions, normalizeSettings, primaryCount, roadIssue, validateSettings } from '../src/lib.ts'

const id = 'increment_004_vehicle_speed'
test('测速区要求顺序正确的四个角，限速必须大于零', () => {
  const config = normalizeSettings({incrementId:id, threshold:.1, sampleFps:25, duration:0})
  assert.match(validateSettings(config, true)!, /四个顶点/)
  assert.ok(roadIssue([[0,1],[1,0],[1,1],[0,0]]))
  assert.ok(roadIssue([[0,1],[0,0],[1,0],[1,1]]))
  config.vehicleSpeed!.points = [[0,1],[1,1],[1,0],[0,0]]
  assert.equal(validateSettings(config, true), null)
  config.vehicleSpeed!.maxSpeed = 0
  assert.match(validateSettings(config, true)!, /限速/)
})

test('增量4按超速事件计数，四种标记可独立设置', () => {
  assert.equal(primaryCount([{ key:'overspeed_alarm_events', value:2, name:'超速', unit:'辆', scope:'task_total' }], id), 2)
  assert.deepEqual(annotationOptions([id]).map(c=>c.key), ['speed_zone','speed_gate','speed_vehicle','overspeed_vehicle'])
})
