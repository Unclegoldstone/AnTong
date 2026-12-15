import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeSettings, validateSettings, defaultDisplaySettings, annotationVisible } from '../src/lib.ts'

test('旧配置补齐算法参数且各输入源的嵌套设置独立', () => {
  const old = { incrementId: 'increment_001_ppe', threshold: .25, sampleFps: 25, duration: 0 }
  const a = normalizeSettings(old)
  const b = normalizeSettings(old)
  a.tracker.track_buffer = 99
  assert.equal(b.tracker.track_buffer, 30)
  assert.equal(a.personConfidence, .6)
  assert.equal(normalizeSettings({ ...old, personConfidence: .1 }).personConfidence, .1)
  assert.equal(a.threshold, .25)
  assert.equal(validateSettings(a), null)
})

test('拒绝矛盾阈值与不可能达到的时间跨度', () => {
  const s = normalizeSettings({ incrementId: 'increment_001_ppe', threshold: .25, sampleFps: 25, duration: 0 })
  assert.match(validateSettings({ ...s, tracker: { ...s.tracker, track_low_thresh: .8 } })!, /低分/)
  assert.match(validateSettings({ ...s, confirmation: { ...s.confirmation, min_span: 2 } })!, /跨度/)
  assert.match(validateSettings({ ...s, personConfidence: NaN })!, /人员/)
  assert.match(validateSettings({ ...s, confirmation: { ...s.confirmation, min_samples: 2.5 } })!, /整数/)
})

test('标签和框开关分别生效，且不同输入源显示设置独立', () => {
  const a = defaultDisplaySettings(), b = defaultDisplaySettings()
  a.classes.Person!.labels = false
  assert.equal(annotationVisible(a, 'Person', 'labels'), false)
  assert.equal(annotationVisible(a, 'Person', 'boxes'), true)
  assert.equal(annotationVisible(a, 'Hardhat', 'labels'), true)
  assert.equal(annotationVisible(b, 'Person', 'labels'), true)
  a.boxes = false
  assert.equal(annotationVisible(a, 'Hardhat', 'boxes'), false)
  assert.equal(annotationVisible(a, 'Hardhat', 'labels'), true)
})
